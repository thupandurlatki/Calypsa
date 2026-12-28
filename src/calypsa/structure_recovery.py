"""Metadata-only snapshots of deleted Discord roles and channels."""
from __future__ import annotations

import asyncio
import aiohttp
import discord
import hashlib
import secrets
import uuid
from types import SimpleNamespace
from datetime import UTC, datetime, timedelta
from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from calypsa.models import AuditLogEntry, GuildStructureRecoveryRequest, GuildStructureSnapshot
from calypsa.backups import payload_checksum, preview_state_fingerprint


SUPPORTED_CHANNEL_TYPES = frozenset({"text", "voice", "category"})
MAX_STRUCTURE_SNAPSHOTS_PER_GUILD = 500
RECOVERY_REQUEST_RETENTION_DAYS = 30


def recovery_outcome_is_ambiguous(error: BaseException) -> bool:
    """Return whether Discord may have created the resource before its response was lost."""
    if isinstance(error, discord.HTTPException):
        status = getattr(error, "status", None)
        return isinstance(status, int) and (status == 408 or status >= 500)
    if isinstance(error, (asyncio.TimeoutError, aiohttp.ClientError, ConnectionError, OSError)):
        return True
    # Validation errors are raised before the Discord create request. Any
    # unclassified post-request failure is conservative: retain the snapshot
    # for manual reconciliation rather than allowing a duplicate recreation.
    return not isinstance(error, (ValueError, TypeError, StructureRecoveryError))


def serialize_deleted_channel(channel: discord.abc.GuildChannel) -> dict[str, object] | None:
    """Capture restorable channel settings without storing message or member data."""
    channel_type = getattr(getattr(channel, "type", None), "name", "")
    if channel_type not in SUPPORTED_CHANNEL_TYPES:
        return None
    overwrites: list[dict[str, int]] = []
    member_overwrites_omitted = 0
    guild_id = channel.guild.id
    for target, overwrite in getattr(channel, "overwrites", {}).items():
        # Preserve only role-level permission overwrites; member-specific entries
        # are intentionally omitted from recovery snapshots.
        if not isinstance(target, discord.Role) and getattr(target, "id", None) != guild_id:
            member_overwrites_omitted += 1
            continue
        allow, deny = overwrite.pair()
        overwrites.append({
            "role_id": int(target.id),
            "allow": int(allow.value),
            "deny": int(deny.value),
        })
    payload: dict[str, object] = {
        "name": str(channel.name)[:100],
        "type": channel_type,
        "position": max(0, int(getattr(channel, "position", 0))),
        "category_id": getattr(channel, "category_id", None),
        "overwrites": overwrites[:100],
        "member_overwrites_omitted": member_overwrites_omitted,
    }
    if channel_type == "text":
        payload.update({
            "topic_omitted": True,
            "nsfw": bool(getattr(channel, "nsfw", False)),
            "slowmode_delay": max(0, min(21600, int(getattr(channel, "slowmode_delay", 0)))),
        })
    elif channel_type == "voice":
        payload.update({
            "bitrate": max(8000, min(384000, int(getattr(channel, "bitrate", 64000)))),
            "user_limit": max(0, min(99, int(getattr(channel, "user_limit", 0)))),
        })
    return payload


def serialize_deleted_role(role: discord.Role) -> dict[str, object] | None:
    """Capture role settings; managed and @everyone roles are not recoverable."""
    if role.is_default() or role.managed:
        return None
    return {
        "name": str(role.name)[:100],
        "permissions": int(role.permissions.value),
        "colour": int(role.colour.value),
        "hoist": bool(role.hoist),
        "mentionable": bool(role.mentionable),
        "position": max(1, int(role.position)),
    }


