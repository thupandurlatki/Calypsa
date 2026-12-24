"""Centralized Calypsa RBAC policy evaluation and persistence service."""
from __future__ import annotations
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from calypsa.models import AuditLogEntry, GuildRole, MemberRoleAssignment, PermissionExemption, PermissionOverride, RolePermission

# Canonical permission keys used by Calypsa RBAC. Keep this catalog aligned
# with permission checks; Discord autocomplete is capped at 25 choices, so the
# complete list is also exposed through the paginated permission-catalog commands.
RBAC_PERMISSION_CATALOG: tuple[str, ...] = (
    "automation.manage",
    "automation.schedule",
    "automation.schedule.approve",
    "automation.schedule.request",
    "automod.*",
    "automod.bypass",
    "automod.manage",
    "backup.manage",
    "channels.*",
    "channels.lock",
    "channels.lockdown",
    "channels.purge",
    "channels.slowmode",
    "channels.unlock",
    "community.manage",
    "community.poll",
    "community.report",
    "community.suggest",
    "logs.*",
    "logs.manage",
    "logs.view",
    "moderation.*",
    "moderation.ban",
    "moderation.blacklist.manage",
    "moderation.case.note",
    "moderation.case.view",
    "moderation.kick",
    "moderation.massban",
    "moderation.massban.approve",
    "moderation.massban.bypass_approval",
    "moderation.mute_role.manage",
    "moderation.softban",
    "moderation.timeout",
    "moderation.warn",
    "moderation.warning_policy.manage",
    "voice.test",
    "rbac.manage",
    "roles.manage",
    "security.*",
    "security.manage",
)


BUILTIN_ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "Admin": frozenset({"*", "rbac.manage", "moderation.*", "channels.*", "automod.*", "security.*", "logs.*"}),
    "Moderator": frozenset({"moderation.warn", "moderation.timeout", "moderation.mute_role.manage", "moderation.kick", "moderation.ban", "moderation.softban", "moderation.case.view", "moderation.case.note", "moderation.massban.approve", "channels.purge", "channels.lock", "channels.unlock", "channels.slowmode", "logs.view", "automod.bypass"}),
    "Trusted": frozenset({"community.report", "community.suggest", "community.poll"}),
}

@dataclass(frozen=True, slots=True)
class Subject:
    guild_id: int
    user_id: int
    role_ids: frozenset[int] = frozenset()
    is_guild_owner: bool = False

@dataclass(frozen=True, slots=True)
class PermissionDecision:
    allowed: bool
    reason: str
    matched_by: str | None = None


MAX_POSTGRES_BIGINT = 9_223_372_036_854_775_807
MAX_POSTGRES_INTEGER = 2_147_483_647
MAX_RBAC_ROLE_PRIORITY = 1000


