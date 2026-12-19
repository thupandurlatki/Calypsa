from calypsa.models import Base, GuildCaseCounter, ModerationCase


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