class StructureSnapshotService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _prune_snapshots(self, guild_id: int) -> int:
        """Bound stored snapshots per guild without pruning active recoveries."""
        stale_ids = await self.session.scalars(
            select(GuildStructureSnapshot.id).where(
                GuildStructureSnapshot.guild_id == guild_id,
                GuildStructureSnapshot.status != "recovering",
            ).order_by(
                GuildStructureSnapshot.created_at.desc(),
                GuildStructureSnapshot.id.desc(),
            ).offset(MAX_STRUCTURE_SNAPSHOTS_PER_GUILD)
        )
        ids = list(stale_ids.all())
        if ids:
            await self.session.execute(delete(GuildStructureSnapshot).where(
                GuildStructureSnapshot.guild_id == guild_id,
                GuildStructureSnapshot.id.in_(ids),
                GuildStructureSnapshot.status != "recovering",
            ))
        return len(ids)

    async def capture_channel_delete(
        self, channel: discord.abc.GuildChannel, actor_id: int | None = None,
    ) -> GuildStructureSnapshot | None:
        payload = serialize_deleted_channel(channel)
        if payload is None:
            return None
        snapshot = GuildStructureSnapshot(
            guild_id=channel.guild.id, structure_type="channel", structure_id=channel.id,
            actor_id=actor_id, payload=payload, status="available",
        )
        self.session.add(snapshot)
        await self.session.flush()
        await self._prune_snapshots(channel.guild.id)
        self.session.add(AuditLogEntry(
            guild_id=channel.guild.id, event_type="structure_snapshot_captured",
            actor_id=actor_id, target_id=channel.id, channel_id=channel.id,
            resource_type="discord_channel", resource_id=channel.id,
            details={"snapshot_id": snapshot.id, "structure_type": "channel"},
        ))
        await self.session.commit()
        return snapshot

    async def capture_role_delete(
        self, role: discord.Role, actor_id: int | None = None,
    ) -> GuildStructureSnapshot | None:
        payload = serialize_deleted_role(role)
        if payload is None:
            return None
        snapshot = GuildStructureSnapshot(
            guild_id=role.guild.id, structure_type="role", structure_id=role.id,
            actor_id=actor_id, payload=payload, status="available",
        )
        self.session.add(snapshot)
        await self.session.flush()
        await self._prune_snapshots(role.guild.id)
        self.session.add(AuditLogEntry(
            guild_id=role.guild.id, event_type="structure_snapshot_captured",
            actor_id=actor_id, target_id=role.id,
            resource_type="discord_role", resource_id=role.id,
            details={"snapshot_id": snapshot.id, "structure_type": "role"},
        ))
        await self.session.commit()
        return snapshot

    async def recent(self, guild_id: int, limit: int = 10) -> list[GuildStructureSnapshot]:
        guild_id = _validate_recovery_id(guild_id, "Guild ID")
        if type(limit) is not int or not 1 <= limit <= 25:
            raise ValueError("Structure snapshot limit must be an integer between 1 and 25.")
        result = await self.session.scalars(
            select(GuildStructureSnapshot).where(
                GuildStructureSnapshot.guild_id == guild_id,
                GuildStructureSnapshot.status == "available",
            ).order_by(GuildStructureSnapshot.created_at.desc(), GuildStructureSnapshot.id.desc())
            .limit(limit)
        )
        return list(result.all())


class StructureRecoveryError(ValueError):
    """Raised when a deleted Discord structure cannot be safely recovered."""


MAX_RECOVERY_BIGINT = 9_223_372_036_854_775_807
MAX_RECOVERY_SNAPSHOT_ID = 2_147_483_647


def _validate_recovery_id(
    value: object, field: str, *, maximum: int = MAX_RECOVERY_BIGINT,
) -> int:
    if type(value) is not int or not 1 <= value <= maximum:
        raise StructureRecoveryError(
            f"{field} must be a positive integer no greater than {maximum}."
        )
    return value


def _validate_recovery_token(token: object) -> str:
    if (
        not isinstance(token, str)
        or not token
        or len(token) > 512
        or not token.isascii()
        or any(character.isspace() or ord(character) < 33 for character in token)
    ):
        raise StructureRecoveryError("Recovery token must be a non-empty ASCII token.")
    return token


def validate_recovery_preconditions(guild, actor, preview: dict[str, object]) -> list[str]:
    """Validate identities, the complete stored payload, and permissions before recovery."""
    guild_id = _validate_recovery_id(getattr(guild, "id", None), "Guild ID")
    actor_id = _validate_recovery_id(getattr(actor, "id", None), "Actor ID")
    if getattr(getattr(actor, "guild", None), "id", None) != guild_id:
        raise StructureRecoveryError("The recovery actor must belong to the selected server.")
    if not isinstance(preview, dict):
        raise StructureRecoveryError("The recovery preview must be an object.")
    structure_type = preview.get("structure_type")
    if not isinstance(structure_type, str) or structure_type not in {"channel", "role"}:
        raise StructureRecoveryError("This structure type is not supported for recovery.")
    structure_id = _validate_recovery_id(preview.get("structure_id"), "Original structure ID")
    payload = _validated_structure_payload(SimpleNamespace(
        structure_type=structure_type,
        payload=preview.get("payload"),
    ))

    if structure_type == "channel":
        if guild.get_channel(structure_id) is not None:
            raise StructureRecoveryError("The original channel still exists; recovery is not needed.")
        if guild.me is None or not guild.me.guild_permissions.manage_channels:
            raise StructureRecoveryError("Calypsa needs Manage Channels to restore this channel.")
        if actor_id != guild.owner_id and not actor.guild_permissions.manage_channels:
            raise StructureRecoveryError("You need Manage Channels to request this recovery.")
    else:
        if guild.get_role(structure_id) is not None:
            raise StructureRecoveryError("The original role still exists; recovery is not needed.")
        if guild.me is None or not guild.me.guild_permissions.manage_roles:
            raise StructureRecoveryError("Calypsa needs Manage Roles to restore this role.")
        if actor_id != guild.owner_id and not actor.guild_permissions.manage_roles:
            raise StructureRecoveryError("You need Manage Roles to request this recovery.")
        permissions = discord.Permissions(payload["permissions"])
        if permissions.administrator and actor_id != guild.owner_id:
            raise StructureRecoveryError("Only the server owner may recover a role with Administrator permission.")
        position = payload["position"]
        if position >= guild.me.top_role.position:
            raise StructureRecoveryError("Move Calypsa's highest role above the saved role position before recovery.")
        if actor_id != guild.owner_id and position >= actor.top_role.position:
            raise StructureRecoveryError("Your highest role must be above the saved role position.")

    warnings: list[str] = []
    if structure_type == "channel":
        omitted_members = payload.get("member_overwrites_omitted", 0)
        if omitted_members:
            warnings.append(f"{omitted_members} member-specific permission overwrite(s) were intentionally not stored.")
        if preview["payload"].get("topic_omitted"):
            warnings.append("The original channel topic was intentionally not stored and will not be restored.")
        category_id = payload["category_id"]
        if category_id is not None and guild.get_channel(category_id) is None:
            warnings.append("The original category no longer exists; the channel will be restored without a category.")
        missing_roles = [
            item["role_id"] for item in payload["overwrites"]
            if item["role_id"] != guild_id and guild.get_role(item["role_id"]) is None
        ]
        if missing_roles:
            warnings.append(f"{len(missing_roles)} deleted role overwrite(s) will be skipped.")
    return warnings


