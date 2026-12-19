from calypsa.prefix_commands import PrefixCommands
from calypsa.security import QuarantineService
from calypsa.models import GuildQuarantineSettings, QuarantineRecord


def test_prefix_commands_are_registered_on_cog() -> None:
    names = {command.name for command in PrefixCommands.__cog_commands__}
    assert {
        "ping", "warn", "timeout", "kick", "ban", "purge",
        "lock", "unlock", "automod", "quarantine",
    } <= names


def test_quarantine_models_are_in_shared_metadata() -> None:
    assert "guild_quarantine_settings" in GuildQuarantineSettings.metadata.tables
    assert "quarantine_records" in QuarantineRecord.metadata.tables


def test_quarantine_service_exposes_join_screening_and_release() -> None:
    assert callable(QuarantineService.quarantine_if_new)
    assert callable(QuarantineService.release)
    assert callable(QuarantineService.configure)
