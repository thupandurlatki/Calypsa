# RBAC Design

## Scope and safety

Calypsa RBAC is guild-scoped application authorization. It does not replace Discord's own permission checks, role hierarchy, bot permissions, or the guild-owner boundary. Every destructive action must pass both Calypsa authorization and Discord capability/hierarchy validation.

## Built-in roles

- **Admin**: broad Calypsa management permissions, including RBAC management.
- **Moderator**: common moderation and channel-maintenance permissions.
- **Trusted**: limited community utility permissions.

Built-in roles are created through `RBACService.ensure_builtin_roles`. Existing built-in roles are not silently overwritten when this method runs again. Administrators can customize grants in the database.

## Permission keys

Use stable dotted keys such as `moderation.warn`, `moderation.timeout`, `moderation.ban`, `channels.lock`, `security.antiraid.manage`, and `rbac.manage`. A trailing `.*` grants a namespace; `*` grants all Calypsa permissions.

## Evaluation order

1. Discord guild owner bypasses Calypsa role policy.
2. Explicit deny override.
3. Explicit allow override.
4. Any matching permission from assigned, non-expired managed roles or supplied Discord role IDs.
5. Deny by default.

An explicit deny always wins over an explicit allow or role grant. Guild owner bypass is only an application-level decision; Discord still governs API capabilities.

## Assignments and hierarchy

Managed role priority is stored for administrative hierarchy workflows. This first iteration persists priority but does not yet enforce who may grant/revoke roles. Before exposing role-management commands, add actor-vs-target priority checks and Discord role hierarchy checks.

## Exemptions

Exemptions are separate from authorization. They identify users or roles immune to a named scope (for example `moderation`, `automod`, or `*`). An exemption must never grant permission to perform an action.

## Migration

Apply with `alembic upgrade head` after setting `DATABASE_URL`. The RBAC migration is additive and has a downgrade path. Back up production data before applying migrations.