def validate_recovery_resolution(
    guild: discord.Guild, snapshot: GuildStructureSnapshot, *,
    resolution: str, new_structure_id: int | None = None, confirmation: str | None = None,
) -> int | None:
    """Require exact IDs and explicit manual confirmation before reconciling a stuck recovery."""
    _validate_recovery_id(getattr(guild, "id", None), "Guild ID")
    snapshot_id = _validate_recovery_id(
        getattr(snapshot, "id", None), "Snapshot ID", maximum=MAX_RECOVERY_SNAPSHOT_ID,
    )
    original_id = _validate_recovery_id(getattr(snapshot, "structure_id", None), "Original structure ID")
    if type(resolution) is not str or len(resolution) > 20:
        raise StructureRecoveryError("Resolution must be release or recovered.")
    kind = resolution.strip().lower()
    if kind not in {"release", "recovered"}:
        raise StructureRecoveryError("Resolution must be release or recovered.")
    payload = _validated_structure_payload(snapshot)

    if kind == "recovered":
        resolved_id = _validate_recovery_id(new_structure_id, "New structure ID")
        if resolved_id == original_id:
            raise StructureRecoveryError("The recreated resource must have a different ID from the deleted structure.")
        if snapshot.structure_type == "channel":
            resource = guild.get_channel(resolved_id)
            if resource is None:
                raise StructureRecoveryError("That channel ID does not exist in this server.")
            actual_type = getattr(getattr(resource, "type", None), "name", "")
            if actual_type != payload["type"]:
                raise StructureRecoveryError("The channel type does not match the saved snapshot.")
            if resource.name != payload["name"]:
                raise StructureRecoveryError("The channel name does not match the saved snapshot.")
        else:
            resource = guild.get_role(resolved_id)
            if resource is None:
                raise StructureRecoveryError("That role ID does not exist in this server.")
            if resource.name != payload["name"]:
                raise StructureRecoveryError("The role name does not match the saved snapshot.")
        return resolved_id

    if new_structure_id is not None:
        raise StructureRecoveryError("Do not provide a new structure ID when releasing a snapshot.")
    expected_confirmation = f"RELEASE-{snapshot_id}"
    if type(confirmation) is not str or confirmation != expected_confirmation:
        raise StructureRecoveryError(f"Type {expected_confirmation} exactly to release this stuck snapshot.")
    if snapshot.structure_type == "channel":
        if guild.get_channel(original_id) is not None:
            raise StructureRecoveryError("The original channel ID is present; this snapshot cannot be released.")
        name = payload["name"]
        expected_type = payload["type"]
        candidates = [
            channel for channel in guild.channels
            if channel.name == name and getattr(getattr(channel, "type", None), "name", "") == expected_type
        ]
    else:
        if guild.get_role(original_id) is not None:
            raise StructureRecoveryError("The original role ID is present; this snapshot cannot be released.")
        name = payload["name"]
        candidates = [role for role in guild.roles if role.name == name]
    if candidates:
        raise StructureRecoveryError("A resource with the saved name already exists; use recovered with its new ID instead.")
    return None


