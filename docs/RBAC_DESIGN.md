# RBAC Design

## Scope and safety

Calypsa RBAC is guild-scoped application authorization. It does not replace Discord's own permission checks, role hierarchy, bot permissions, or the guild-owner boundary. Every destructive action must pass both Calypsa authorization and Discord capability/hierarchy validation.

## Built-in roles

- **Admin**: broad Calypsa management permissions, including RBAC management.
- **Moderator**: common moderation and channel-maintenance permissions, including the configured timed mute-role workflow.
- **Trusted**: limited community utility permissions.

Built-in roles are created through `RBACService.ensure_builtin_roles`. On each initialization, missing baseline grants are backfilled for existing system roles while administrator-added grants are preserved. Same-named non-system roles are left untouched. The operation is idempotent; it does not overwrite customized grants.

## Permission keys

Use stable dotted keys such as `moderation.warn`, `moderation.timeout`, `moderation.mute_role.manage`, `moderation.ban`, `channels.lock`, `security.antiraid.manage`, and `rbac.manage`. A trailing `.*` grants a namespace; `*` grants all Calypsa permissions.

## Evaluation order

1. Discord guild owner bypasses Calypsa role policy.
2. Explicit deny override.
3. Explicit allow override.
4. Any matching permission from assigned, non-expired managed roles or supplied Discord role IDs.
5. Deny by default.

An explicit deny always wins over an explicit allow or role grant. Guild owner bypass is only an application-level decision; Discord still governs API capabilities.

## Assignments and hierarchy

Managed role priority is enforced for role creation, deletion, permission changes, assignment and revocation. Non-owner actors must hold `rbac.manage` and a strictly higher managed-role priority than the role they administer. New roles must be below the actor's highest managed role. Built-in system roles cannot be deleted. Built-in roles are initialized idempotently for connected guilds. These are Calypsa-managed roles, not Discord server roles; they do not grant Discord API permissions.

## Exemptions

Exemptions are separate from authorization. They identify users or roles immune to a named scope (for example `moderation`, `automod`, or `*`). An exemption must never grant permission to perform an action.

## Role management commands

The `/role` command group provides `list`, `create`, `delete`, `assign`,
`revoke`, and `permission` subcommands. Mutations require the service-level
RBAC and hierarchy checks and explicitly commit their database transaction.
Assignments may optionally expire after a bounded number of hours. The guild
owner bypasses Calypsa RBAC; non-owners cannot manage equal- or higher-priority
roles or assign a role to themselves through the command.

## Migration

Apply with `alembic upgrade head` after setting `DATABASE_URL`. The RBAC migration is additive and has a downgrade path. Back up production data before applying migrations.


## Two-person massban approval

Massban initiation, bypass and review are deliberately separate permissions. `moderation.massban` allows a moderator to submit a bounded request; `moderation.massban.approve` allows a different staff member to inspect, approve or reject it. The built-in Moderator role receives `moderation.massban.approve` but does not receive `moderation.massban` or `moderation.massban.bypass_approval` by default. `moderation.massban.bypass_approval` is an explicit opt-in permission: a holder who also has `moderation.massban` can request direct execution without a second-staff approval. The shared direct-execution service is the final authorization boundary and rechecks `moderation.massban`, `moderation.massban.bypass_approval`, and `moderation.ban` together before writing the bypass audit event or running any ban (Part 566); command-level checks remain as early feedback and slash confirmation-time protection. Direct execution still passes through `ModerationService`, which enforces Discord Ban Members permission, target exemptions and role hierarchy and creates normal moderation cases. Every direct bypass writes a `massban_approval_bypassed` audit event with actor and target IDs. Without the bypass permission, the ordinary independent-review route remains in force: the reviewer must hold `moderation.massban.approve` and `moderation.ban`, and cannot be the requester. Admin wildcard and guild-owner RBAC bypass include the catalog permissions; Moderator does not receive bypass by default.


## Permission autocomplete and complete catalog

Discord limits an autocomplete response to 25 choices. The `/role permission`
option therefore shows up to 25 relevant matches at a time, not all 40 catalog
entries in a single empty-query dropdown. Type a namespace such as
`moderation.`, a permission segment, or more of the key to narrow the matches;
all registered keys remain searchable. To browse every key without filtering,
use `/permission-catalog` or `;permission-catalog` (20 entries per page).
This is a Discord client/API limit, not a missing or truncated RBAC catalog.
