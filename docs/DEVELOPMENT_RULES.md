# Development Rules

1. Make focused changes and inspect existing files before replacing them.
2. Never delete or repurpose `.gitkeep` placeholders without an explicit need.
3. Never commit tokens, passwords, private keys, database URLs, or real `.env` files.
4. Read configuration from environment variables and validate it at startup.
5. Do not silently swallow exceptions; log actionable context without logging secrets.
6. Check both Calypsa authorization and Discord permissions/role hierarchy before actions.
7. Treat destructive moderation, recovery, and mass actions as high-risk operations.
8. Use persistent storage for cases, configuration, tickets, giveaways, and scheduled work.
9. Add tests for permission boundaries, failure paths, and security-sensitive behavior.
10. Document feature status honestly; distinguish implemented, partial, and planned work.