class StructureRecoveryService(StructureSnapshotService):
    async def _prune_recovery_requests(self, guild_id: int, *, now: datetime | None = None) -> int:
        """Remove expired or consumed authorization records after a bounded audit window."""
        guild_id = _validate_recovery_id(guild_id, "Guild ID")
        current = now or datetime.now(UTC)
        cutoff = current - timedelta(days=RECOVERY_REQUEST_RETENTION_DAYS)
        result = await self.session.execute(delete(GuildStructureRecoveryRequest).where(
            GuildStructureRecoveryRequest.guild_id == guild_id,
            or_(
                GuildStructureRecoveryRequest.expires_at <= cutoff,
                GuildStructureRecoveryRequest.consumed_at <= cutoff,
            ),
        ).execution_options(synchronize_session=False))
        return int(result.rowcount or 0)

    def _fingerprint(self, snapshot: GuildStructureSnapshot) -> tuple[str, str]:
        checksum = payload_checksum(snapshot.payload)
        preview = {
            "structure_type": snapshot.structure_type,
            "structure_id": snapshot.structure_id,
            "payload": snapshot.payload,
        }
        fingerprint = preview_state_fingerprint(
            f"structure:{snapshot.id}", checksum, snapshot.guild_id,
            {"snapshot": [preview]},
        )
        return checksum, fingerprint

    async def recent(self, guild_id: int, limit: int = 10) -> list[GuildStructureSnapshot]:
        guild_id = _validate_recovery_id(guild_id, "Guild ID")
        if type(limit) is not int or not 1 <= limit <= 25:
            raise ValueError("Structure snapshot limit must be an integer between 1 and 25.")
        result = await self.session.scalars(
            select(GuildStructureSnapshot).where(
                GuildStructureSnapshot.guild_id == guild_id,
                GuildStructureSnapshot.status.in_(("available", "recovering")),
            ).order_by(GuildStructureSnapshot.created_at.desc(), GuildStructureSnapshot.id.desc())
            .limit(limit)
        )
        return list(result.all())

    async def preview(self, guild_id: int, snapshot_id: int) -> dict[str, object]:
        guild_id = _validate_recovery_id(guild_id, "Guild ID")
        snapshot_id = _validate_recovery_id(
            snapshot_id, "Snapshot ID", maximum=MAX_RECOVERY_SNAPSHOT_ID,
        )
        snapshot = await self.session.scalar(select(GuildStructureSnapshot).where(
            GuildStructureSnapshot.id == snapshot_id,
            GuildStructureSnapshot.guild_id == guild_id,
            GuildStructureSnapshot.status == "available",
        ))
        if snapshot is None:
            raise StructureRecoveryError("No available structure snapshot with that ID exists in this server.")
        if snapshot.structure_type not in {"channel", "role"}:
            raise StructureRecoveryError("This structure type is not supported for recovery.")
        checksum, fingerprint = self._fingerprint(snapshot)
        return {
            "snapshot_id": snapshot.id,
            "structure_type": snapshot.structure_type,
            "structure_id": snapshot.structure_id,
            "actor_id": snapshot.actor_id,
            "payload": dict(snapshot.payload),
            "created_at": snapshot.created_at,
            "checksum": checksum,
            "preview_fingerprint": fingerprint,
        }

    async def create_request(
        self, guild_id: int, snapshot_id: int, actor_id: int, *, expires_seconds: int = 300,
    ) -> tuple[str, datetime]:
        guild_id = _validate_recovery_id(guild_id, "Guild ID")
        snapshot_id = _validate_recovery_id(
            snapshot_id, "Snapshot ID", maximum=MAX_RECOVERY_SNAPSHOT_ID,
        )
        actor_id = _validate_recovery_id(actor_id, "Actor ID")
        if type(expires_seconds) is not int or not 60 <= expires_seconds <= 900:
            raise StructureRecoveryError("Recovery authorization expiry must be an integer between 60 and 900 seconds.")
        snapshot = await self.session.scalar(select(GuildStructureSnapshot).where(
            GuildStructureSnapshot.id == snapshot_id,
            GuildStructureSnapshot.guild_id == guild_id,
            GuildStructureSnapshot.status == "available",
        ).with_for_update())
        if snapshot is None:
            raise StructureRecoveryError("No available structure snapshot with that ID exists in this server.")
        now = datetime.now(UTC)
        await self._prune_recovery_requests(guild_id, now=now)
        pending = await self.session.scalar(select(GuildStructureRecoveryRequest.id).where(
            GuildStructureRecoveryRequest.guild_id == guild_id,
            GuildStructureRecoveryRequest.snapshot_id == snapshot_id,
            GuildStructureRecoveryRequest.actor_id == actor_id,
            GuildStructureRecoveryRequest.consumed_at.is_(None),
            GuildStructureRecoveryRequest.expires_at > now,
        ).limit(1))
        if pending is not None:
            raise StructureRecoveryError("A recovery request for this snapshot is already pending for you.")
        token = secrets.token_urlsafe(32)
        checksum, fingerprint = self._fingerprint(snapshot)
        expires_at = now + timedelta(seconds=expires_seconds)
        request = GuildStructureRecoveryRequest(
            request_id=str(uuid.uuid4()), guild_id=guild_id, snapshot_id=snapshot_id,
            actor_id=actor_id, token_hash=hashlib.sha256(token.encode("utf-8")).hexdigest(),
            snapshot_checksum=checksum, preview_fingerprint=fingerprint, expires_at=expires_at,
        )
        self.session.add(request)
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="structure_recovery_requested", actor_id=actor_id,
            target_id=snapshot.structure_id,
            resource_type="discord_channel" if snapshot.structure_type == "channel" else "discord_role",
            resource_id=snapshot.structure_id,
            details={"snapshot_id": snapshot.id, "request_id": request.request_id,
                     "expires_at": expires_at.isoformat()},
        ))
        await self.session.commit()
        return token, expires_at

    async def cancel_request(self, guild_id: int, actor_id: int, token: str) -> bool:
        guild_id = _validate_recovery_id(guild_id, "Guild ID")
        actor_id = _validate_recovery_id(actor_id, "Actor ID")
        token = _validate_recovery_token(token)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        request = await self.session.scalar(select(GuildStructureRecoveryRequest).where(
            GuildStructureRecoveryRequest.guild_id == guild_id,
            GuildStructureRecoveryRequest.actor_id == actor_id,
            GuildStructureRecoveryRequest.token_hash == token_hash,
            GuildStructureRecoveryRequest.consumed_at.is_(None),
        ).with_for_update())
        if request is None:
            return False
        now = datetime.now(UTC)
        request.consumed_at = now
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="structure_recovery_request_cancelled", actor_id=actor_id,
            details={"snapshot_id": request.snapshot_id, "request_id": request.request_id},
        ))
        await self.session.commit()
        return True


    async def inspect_request(
        self, guild_id: int, actor_id: int, token: str,
    ) -> tuple[GuildStructureSnapshot, datetime]:
        guild_id = _validate_recovery_id(guild_id, "Guild ID")
        actor_id = _validate_recovery_id(actor_id, "Actor ID")
        token = _validate_recovery_token(token)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        now = datetime.now(UTC)
        request = await self.session.scalar(select(GuildStructureRecoveryRequest).where(
            GuildStructureRecoveryRequest.guild_id == guild_id,
            GuildStructureRecoveryRequest.actor_id == actor_id,
            GuildStructureRecoveryRequest.token_hash == token_hash,
            GuildStructureRecoveryRequest.consumed_at.is_(None),
            GuildStructureRecoveryRequest.expires_at > now,
        ).with_for_update())
        if request is None:
            raise StructureRecoveryError("Recovery token is invalid, expired, or already used.")
        snapshot = await self.session.scalar(select(GuildStructureSnapshot).where(
            GuildStructureSnapshot.id == request.snapshot_id,
            GuildStructureSnapshot.guild_id == guild_id,
            GuildStructureSnapshot.status == "available",
        ).with_for_update())
        if snapshot is None:
            raise StructureRecoveryError("The structure snapshot is no longer available.")
        checksum, fingerprint = self._fingerprint(snapshot)
        if checksum != request.snapshot_checksum or fingerprint != request.preview_fingerprint:
            raise StructureRecoveryError("The structure snapshot changed after authorization; request a new token.")
        return snapshot, request.expires_at

    async def consume_request(
        self, guild_id: int, actor_id: int, token: str,
    ) -> GuildStructureSnapshot:
        guild_id = _validate_recovery_id(guild_id, "Guild ID")
        actor_id = _validate_recovery_id(actor_id, "Actor ID")
        token = _validate_recovery_token(token)
        snapshot, _ = await self.inspect_request(guild_id, actor_id, token)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        request = await self.session.scalar(select(GuildStructureRecoveryRequest).where(
            GuildStructureRecoveryRequest.guild_id == guild_id,
            GuildStructureRecoveryRequest.actor_id == actor_id,
            GuildStructureRecoveryRequest.token_hash == token_hash,
            GuildStructureRecoveryRequest.consumed_at.is_(None),
        ).with_for_update())
        if request is None:
            raise StructureRecoveryError("Recovery token is invalid, expired, or already used.")
        now = datetime.now(UTC)
        request.consumed_at = now
        snapshot.status = "recovering"
        snapshot.recovery_started_at = now
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="structure_recovery_authorization_consumed",
            actor_id=actor_id, target_id=snapshot.structure_id,
            resource_type="discord_channel" if snapshot.structure_type == "channel" else "discord_role",
            resource_id=snapshot.structure_id,
            details={"snapshot_id": snapshot.id, "request_id": request.request_id},
        ))
        await self.session.commit()
        return snapshot

    async def mark_recovered(
        self, guild_id: int, snapshot_id: int, actor_id: int,
        new_structure_id: int, *, warnings: list[str] | None = None,
    ) -> GuildStructureSnapshot:
        guild_id = _validate_recovery_id(guild_id, "Guild ID")
        snapshot_id = _validate_recovery_id(
            snapshot_id, "Snapshot ID", maximum=MAX_RECOVERY_SNAPSHOT_ID,
        )
        actor_id = _validate_recovery_id(actor_id, "Actor ID")
        new_structure_id = _validate_recovery_id(new_structure_id, "New structure ID")
        clean_warnings: list[str] = []
        if warnings is not None:
            # A channel may contain up to 100 role overwrites. A valid restore can
            # therefore produce more than 50 "missing role" warnings; validate
            # up to 200 bounded entries but persist only the first ten in audit.
            if not isinstance(warnings, list) or len(warnings) > 200:
                raise StructureRecoveryError("Recovery warnings must be a list of at most 200 strings.")
            for index, warning in enumerate(warnings):
                if not isinstance(warning, str) or len(warning) > 500:
                    raise StructureRecoveryError("Each recovery warning must be a string of at most 500 characters.")
                if index < 10:
                    clean_warnings.append(warning)
        snapshot = await self.session.scalar(select(GuildStructureSnapshot).where(
            GuildStructureSnapshot.id == snapshot_id,
            GuildStructureSnapshot.guild_id == guild_id,
            GuildStructureSnapshot.status == "recovering",
        ).with_for_update())
        if snapshot is None:
            raise StructureRecoveryError("The structure snapshot is not in a recovery attempt.")
        snapshot.status = "recovered"
        snapshot.recovery_started_at = None
        snapshot.recovered_by = actor_id
        snapshot.recovered_at = datetime.now(UTC)
        resource_type = "discord_channel" if snapshot.structure_type == "channel" else "discord_role"
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="structure_recovered", actor_id=actor_id,
            target_id=new_structure_id, channel_id=new_structure_id if snapshot.structure_type == "channel" else None,
            resource_type=resource_type, resource_id=new_structure_id,
            details={
                "snapshot_id": snapshot.id, "old_structure_id": snapshot.structure_id,
                "new_structure_id": new_structure_id,
                "warnings": clean_warnings,
                "warnings_omitted": max(0, len(warnings or []) - len(clean_warnings)),
            },
        ))
        await self.session.commit()
        return snapshot

    async def get_recovering_snapshot(
        self, guild_id: int, snapshot_id: int,
    ) -> GuildStructureSnapshot:
        guild_id = _validate_recovery_id(guild_id, "Guild ID")
        snapshot_id = _validate_recovery_id(
            snapshot_id, "Snapshot ID", maximum=MAX_RECOVERY_SNAPSHOT_ID,
        )
        snapshot = await self.session.scalar(select(GuildStructureSnapshot).where(
            GuildStructureSnapshot.id == snapshot_id,
            GuildStructureSnapshot.guild_id == guild_id,
            GuildStructureSnapshot.status == "recovering",
        ).with_for_update())
        if snapshot is None:
            raise StructureRecoveryError("No in-progress recovery snapshot with that ID exists in this server.")
        return snapshot

    async def resolve_recovery_state(
        self, guild_id: int, snapshot_id: int, actor_id: int, *,
        resolution: str, new_structure_id: int | None = None,
    ) -> GuildStructureSnapshot:
        guild_id = _validate_recovery_id(guild_id, "Guild ID")
        snapshot_id = _validate_recovery_id(
            snapshot_id, "Snapshot ID", maximum=MAX_RECOVERY_SNAPSHOT_ID,
        )
        actor_id = _validate_recovery_id(actor_id, "Actor ID")
        if not isinstance(resolution, str) or len(resolution) > 20:
            raise StructureRecoveryError("Resolution must be release or recovered.")
        kind = resolution.strip().lower()
        if kind not in {"release", "recovered"}:
            raise StructureRecoveryError("Resolution must be release or recovered.")
        if kind == "recovered":
            new_structure_id = _validate_recovery_id(new_structure_id, "New structure ID")
        now = datetime.now(UTC)
        snapshot = await self.get_recovering_snapshot(guild_id, snapshot_id)
        if kind == "release":
            if new_structure_id is not None:
                raise StructureRecoveryError("Do not provide a new structure ID when releasing a snapshot.")
            snapshot.status = "available"
            snapshot.recovery_started_at = None
        elif kind == "recovered":
            snapshot.status = "recovered"
            snapshot.recovery_started_at = None
            snapshot.recovered_by = actor_id
            snapshot.recovered_at = now
        else:
            raise StructureRecoveryError("Resolution must be release or recovered.")
        resource_type = "discord_channel" if snapshot.structure_type == "channel" else "discord_role"
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="structure_recovery_reconciled", actor_id=actor_id,
            target_id=new_structure_id if new_structure_id is not None else snapshot.structure_id,
            resource_type=resource_type,
            resource_id=new_structure_id if new_structure_id is not None else snapshot.structure_id,
            details={
                "snapshot_id": snapshot.id, "resolution": kind,
                "old_structure_id": snapshot.structure_id,
                "new_structure_id": new_structure_id,
            },
        ))
        await self.session.commit()
        return snapshot

    async def record_failure(
        self, guild_id: int, snapshot_id: int, actor_id: int, reason: str,
        *, outcome_unknown: bool = False,
    ) -> None:
        guild_id = _validate_recovery_id(guild_id, "Guild ID")
        snapshot_id = _validate_recovery_id(
            snapshot_id, "Snapshot ID", maximum=MAX_RECOVERY_SNAPSHOT_ID,
        )
        actor_id = _validate_recovery_id(actor_id, "Actor ID")
        if not isinstance(reason, str) or len(reason) > 2_000:
            raise StructureRecoveryError("Recovery failure reason must be a string of at most 2,000 characters.")
        if type(outcome_unknown) is not bool:
            raise ValueError("Recovery outcome_unknown flag must be a boolean.")
        snapshot = await self.session.scalar(select(GuildStructureSnapshot).where(
            GuildStructureSnapshot.id == snapshot_id,
            GuildStructureSnapshot.guild_id == guild_id,
        ).with_for_update())
        if snapshot is None:
            return
        if snapshot.status != "recovering":
            raise StructureRecoveryError("The structure snapshot is not in a recovery attempt.")
        if snapshot.status == "recovering" and not outcome_unknown:
            snapshot.status = "available"
            snapshot.recovery_started_at = None
        elif snapshot.status == "recovering" and outcome_unknown and snapshot.recovery_started_at is None:
            # Repair legacy/incomplete recovery markers so the stuck-recovery
            # reconciler has a durable age from which to measure its safety TTL.
            snapshot.recovery_started_at = datetime.now(UTC)
        # For an ambiguous Discord response, keep status=recovering. Existing
        # reconciliation commands can verify the recreated channel/role and
        # finalize it; a fresh authorization must not be allowed to duplicate it.
        event_type = (
            "structure_recovery_outcome_unknown"
            if outcome_unknown else "structure_recovery_failed"
        )
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type=event_type, actor_id=actor_id,
            target_id=snapshot.structure_id,
            resource_type="discord_channel" if snapshot.structure_type == "channel" else "discord_role",
            resource_id=snapshot.structure_id,
            details={
                "snapshot_id": snapshot.id,
                "reason": str(reason)[:500],
                "outcome": "unknown" if outcome_unknown else "failed",
            },
        ))
        await self.session.commit()


