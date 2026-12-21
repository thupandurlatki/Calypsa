from calypsa.models import Base, GuildCaseCounter, AutoModActionPolicy, GuildMuteRoleSettings, GuildWarningPolicy, ModerationCase, ModerationCaseNote


def test_moderation_tables_are_registered() -> None:
    assert "guild_case_counters" in Base.metadata.tables
    assert "moderation_cases" in Base.metadata.tables
    assert GuildCaseCounter.__tablename__ == "guild_case_counters"
    assert ModerationCase.__tablename__ == "moderation_cases"


def test_case_number_is_unique_per_guild() -> None:
    constraints = ModerationCase.__table__.constraints
    assert any(
        getattr(constraint, "name", None) == "uq_moderation_cases_guild_case"
        for constraint in constraints
    )



def test_advanced_moderation_tables_are_registered() -> None:
    assert "guild_warning_policies" in Base.metadata.tables
    assert "moderation_case_notes" in Base.metadata.tables
    assert GuildWarningPolicy.__tablename__ == "guild_warning_policies"
    assert ModerationCaseNote.__tablename__ == "moderation_case_notes"
    assert ModerationCaseNote.note.type.length == 1000



def test_automod_action_policy_table_is_registered() -> None:
    assert "automod_action_policies" in Base.metadata.tables
    assert AutoModActionPolicy.__tablename__ == "automod_action_policies"
    assert AutoModActionPolicy.timeout_seconds.nullable is True



def test_audit_log_entries_can_reference_moderation_cases() -> None:
    from calypsa.models import AuditLogEntry

    column = AuditLogEntry.__table__.c.moderation_case_id
    assert column.nullable is True
    assert any(fk.target_fullname == "moderation_cases.id" for fk in column.foreign_keys)
    indexes = {index.name: list(index.columns.keys()) for index in AuditLogEntry.__table__.indexes}
    assert indexes["ix_audit_log_entries_case_created"] == ["moderation_case_id", "created_at", "id"]
    assert "ix_audit_log_entries_moderation_case_id" not in indexes


def test_audit_actor_target_composite_index_is_registered() -> None:
    from calypsa.models import AuditLogEntry

    indexes = {
        index.name: list(index.columns.keys())
        for index in AuditLogEntry.__table__.indexes
    }
    assert indexes["ix_audit_log_entries_guild_actor_target_id"] == [
        "guild_id", "actor_id", "target_id", "id",
    ]

def test_mute_role_settings_table_is_registered() -> None:
    assert "guild_mute_role_settings" in Base.metadata.tables
    assert GuildMuteRoleSettings.__tablename__ == "guild_mute_role_settings"
    assert GuildMuteRoleSettings.guild_id.primary_key is True
    assert GuildMuteRoleSettings.role_id.nullable is False
