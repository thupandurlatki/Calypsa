"""Shared SQLAlchemy metadata and persistence models."""
from __future__ import annotations
from datetime import datetime
from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint, func, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

class Base(DeclarativeBase):
    """Base for all persistent Calypsa models."""

class DiscordCommandSyncState(Base):
    """Last successfully synchronized Discord application-command definition hash."""
    __tablename__ = "discord_command_sync_states"
    scope: Mapped[str] = mapped_column(String(80), primary_key=True)
    command_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(),
    )


class GuildSettings(Base):
    __tablename__ = "guild_settings"
    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

class GuildRole(Base):
    __tablename__ = "guild_roles"
    __table_args__ = (UniqueConstraint("guild_id", "name", name="uq_guild_roles_guild_name"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(50), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

class RolePermission(Base):
    __tablename__ = "role_permissions"
    __table_args__ = (UniqueConstraint("role_id", "permission", name="uq_role_permissions_role_permission"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    role_id: Mapped[int] = mapped_column(ForeignKey("guild_roles.id", ondelete="CASCADE"), nullable=False, index=True)
    permission: Mapped[str] = mapped_column(String(100), nullable=False)

class MemberRoleAssignment(Base):
    __tablename__ = "member_role_assignments"
    __table_args__ = (UniqueConstraint("guild_id", "user_id", "role_id", name="uq_member_role_assignment"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    role_id: Mapped[int] = mapped_column(ForeignKey("guild_roles.id", ondelete="CASCADE"), nullable=False)
    granted_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

class PermissionOverride(Base):
    __tablename__ = "permission_overrides"
    __table_args__ = (UniqueConstraint("guild_id", "subject_type", "subject_id", "permission", name="uq_permission_override_subject"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    subject_type: Mapped[str] = mapped_column(String(10), nullable=False)
    subject_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    permission: Mapped[str] = mapped_column(String(100), nullable=False)
    allowed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

class PermissionExemption(Base):
    __tablename__ = "permission_exemptions"
    __table_args__ = (UniqueConstraint("guild_id", "subject_type", "subject_id", "scope", name="uq_permission_exemption_subject"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    subject_type: Mapped[str] = mapped_column(String(10), nullable=False)
    subject_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    scope: Mapped[str] = mapped_column(String(100), nullable=False, default="moderation")
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class GuildCaseCounter(Base):
    __tablename__ = "guild_case_counters"
    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    last_case_number: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class ModerationCase(Base):
    __tablename__ = "moderation_cases"
    __table_args__ = (
        UniqueConstraint("guild_id", "case_number", name="uq_moderation_cases_guild_case"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    case_number: Mapped[int] = mapped_column(Integer, nullable=False)
    target_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    moderator_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    reason: Mapped[str] = mapped_column(String(1000), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class MassbanApprovalRequest(Base):
    """Durable second-staff approval request for a bounded massban batch."""
    __tablename__ = "massban_approval_requests"
    __table_args__ = (
        Index("ix_massban_approval_guild_status_expiry", "guild_id", "status", "expires_at"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    requester_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    target_user_ids: Mapped[list[int]] = mapped_column(JSON, nullable=False)
    reason: Mapped[str] = mapped_column(String(1000), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending_approval", index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    reviewer_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    results: Mapped[list[dict[str, object]] | None] = mapped_column(JSON, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())



class ChannelLockState(Base):
    """Saved @everyone permission overwrite for a channel locked by Calypsa."""
    __tablename__ = "channel_lock_states"
    __table_args__ = (
        UniqueConstraint("guild_id", "channel_id", name="uq_channel_lock_state_guild_channel"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    original_overwrite: Mapped[dict[str, int | bool]] = mapped_column(JSON, nullable=False)
    locked_by: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class ChannelLockdownSlowmodeState(Base):
    """Original slowmode values saved by a server-wide emergency slowmode operation."""
    __tablename__ = "channel_lockdown_slowmode_states"
    __table_args__ = (
        UniqueConstraint("guild_id", "channel_id", name="uq_channel_lockdown_slowmode_guild_channel"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    original_slowmode_delay: Mapped[int] = mapped_column(Integer, nullable=False)
    original_default_thread_slowmode_delay: Mapped[int | None] = mapped_column(Integer, nullable=True)
    locked_by: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active", server_default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class GuildAuditSettings(Base):
    """Per-guild destination for optional Discord audit notifications."""
    __tablename__ = "guild_audit_settings"
    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    log_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    audit_history_retention_days: Mapped[int] = mapped_column(Integer, nullable=False, default=365, server_default="365")
    reliability_alerts_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    reliability_alert_cooldown_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=900, server_default="900")
    reliability_alert_fingerprint: Mapped[str | None] = mapped_column(String(200), nullable=True)
    reliability_alert_status: Mapped[str] = mapped_column(String(16), nullable=False, default="idle", server_default="idle")
    reliability_alert_claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reliability_alert_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class AuditLogEntry(Base):
    """Append-only metadata record for a supported Discord gateway event."""
    __tablename__ = "audit_log_entries"
    __table_args__ = (
        Index(
            "ix_audit_log_entries_guild_resource_created",
            "guild_id", "resource_type", "resource_id", "created_at", "id",
        ),
        Index("ix_audit_log_entries_guild_created", "guild_id", "created_at", "id"),
        Index("ix_audit_log_entries_guild_id_order", "guild_id", "id"),
        Index("ix_audit_log_entries_guild_event_type_id", "guild_id", "event_type", "id"),
        Index("ix_audit_log_entries_guild_actor_id", "guild_id", "actor_id", "id"),
        Index("ix_audit_log_entries_guild_target_id", "guild_id", "target_id", "id"),
        Index(
            "ix_audit_log_entries_guild_actor_target_id",
            "guild_id", "actor_id", "target_id", "id",
        ),
        Index("ix_audit_log_entries_case_created", "moderation_case_id", "created_at", "id"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    actor_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    target_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    moderation_case_id: Mapped[int | None] = mapped_column(
        ForeignKey("moderation_cases.id", ondelete="SET NULL"), nullable=True
    )
    resource_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    resource_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    details: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )



class AuditNotificationOutbox(Base):
    """Durable payload for an audit notification awaiting delivery."""
    __tablename__ = "audit_notification_outbox"
    __table_args__ = (
        Index("ix_audit_outbox_status_available", "status", "available_at", "id"),
        Index("ix_audit_outbox_status_claimed", "status", "claimed_at", "id"),
        Index("ix_audit_outbox_status_delivered", "status", "delivered_at", "id"),
        Index("ix_audit_outbox_status_created", "status", "created_at", "id"),
        Index("ix_audit_outbox_entry_status", "audit_log_entry_id", "status"),
        Index("ix_audit_outbox_guild_status_created", "guild_id", "status", "created_at", "id"),
        Index("ix_audit_outbox_guild_status_claimed", "guild_id", "status", "claimed_at"),
        Index("ix_audit_outbox_guild_status_failure", "guild_id", "status", "last_failure_category"),
        Index("ix_audit_outbox_guild_created", "guild_id", "created_at"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    audit_log_entry_id: Mapped[int] = mapped_column(
        ForeignKey("audit_log_entries.id", ondelete="CASCADE"), nullable=False
    )
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", server_default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_failure_category: Mapped[str | None] = mapped_column(String(50), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class AuditNotificationAttempt(Base):
    """One durable delivery attempt for an audit notification outbox row."""
    __tablename__ = "audit_notification_attempts"
    __table_args__ = (
        Index("ix_audit_attempt_outbox_started", "outbox_id", "started_at"),
        Index("ix_audit_attempt_outbox_number_finished", "outbox_id", "attempt_number", "finished_at"),
        Index("ix_audit_attempt_outbox_finished_id", "outbox_id", "finished_at", "id"),
        Index("ix_audit_attempt_outcome_started", "outcome", "started_at"),
        Index("ix_audit_attempt_outbox_outcome", "outbox_id", "outcome"),
        Index("ix_audit_attempt_outbox_id", "outbox_id", "id"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    outbox_id: Mapped[int] = mapped_column(ForeignKey("audit_notification_outbox.id", ondelete="CASCADE"), nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    outcome: Mapped[str] = mapped_column(String(24), nullable=False, default="processing", server_default="processing")
    failure_category: Mapped[str | None] = mapped_column(String(50), nullable=True)
    retry_delay_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)



class GuildAutoModSettings(Base):
    """Per-guild AutoMod switches and conservative detection thresholds."""
    __tablename__ = "guild_automod_settings"
    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    spam_threshold: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    spam_window_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=8)
    mention_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    emoji_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    max_attachments: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    block_links: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    block_invites: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class AutoModRule(Base):
    """Guild-specific keyword and blocked-domain rule."""
    __tablename__ = "automod_rules"
    __table_args__ = (
        UniqueConstraint("guild_id", "rule_type", "value", name="uq_automod_rule_guild_type_value"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    rule_type: Mapped[str] = mapped_column(String(20), nullable=False)
    value: Mapped[str] = mapped_column(String(253), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class AutoModIncident(Base):
    """Metadata-only record of an AutoMod enforcement decision."""
    __tablename__ = "automod_incidents"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    rule_type: Mapped[str] = mapped_column(String(30), nullable=False)
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    reason: Mapped[str] = mapped_column(String(300), nullable=False)
    details: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )


class GuildQuarantineSettings(Base):
    """Per-guild account-age quarantine policy."""
    __tablename__ = "guild_quarantine_settings"
    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    quarantine_role_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    min_account_age_days: Mapped[int] = mapped_column(Integer, nullable=False, default=7)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class QuarantineRecord(Base):
    """Current and historical account-age quarantine state for a member."""
    __tablename__ = "quarantine_records"
    __table_args__ = (
        UniqueConstraint("guild_id", "user_id", name="uq_quarantine_record_guild_user"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    role_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    released_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )



class GuildSecuritySettings(Base):
    """Guild-scoped anti-raid, anti-nuke and honeypot configuration."""
    __tablename__ = "guild_security_settings"
    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    raid_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    raid_join_threshold: Mapped[int] = mapped_column(Integer, nullable=False, default=8)
    raid_window_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    anti_nuke_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    nuke_action_threshold: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    nuke_window_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    honeypot_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    alert_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class SecurityAllowlist(Base):
    """Explicitly trusted members excluded from security detections."""
    __tablename__ = "security_allowlist"
    __table_args__ = (
        UniqueConstraint("guild_id", "user_id", name="uq_security_allowlist_guild_user"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SecurityIncident(Base):
    """Metadata-only security incident record."""
    __tablename__ = "security_incidents"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    actor_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    target_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    details: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )


class GuildAutoRole(Base):
    """Optional Discord role granted automatically to new human members."""
    __tablename__ = "guild_auto_roles"
    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    role_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class ReactionRole(Base):
    """Persistent reaction-to-role mapping."""
    __tablename__ = "reaction_roles"
    __table_args__ = (UniqueConstraint("guild_id", "message_id", "emoji", name="uq_reaction_role_mapping"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    message_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    emoji: Mapped[str] = mapped_column(String(100), nullable=False)
    role_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class TemporaryDiscordRole(Base):
    """Durable expiry record for a temporary Discord role assignment."""
    __tablename__ = "temporary_discord_roles"
    __table_args__ = (
        UniqueConstraint("guild_id", "user_id", "role_id", name="uq_temporary_discord_role"),
        Index("ix_temporary_discord_roles_expires_at", "expires_at"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    role_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    granted_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class PersistedDiscordRole(Base):
    """Durable role assignment reapplied when a member rejoins a guild."""
    __tablename__ = "persisted_discord_roles"
    __table_args__ = (
        UniqueConstraint("guild_id", "user_id", "role_id", name="uq_persisted_discord_role"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    role_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class GuildPersistentRoleSettings(Base):
    """Per-guild opt-in for safe role snapshots across member departures."""
    __tablename__ = "guild_persistent_role_settings"
    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now(),
    )


class PersistentDiscordRoleSnapshot(Base):
    """The last safe, restorable Discord role set for one member in one guild."""
    __tablename__ = "persistent_discord_role_snapshots"
    __table_args__ = (
        UniqueConstraint("guild_id", "user_id", name="uq_persistent_discord_role_snapshot_guild_user"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    role_ids: Mapped[list[int]] = mapped_column(JSON, nullable=False, default=list)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    restored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class GuildCommunitySettings(Base):
    """Guild destinations and member-facing community greeting templates."""
    __tablename__ = "guild_community_settings"
    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    suggestion_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    report_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    welcome_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    welcome_message: Mapped[str | None] = mapped_column(String(1500), nullable=True)
    welcome_dm_message: Mapped[str | None] = mapped_column(String(1500), nullable=True)
    welcome_include_bots: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    leave_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    leave_message: Mapped[str | None] = mapped_column(String(1500), nullable=True)
    boost_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    boost_message: Mapped[str | None] = mapped_column(String(1500), nullable=True)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class GuildInviteSnapshot(Base):
    """Last observed use counts for active guild invite codes."""
    __tablename__ = "guild_invite_snapshots"
    __table_args__ = (
        UniqueConstraint("guild_id", "code", name="uq_guild_invite_snapshots_guild_code"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    inviter_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    uses: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_uses: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_age: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    temporary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class GuildMemberInviteAttribution(Base):
    """Best-effort, durable invite attribution for each guild member join."""
    __tablename__ = "guild_member_invite_attributions"
    __table_args__ = (
        UniqueConstraint("guild_id", "member_id", name="uq_guild_member_invite_attribution"),
        Index("ix_guild_member_invite_attributions_recent", "guild_id", "joined_at", "id"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    member_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    inviter_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    invite_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    account_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class GuildCounter(Base):
    """ServerStats-style live channel counter configuration."""
    __tablename__ = "guild_counters"
    __table_args__ = (
        UniqueConstraint("guild_id", "channel_id", "metric", name="uq_guild_counters_guild_channel_metric"),
        Index("ix_guild_counters_guild_enabled", "guild_id", "enabled"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    metric: Mapped[str] = mapped_column(String(32), nullable=False)
    label_format: Mapped[str] = mapped_column(String(90), nullable=False, default="{metric}: {value}")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class GuildCustomCommand(Base):
    """Safe per-guild autoresponder/custom-command definition."""
    __tablename__ = "guild_custom_commands"
    __table_args__ = (
        UniqueConstraint("guild_id", "trigger", name="uq_guild_custom_commands_guild_trigger"),
        Index("ix_guild_custom_commands_guild_enabled", "guild_id", "enabled"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    trigger: Mapped[str] = mapped_column(String(64), nullable=False)
    response: Mapped[str] = mapped_column(String(2000), nullable=False)
    cooldown_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class GuildStarboardSettings(Base):
    """Guild-scoped starboard configuration."""
    __tablename__ = "guild_starboard_settings"
    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    emoji: Mapped[str] = mapped_column(String(16), nullable=False, default="⭐")
    threshold: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class StarboardEntry(Base):
    """Current starboard projection for one source message."""
    __tablename__ = "starboard_entries"
    __table_args__ = (
        UniqueConstraint("guild_id", "message_id", name="uq_starboard_entries_guild_message"),
        Index("ix_starboard_entries_guild_channel", "guild_id", "channel_id"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    author_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    starboard_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    reaction_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class GuildStickyMessage(Base):
    """One persistent sticky message per guild channel."""
    __tablename__ = "guild_sticky_messages"
    __table_args__ = (
        UniqueConstraint("guild_id", "channel_id", name="uq_guild_sticky_messages_guild_channel"),
        Index("ix_guild_sticky_messages_guild_enabled", "guild_id", "enabled"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    content: Mapped[str] = mapped_column(String(2000), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    last_posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class CommunityPoll(Base):
    """Persistent poll metadata; option labels are stored without message content."""
    __tablename__ = "community_polls"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    message_id: Mapped[int] = mapped_column(BigInteger, nullable=False, unique=True)
    creator_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    question: Mapped[str] = mapped_column(String(250), nullable=False)
    options: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    closed_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    final_results: Mapped[list[int] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class CommunitySuggestion(Base):
    """Suggestion submitted by a member and routed to staff review."""
    __tablename__ = "community_suggestions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    author_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    content: Mapped[str] = mapped_column(String(1500), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    reviewed_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CommunityReport(Base):
    """Member report routed privately to a configured staff channel."""
    __tablename__ = "community_reports"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    reporter_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    target_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reason: Mapped[str] = mapped_column(String(1000), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="open")
    resolved_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class MemberAFK(Base):
    """Persistent AFK status for a member in a guild."""
    __tablename__ = "member_afk"
    __table_args__ = (UniqueConstraint("guild_id", "user_id", name="uq_member_afk_guild_user"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    reason: Mapped[str] = mapped_column(String(200), nullable=False, default="AFK")
    since: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class CommunityGiveaway(Base):
    """Persistent giveaway state; entrants are stored by Discord user ID."""
    __tablename__ = "community_giveaways"
    __table_args__ = (
        Index("ix_community_giveaways_announcement_due", "announcement_sent_at", "ends_at", "id"),
        Index(
            "ix_community_giveaways_announcement_claim_due",
            "announcement_sent_at", "announcement_claimed_at", "ends_at", "id",
        ),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    message_id: Mapped[int] = mapped_column(BigInteger, nullable=False, unique=True)
    host_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    prize: Mapped[str] = mapped_column(String(200), nullable=False)
    winner_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    entrants: Mapped[list[int]] = mapped_column(JSON, nullable=False, default=list)
    winners: Mapped[list[int]] = mapped_column(JSON, nullable=False, default=list)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    announcement_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    announcement_claim_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    announcement_claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class GuildTicketSettings(Base):
    """Per-guild ticket category, staff role and transcript destination."""
    __tablename__ = "guild_ticket_settings"
    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    category_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    staff_role_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    transcript_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class CommunityTicketPanel(Base):
    """Persistent guild/channel/message binding for a ticket-opening panel."""
    __tablename__ = "community_ticket_panels"
    __table_args__ = (
        Index("ix_community_ticket_panels_guild_id", "guild_id"),
        UniqueConstraint("message_id", name="uq_community_ticket_panels_message_id"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class CommunityTicket(Base):
    """Persistent ticket lifecycle and closed transcript."""
    __tablename__ = "community_tickets"
    __table_args__ = (
        Index(
            "uq_community_tickets_open_guild_opener",
            "guild_id", "opener_id", unique=True,
            postgresql_where=text("status = 'open'"),
            sqlite_where=text("status = 'open'"),
        ),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False, unique=True)
    opener_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="open")
    closed_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    transcript: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ModerationBlacklist(Base):
    """Guild-level blacklist enforced when a listed account joins."""
    __tablename__ = "moderation_blacklist"
    __table_args__ = (UniqueConstraint("guild_id", "user_id", name="uq_moderation_blacklist_guild_user"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    reason: Mapped[str] = mapped_column(String(1000), nullable=False)
    added_by: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

class GuildMuteRoleSettings(Base):
    """Configured Discord role used for timed role-based moderation mutes."""
    __tablename__ = "guild_mute_role_settings"
    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    role_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class GuildWarningPolicy(Base):
    """Per-guild warning escalation policy; disabled until explicitly configured."""
    __tablename__ = "guild_warning_policies"
    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    threshold: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    window_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=2592000)
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=3600)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

class ModerationCaseNote(Base):
    """Private staff note attached to a durable moderation case."""
    __tablename__ = "moderation_case_notes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    case_number: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    author_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    note: Mapped[str] = mapped_column(String(1000), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

class AutoModActionPolicy(Base):
    """Per-guild punishment action for a detected AutoMod violation type."""
    __tablename__ = "automod_action_policies"
    __table_args__ = (UniqueConstraint("guild_id", "rule_type", name="uq_automod_action_policy_guild_rule"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    rule_type: Mapped[str] = mapped_column(String(30), nullable=False)
    action: Mapped[str] = mapped_column(String(20), nullable=False, default="delete")
    timeout_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

class GuildStructureSnapshot(Base):
    """Metadata-only snapshot of a deleted Discord role or channel."""
    __tablename__ = "guild_structure_snapshots"
    __table_args__ = (
        Index("ix_structure_snapshots_guild_type_created", "guild_id", "structure_type", "created_at"),
        Index("ix_structure_snapshots_guild_structure", "guild_id", "structure_type", "structure_id"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    structure_type: Mapped[str] = mapped_column(String(20), nullable=False)
    structure_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    actor_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="available", server_default="available")
    recovery_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    recovered_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    recovered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), index=True)


class GuildStructureRecoveryRequest(Base):
    """Short-lived, actor-bound, single-use authorization for structure recovery."""
    __tablename__ = "guild_structure_recovery_requests"
    __table_args__ = (
        UniqueConstraint("request_id", name="uq_structure_recovery_request_id"),
        Index("ix_structure_recovery_guild_actor_expiry", "guild_id", "actor_id", "expires_at"),
        Index("ix_guild_structure_recovery_requests_expires_at", "expires_at"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    request_id: Mapped[str] = mapped_column(String(36), nullable=False)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    snapshot_id: Mapped[int] = mapped_column(
        ForeignKey("guild_structure_snapshots.id", ondelete="CASCADE"), nullable=False, index=True
    )
    actor_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    snapshot_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    preview_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class GuildBackup(Base):
    """Immutable, checksummed configuration snapshot for one guild."""
    __tablename__ = "guild_backups"
    __table_args__ = (UniqueConstraint("guild_id", "backup_id", name="uq_guild_backups_guild_backup"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    backup_id: Mapped[str] = mapped_column(String(36), nullable=False)
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
    checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class GuildBackupRestoreRequest(Base):
    """Short-lived, actor-bound, single-use authorization for a future restore."""
    __tablename__ = "guild_backup_restore_requests"
    __table_args__ = (UniqueConstraint("request_id", name="uq_backup_restore_request_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    request_id: Mapped[str] = mapped_column(String(36), nullable=False)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    backup_id: Mapped[str] = mapped_column(String(36), nullable=False)
    actor_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    backup_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    preview_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())



class ScheduledJob(Base):
    """Durable, leased automation job with bounded retries."""
    __tablename__ = "scheduled_jobs"
    __table_args__ = (
        UniqueConstraint("guild_id", "idempotency_key", name="uq_scheduled_jobs_guild_idempotency"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    job_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued", index=True)
    run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    lease_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    reviewed_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    delivery_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivery_resolved_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    delivery_resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivery_resolution: Mapped[str | None] = mapped_column(String(20), nullable=True)
    delivery_resolution_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class DashboardSession(Base):
    """Encrypted server-side OAuth session; raw session IDs and tokens are never stored."""
    __tablename__ = "dashboard_sessions"
    __table_args__ = (
        Index("ix_dashboard_sessions_user_expiry", "discord_user_id", "expires_at"),
        Index("ix_dashboard_sessions_expiry", "expires_at"),
    )
    session_id_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    discord_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    username: Mapped[str] = mapped_column(String(100), nullable=False)
    access_token_ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    refresh_token_ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    access_token_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
