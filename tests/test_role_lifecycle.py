from calypsa.models import GuildAutoRole, ReactionRole, TemporaryDiscordRole
from calypsa.role_lifecycle import RoleLifecycleService, RoleLifecycleError

def test_role_lifecycle_models_are_registered():
    assert "guild_auto_roles" in GuildAutoRole.metadata.tables
    assert "reaction_roles" in ReactionRole.metadata.tables
    assert "temporary_discord_roles" in TemporaryDiscordRole.metadata.tables

def test_role_lifecycle_service_exposes_core_operations():
    assert callable(RoleLifecycleService.set_autorole)
    assert callable(RoleLifecycleService.add_reaction_role)
    assert callable(RoleLifecycleService.grant_temporary_role)
    assert callable(RoleLifecycleService.due_temporary_roles)
    assert issubclass(RoleLifecycleError, ValueError)