def _positive_integer(value: object, field: str, *, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise ValueError(f"{field} must be a positive integer no greater than {maximum}.")
    return value


def _bounded_text(value: object, field: str, *, maximum: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string.")
    clean = value.strip()
    if not clean or len(clean) > maximum or any(ord(character) < 32 for character in clean):
        raise ValueError(f"{field} must contain 1–{maximum} printable characters.")
    return clean


def _permission_key(value: object, *, normalize: bool = False) -> str:
    permission = _bounded_text(value, "Permission key", maximum=100)
    if normalize:
        permission = permission.lower()
    if any(character.isspace() for character in permission):
        raise ValueError("Permission key cannot contain whitespace.")
    return permission


def _registered_permission_key(value: object, *, normalize: bool = False) -> str:
    """Validate a grant against the canonical catalog, retaining the built-in global wildcard."""
    permission = _permission_key(value, normalize=normalize)
    if permission not in RBAC_PERMISSION_CATALOG:
        raise ValueError(
            "Unknown Calypsa permission key or non-assignable special grant. Choose a registered key from /permission-catalog."
        )
    return permission


def _validate_subject(subject: object) -> Subject:
    if not isinstance(subject, Subject):
        raise ValueError("RBAC subject must be a Subject.")
    _positive_integer(subject.guild_id, "Subject guild ID", maximum=MAX_POSTGRES_BIGINT)
    _positive_integer(subject.user_id, "Subject user ID", maximum=MAX_POSTGRES_BIGINT)
    if not isinstance(subject.is_guild_owner, bool):
        raise ValueError("Subject owner flag must be a boolean.")
    if not isinstance(subject.role_ids, (set, frozenset)):
        raise ValueError("Subject role IDs must be a set or frozenset.")
    for role_id in subject.role_ids:
        _positive_integer(role_id, "Subject role ID", maximum=MAX_POSTGRES_INTEGER)
    return subject


def _validate_expiry(expires_at: datetime | None) -> None:
    if expires_at is not None and (
        not isinstance(expires_at, datetime) or expires_at.utcoffset() is None
    ):
        raise ValueError("Role assignment expiry must be a timezone-aware datetime or None.")

def permission_matches(granted: str, requested: str) -> bool:
    if granted == "*" or granted == requested:
        return True
    if granted.endswith(".*"):
        prefix = granted[:-1]
        return requested.startswith(prefix) and requested != granted[:-1]
    return False

def evaluate_permission(
    requested: str,
    grants: set[str],
    *,
    owner: bool = False,
    denied: bool = False,
    explicitly_allowed: bool = False,
) -> PermissionDecision:
    """Pure policy: owner bypass, explicit deny, explicit allow, then role grants."""
    if owner:
        return PermissionDecision(True, "guild_owner")
    if denied:
        return PermissionDecision(False, "explicit_deny", "override")
    if explicitly_allowed:
        return PermissionDecision(True, "explicit_allow", "override")
    match = next((grant for grant in sorted(grants) if permission_matches(grant, requested)), None)
    if match:
        return PermissionDecision(True, "role_permission", match)
    return PermissionDecision(False, "missing_permission")

def validate_role_priority(actor_priority: int, target_priority: int) -> None:
    """Reject invalid hierarchy values and equal- or higher-priority targets."""
    for field, value in (("Actor role priority", actor_priority), ("Target role priority", target_priority)):
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or not 0 <= value <= MAX_RBAC_ROLE_PRIORITY
        ):
            raise ValueError(f"{field} must be an integer from 0 to {MAX_RBAC_ROLE_PRIORITY}.")
    if actor_priority <= target_priority:
        raise PermissionError("Cannot manage a role with equal or higher priority.")


class RBACService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def _serialize_role_creation(self, guild_id: int) -> None:
        """Serialize same-guild role name checks and inserts on PostgreSQL."""
        get_bind = getattr(self.session, "get_bind", None)
        if not callable(get_bind):
            # Lightweight service fakes used by API unit tests have no dialect.
            # Production AsyncSession always exposes get_bind().
            return
        bind = get_bind()
        if bind.dialect.name != "postgresql":
            return
        lock_name = f"calypsa:rbac-role-creation:guild:{guild_id}"
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(lock_name, 0)))
        )

    async def ensure_builtin_roles(self, guild_id: int) -> None:
        """Create baseline roles and backfill missing defaults on existing system roles.

        Existing administrator-added permissions are preserved. A same-named
        non-system role is left untouched to avoid taking ownership of a custom
        role created by a server administrator.
        """
        guild_id = _positive_integer(guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT)
        priorities = {"Trusted": 10, "Moderator": 50, "Admin": 100}
        for name, permissions in BUILTIN_ROLE_PERMISSIONS.items():
            role = await self.session.scalar(
                select(GuildRole).where(GuildRole.guild_id == guild_id, GuildRole.name == name)
            )
            if role is None:
                role = GuildRole(
                    guild_id=guild_id,
                    name=name,
                    priority=priorities[name],
                    is_system=True,
                )
                self.session.add(role)
                await self.session.flush()
            elif not role.is_system:
                continue

            existing_permissions = set((await self.session.scalars(
                select(RolePermission.permission).where(RolePermission.role_id == role.id)
            )).all())
            missing_permissions = permissions - existing_permissions
            for permission in missing_permissions:
                self.session.add(RolePermission(role_id=role.id, permission=permission))
        await self.session.flush()

    async def _actor_priority(self, actor: Subject) -> int:
        if actor.is_guild_owner:
            return 1001
        decision = await self.check(actor, "rbac.manage")
        if not decision.allowed:
            raise PermissionError("Missing rbac.manage permission.")
        now = datetime.now(UTC)
        assignments = (await self.session.scalars(
            select(MemberRoleAssignment).where(
                MemberRoleAssignment.guild_id == actor.guild_id,
                MemberRoleAssignment.user_id == actor.user_id,
                (MemberRoleAssignment.expires_at.is_(None)) | (MemberRoleAssignment.expires_at > now),
            )
        )).all()
        role_ids = set(actor.role_ids) | {item.role_id for item in assignments}
        if not role_ids:
            raise PermissionError("No managed role hierarchy is assigned to the actor.")
        priority = await self.session.scalar(
            select(GuildRole.priority).where(
                GuildRole.guild_id == actor.guild_id, GuildRole.id.in_(role_ids)
            ).order_by(GuildRole.priority.desc()).limit(1)
        )
        if priority is None:
            raise PermissionError("Actor has no valid managed role in this guild.")
        return int(priority)

    async def create_role(
        self, guild_id: int, name: str, priority: int, actor: Subject
    ) -> GuildRole:
        guild_id = _positive_integer(guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT)
        clean_name = _bounded_text(name, "Role name", maximum=50)
        if (
            isinstance(priority, bool)
            or not isinstance(priority, int)
            or not 0 <= priority <= MAX_RBAC_ROLE_PRIORITY
        ):
            raise ValueError(f"Role priority must be an integer from 0 to {MAX_RBAC_ROLE_PRIORITY}.")
        _validate_subject(actor)
        if actor.guild_id != guild_id:
            raise PermissionError("Actor and new role must belong to the same guild.")
        actor_priority = await self._actor_priority(actor)
        if not actor.is_guild_owner:
            validate_role_priority(actor_priority, priority)
        await self._serialize_role_creation(guild_id)
        existing = await self.session.scalar(
            select(GuildRole.id).where(
                GuildRole.guild_id == guild_id,
                GuildRole.name == clean_name,
            ).limit(1)
        )
        if existing is not None:
            raise ValueError("A managed role with that name already exists in this guild.")
        role = GuildRole(guild_id=guild_id, name=clean_name, priority=priority)
        self.session.add(role)
        await self.session.flush()
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="rbac_role_create", actor_id=actor.user_id,
            target_id=role.id, details={"name": role.name, "priority": role.priority},
        ))
        return role

    async def list_roles(self, guild_id: int) -> list[GuildRole]:
        guild_id = _positive_integer(guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT)
        result = await self.session.scalars(
            select(GuildRole).where(GuildRole.guild_id == guild_id)
            .order_by(GuildRole.priority.desc(), GuildRole.name.asc())
        )
        return list(result.all())

    async def delete_role(self, guild_id: int, role_id: int, actor: Subject) -> None:
        guild_id = _positive_integer(guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT)
        role_id = _positive_integer(role_id, "Role ID", maximum=MAX_POSTGRES_INTEGER)
        _validate_subject(actor)
        role = await self.session.scalar(
            select(GuildRole).where(GuildRole.guild_id == guild_id, GuildRole.id == role_id).with_for_update()
        )
        if role is None:
            raise ValueError("Managed role was not found in this guild.")
        if role.is_system:
            raise PermissionError("Built-in system roles cannot be deleted.")
        await self._ensure_actor_can_manage_role(actor, role)
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="rbac_role_delete", actor_id=actor.user_id,
            target_id=role.id, details={"name": role.name},
        ))
        await self.session.delete(role)
        await self.session.flush()

    async def set_role_permission(
        self, role_id: int, permission: str, enabled: bool, actor: Subject
    ) -> None:
        role_id = _positive_integer(role_id, "Role ID", maximum=MAX_POSTGRES_INTEGER)
        permission = _permission_key(permission, normalize=True)
        if enabled:
            permission = _registered_permission_key(permission)
        if not isinstance(enabled, bool):
            raise ValueError("Permission enabled flag must be a boolean.")
        _validate_subject(actor)
        role = await self.session.scalar(select(GuildRole).where(GuildRole.id == role_id).with_for_update())
        if role is None:
            raise ValueError("Managed role was not found.")
        await self._ensure_actor_can_manage_role(actor, role)
        existing = await self.session.scalar(
            select(RolePermission).where(
                RolePermission.role_id == role_id,
                RolePermission.permission == permission,
            )
        )
        changed = False
        if enabled and existing is None:
            self.session.add(RolePermission(role_id=role_id, permission=permission))
            changed = True
        elif not enabled and existing is not None:
            await self.session.delete(existing)
            changed = True
        if changed:
            self.session.add(AuditLogEntry(
                guild_id=actor.guild_id, event_type="rbac_permission_change",
                actor_id=actor.user_id, target_id=role_id,
                details={"permission": permission, "enabled": enabled},
            ))
        await self.session.flush()

    async def _ensure_actor_can_manage_role(self, actor: Subject, role: GuildRole) -> None:
        _validate_subject(actor)
        _positive_integer(role.guild_id, "Target role guild ID", maximum=MAX_POSTGRES_BIGINT)
        if (
            isinstance(role.priority, bool)
            or not isinstance(role.priority, int)
            or not 0 <= role.priority <= MAX_RBAC_ROLE_PRIORITY
        ):
            raise ValueError("Target role priority is invalid.")
        if actor.guild_id != role.guild_id:
            raise PermissionError("Actor and target role must belong to the same guild.")
        if actor.is_guild_owner:
            return
        decision = await self.check(actor, "rbac.manage")
        if not decision.allowed:
            raise PermissionError("Missing rbac.manage permission.")
        actor_assignments = (await self.session.scalars(
            select(MemberRoleAssignment).where(
                MemberRoleAssignment.guild_id == actor.guild_id,
                MemberRoleAssignment.user_id == actor.user_id,
                (MemberRoleAssignment.expires_at.is_(None)) | (MemberRoleAssignment.expires_at > datetime.now(UTC)),
            )
        )).all()
        actor_role_ids = {item.role_id for item in actor_assignments} | set(actor.role_ids)
        if not actor_role_ids:
            raise PermissionError("No managed role hierarchy is assigned to the actor.")
        actor_priority = await self.session.scalar(
            select(GuildRole.priority).where(
                GuildRole.guild_id == actor.guild_id, GuildRole.id.in_(actor_role_ids)
            ).order_by(GuildRole.priority.desc()).limit(1)
        )
        if actor_priority is None:
            raise PermissionError("Actor has no valid managed role in this guild.")
        validate_role_priority(int(actor_priority), role.priority)

    async def assign_role(
        self, guild_id: int, user_id: int, role_id: int, actor: Subject,
        expires_at: datetime | None = None,
    ) -> None:
        guild_id = _positive_integer(guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT)
        user_id = _positive_integer(user_id, "User ID", maximum=MAX_POSTGRES_BIGINT)
        role_id = _positive_integer(role_id, "Role ID", maximum=MAX_POSTGRES_INTEGER)
        _validate_subject(actor)
        _validate_expiry(expires_at)
        role = await self.session.scalar(select(GuildRole).where(GuildRole.id == role_id, GuildRole.guild_id == guild_id).with_for_update())
        if role is None:
            raise ValueError("Managed role does not belong to this guild.")
        await self._ensure_actor_can_manage_role(actor, role)
        existing = await self.session.scalar(
            select(MemberRoleAssignment).where(MemberRoleAssignment.guild_id == guild_id, MemberRoleAssignment.user_id == user_id, MemberRoleAssignment.role_id == role_id)
        )
        changed = False
        if existing is None:
            self.session.add(MemberRoleAssignment(
                guild_id=guild_id, user_id=user_id, role_id=role_id,
                granted_by=actor.user_id, expires_at=expires_at,
            ))
            changed = True
        elif existing.expires_at != expires_at or existing.granted_by != actor.user_id:
            existing.expires_at = expires_at
            existing.granted_by = actor.user_id
            changed = True
        if changed:
            self.session.add(AuditLogEntry(
                guild_id=guild_id, event_type="rbac_role_assign", actor_id=actor.user_id,
                target_id=user_id, details={"role_id": role_id,
                    "expires_at": expires_at.isoformat() if expires_at else None},
            ))

    async def revoke_role(self, guild_id: int, user_id: int, role_id: int, actor: Subject) -> None:
        guild_id = _positive_integer(guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT)
        user_id = _positive_integer(user_id, "User ID", maximum=MAX_POSTGRES_BIGINT)
        role_id = _positive_integer(role_id, "Role ID", maximum=MAX_POSTGRES_INTEGER)
        _validate_subject(actor)
        role = await self.session.scalar(select(GuildRole).where(GuildRole.id == role_id, GuildRole.guild_id == guild_id).with_for_update())
        if role is None:
            raise ValueError("Managed role does not belong to this guild.")
        await self._ensure_actor_can_manage_role(actor, role)
        existing = await self.session.scalar(
            select(MemberRoleAssignment).where(
                MemberRoleAssignment.guild_id == guild_id,
                MemberRoleAssignment.user_id == user_id,
                MemberRoleAssignment.role_id == role_id,
            )
        )
        result = await self.session.execute(delete(MemberRoleAssignment).where(
            MemberRoleAssignment.guild_id == guild_id,
            MemberRoleAssignment.user_id == user_id,
            MemberRoleAssignment.role_id == role_id,
        ))
        if result is None or result.rowcount is None or result.rowcount < 0:
            deleted = existing is not None
        else:
            deleted = result.rowcount > 0
        if deleted:
            self.session.add(AuditLogEntry(
                guild_id=guild_id, event_type="rbac_role_revoke", actor_id=actor.user_id,
                target_id=user_id, details={"role_id": role_id},
            ))

    async def check_many(
        self, subject: Subject, permissions: Sequence[str],
    ) -> dict[str, PermissionDecision]:
        """Evaluate several permissions with at most three scoped database reads."""
        _validate_subject(subject)
        if not isinstance(permissions, Sequence) or isinstance(permissions, (str, bytes, bytearray)):
            raise ValueError("Permissions must be a sequence of permission-key strings.")
        requested_permissions = tuple(dict.fromkeys(
            _permission_key(permission) for permission in permissions
        ))
        if not requested_permissions:
            return {}
        if subject.is_guild_owner:
            return {
                permission: evaluate_permission(permission, set(), owner=True)
                for permission in requested_permissions
            }

        now = datetime.now(UTC)
        assignments = (await self.session.scalars(
            select(MemberRoleAssignment).where(
                MemberRoleAssignment.guild_id == subject.guild_id,
                MemberRoleAssignment.user_id == subject.user_id,
                (MemberRoleAssignment.expires_at.is_(None)) | (MemberRoleAssignment.expires_at > now),
            )
        )).all()
        role_ids = set(subject.role_ids) | {assignment.role_id for assignment in assignments}

        grants: set[str] = set()
        if role_ids:
            grants.update((await self.session.scalars(
                select(RolePermission.permission).join(
                    GuildRole, GuildRole.id == RolePermission.role_id,
                ).where(
                    GuildRole.guild_id == subject.guild_id,
                    RolePermission.role_id.in_(role_ids),
                )
            )).all())

        overrides = (await self.session.scalars(
            select(PermissionOverride).where(
                PermissionOverride.guild_id == subject.guild_id,
                PermissionOverride.permission.in_(requested_permissions),
                (
                    (PermissionOverride.subject_type == "user")
                    & (PermissionOverride.subject_id == subject.user_id)
                ) | (
                    (PermissionOverride.subject_type == "role")
                    & (PermissionOverride.subject_id.in_(role_ids or {-1}))
                ),
            )
        )).all()
        overrides_by_permission: dict[str, list[PermissionOverride]] = {
            permission: [] for permission in requested_permissions
        }
        for override in overrides:
            overrides_by_permission[override.permission].append(override)

        decisions: dict[str, PermissionDecision] = {}
        for permission in requested_permissions:
            permission_overrides = overrides_by_permission[permission]
            decisions[permission] = evaluate_permission(
                permission,
                grants,
                denied=any(not item.allowed for item in permission_overrides),
                explicitly_allowed=any(item.allowed for item in permission_overrides),
            )
        return decisions

    async def check(self, subject: Subject, permission: str) -> PermissionDecision:
        """Evaluate one permission through the shared batch policy path."""
        return (await self.check_many(subject, (permission,)))[permission]

    async def is_exempt(self, guild_id: int, user_id: int, role_ids: set[int], scope: str = "moderation") -> bool:
        guild_id = _positive_integer(guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT)
        user_id = _positive_integer(user_id, "User ID", maximum=MAX_POSTGRES_BIGINT)
        if not isinstance(role_ids, (set, frozenset)):
            raise ValueError("Exemption role IDs must be a set or frozenset.")
        for role_id in role_ids:
            _positive_integer(role_id, "Exemption role ID", maximum=MAX_POSTGRES_INTEGER)
        scope = _bounded_text(scope, "Exemption scope", maximum=100)
        query = select(PermissionExemption.id).where(
            PermissionExemption.guild_id == guild_id,
            PermissionExemption.scope.in_([scope, "*"]),
            ((PermissionExemption.subject_type == "user") & (PermissionExemption.subject_id == user_id))
            | ((PermissionExemption.subject_type == "role") & (PermissionExemption.subject_id.in_(role_ids or {-1}))),
        ).limit(1)
        return await self.session.scalar(query) is not None

    async def add_exemption(self, guild_id: int, subject_type: str, subject_id: int, scope: str, created_by: int | None = None, reason: str | None = None) -> None:
        guild_id = _positive_integer(guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT)
        subject_id = _positive_integer(subject_id, "Exemption subject ID", maximum=MAX_POSTGRES_BIGINT)
        if not isinstance(subject_type, str) or subject_type not in {"user", "role"}:
            raise ValueError("Exemption subject_type must be 'user' or 'role'.")
        scope = _bounded_text(scope, "Exemption scope", maximum=100)
        if created_by is not None:
            created_by = _positive_integer(created_by, "Exemption creator ID", maximum=MAX_POSTGRES_BIGINT)
        if reason is not None and (
            not isinstance(reason, str)
            or len(reason) > 500
            or any(ord(character) < 32 for character in reason)
        ):
            raise ValueError("Exemption reason must be a string of at most 500 printable characters.")
        self.session.add(PermissionExemption(guild_id=guild_id, subject_type=subject_type, subject_id=subject_id, scope=scope, created_by=created_by, reason=reason))
        await self.session.flush()