_MAX_DISCORD_PERMISSION_VALUE = (1 << 53) - 1


def _recovery_payload_integer(
    value: object, field: str, minimum: int, maximum: int,
) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise StructureRecoveryError(
            f"Stored recovery {field} must be an integer between {minimum} and {maximum}."
        )
    return value


def _recovery_payload_name(value: object, field: str) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 100
        or any(ord(character) < 32 for character in value)
    ):
        raise StructureRecoveryError(f"Stored recovery {field} must contain 1–100 printable characters.")
    return value


def _validated_structure_payload(snapshot: GuildStructureSnapshot) -> dict[str, object]:
    """Validate every persisted restore field before a Discord create request is sent."""
    payload = snapshot.payload
    if not isinstance(payload, dict):
        raise StructureRecoveryError("The stored structure snapshot payload must be an object.")

    if snapshot.structure_type == "role":
        allowed = {"name", "permissions", "colour", "hoist", "mentionable", "position"}
        if set(payload) - allowed:
            raise StructureRecoveryError("The stored role snapshot contains unsupported fields.")
        name = _recovery_payload_name(payload.get("name"), "role name")
        permissions = _recovery_payload_integer(
            payload.get("permissions"), "role permissions", 0, _MAX_DISCORD_PERMISSION_VALUE,
        )
        colour = _recovery_payload_integer(payload.get("colour"), "role colour", 0, 0xFFFFFF)
        if type(payload.get("hoist")) is not bool or type(payload.get("mentionable")) is not bool:
            raise StructureRecoveryError("Stored recovery role flags must be booleans.")
        position = _recovery_payload_integer(payload.get("position"), "role position", 1, 250)
        return {
            "name": name,
            "permissions": permissions,
            "colour": colour,
            "hoist": payload["hoist"],
            "mentionable": payload["mentionable"],
            "position": position,
        }

    if snapshot.structure_type != "channel":
        raise StructureRecoveryError("This structure type is not supported for recovery.")

    allowed = {
        "name", "type", "position", "category_id", "overwrites",
        "member_overwrites_omitted", "topic_omitted", "nsfw",
        "slowmode_delay", "bitrate", "user_limit",
    }
    if set(payload) - allowed:
        raise StructureRecoveryError("The stored channel snapshot contains unsupported fields.")

    name = _recovery_payload_name(payload.get("name"), "channel name")
    channel_type = payload.get("type")
    if not isinstance(channel_type, str) or channel_type not in SUPPORTED_CHANNEL_TYPES:
        raise StructureRecoveryError("The stored channel type is not supported for recovery.")
    position = _recovery_payload_integer(payload.get("position"), "channel position", 0, 500)

    category_id = payload.get("category_id")
    if category_id is not None:
        category_id = _validate_recovery_id(category_id, "Stored category ID")

    raw_overwrites = payload.get("overwrites", [])
    if not isinstance(raw_overwrites, list) or len(raw_overwrites) > 100:
        raise StructureRecoveryError("Stored channel overwrites must be a list of at most 100 entries.")
    overwrites: list[dict[str, int]] = []
    seen_role_ids: set[int] = set()
    for item in raw_overwrites:
        if not isinstance(item, dict) or set(item) != {"role_id", "allow", "deny"}:
            raise StructureRecoveryError("A stored permission overwrite has an invalid shape.")
        role_id = _validate_recovery_id(item["role_id"], "Stored overwrite role ID")
        if role_id in seen_role_ids:
            raise StructureRecoveryError("Stored channel overwrites must not repeat a role ID.")
        seen_role_ids.add(role_id)
        allow = _recovery_payload_integer(
            item["allow"], "overwrite allow bits", 0, _MAX_DISCORD_PERMISSION_VALUE,
        )
        deny = _recovery_payload_integer(
            item["deny"], "overwrite deny bits", 0, _MAX_DISCORD_PERMISSION_VALUE,
        )
        overwrites.append({"role_id": role_id, "allow": allow, "deny": deny})

    result: dict[str, object] = {
        "name": name,
        "type": channel_type,
        "position": position,
        "category_id": category_id,
        "overwrites": overwrites,
    }
    if "member_overwrites_omitted" in payload:
        result["member_overwrites_omitted"] = _recovery_payload_integer(
            payload["member_overwrites_omitted"], "omitted member overwrite count", 0, 100,
        )

    if channel_type == "text":
        if "topic_omitted" in payload and type(payload["topic_omitted"]) is not bool:
            raise StructureRecoveryError("Stored topic_omitted flag must be a boolean.")
        nsfw = payload.get("nsfw", False)
        if type(nsfw) is not bool:
            raise StructureRecoveryError("Stored text channel NSFW flag must be a boolean.")
        slowmode = _recovery_payload_integer(
            payload.get("slowmode_delay", 0), "text channel slowmode", 0, 21_600,
        )
        result.update({"nsfw": nsfw, "slowmode_delay": slowmode})
    elif channel_type == "voice":
        bitrate = _recovery_payload_integer(
            payload.get("bitrate", 64_000), "voice channel bitrate", 8_000, 384_000,
        )
        user_limit = _recovery_payload_integer(
            payload.get("user_limit", 0), "voice channel user limit", 0, 99,
        )
        result.update({"bitrate": bitrate, "user_limit": user_limit})
    return result


async def restore_structure_snapshot(
    guild: discord.Guild, snapshot: GuildStructureSnapshot, *, reason: str,
) -> tuple[discord.abc.GuildChannel | discord.Role, list[str]]:
    """Recreate one supported deleted structure without deleting or overwriting anything."""
    _validate_recovery_id(guild.id, "Guild ID")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 512:
        raise StructureRecoveryError("Recovery reason must contain 1–512 characters.")
    payload = _validated_structure_payload(snapshot)
    warnings: list[str] = []
    if snapshot.structure_type == "role":
        if guild.me is None:
            raise StructureRecoveryError("Calypsa's server member is not available for role recovery.")
        role = await guild.create_role(
            name=payload["name"],
            permissions=discord.Permissions(payload["permissions"]),
            colour=discord.Colour(payload["colour"]),
            hoist=payload["hoist"],
            mentionable=payload["mentionable"],
            reason=reason,
        )
        desired_position = payload["position"]
        try:
            await role.edit(position=min(desired_position, max(1, guild.me.top_role.position - 1)), reason=reason)
        except (discord.Forbidden, discord.HTTPException):
            warnings.append("The role was recreated, but its original position could not be restored.")
        return role, warnings
    if snapshot.structure_type != "channel":
        raise StructureRecoveryError("This structure type is not supported for recovery.")

    overwrites: dict[discord.Role, discord.PermissionOverwrite] = {}
    for item in payload.get("overwrites", []):
        role_id = item["role_id"]
        role = guild.default_role if role_id == guild.id else guild.get_role(role_id)
        if role is None:
            warnings.append(f"Permission overwrite for deleted role {role_id} was skipped.")
            continue
        overwrites[role] = discord.PermissionOverwrite.from_pair(
            discord.Permissions(int(item.get("allow", 0))),
            discord.Permissions(int(item.get("deny", 0))),
        )
    category = None
    category_id = payload.get("category_id")
    if category_id:
        candidate = guild.get_channel(int(category_id))
        if isinstance(candidate, discord.CategoryChannel):
            category = candidate
        else:
            warnings.append("The original category was unavailable; the channel was restored without a category.")
    name = payload["name"]
    position = min(payload["position"], len(guild.channels))
    channel_type = payload["type"]
    if channel_type == "text":
        channel = await guild.create_text_channel(
            name, category=category, position=position, overwrites=overwrites,
            nsfw=payload["nsfw"],
            slowmode_delay=payload["slowmode_delay"],
            reason=reason,
        )
    elif channel_type == "voice":
        channel = await guild.create_voice_channel(
            name, category=category, position=position, overwrites=overwrites,
            bitrate=payload["bitrate"],
            user_limit=payload["user_limit"],
            reason=reason,
        )
    elif channel_type == "category":
        channel = await guild.create_category(
            name, position=position, overwrites=overwrites, reason=reason[:512],
        )
    else:
        raise StructureRecoveryError("The saved channel type is not supported for recovery.")
    return channel, warnings
