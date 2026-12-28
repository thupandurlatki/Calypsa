# Encrypted PostgreSQL backups to Backblaze B2

Calypsa's full PostgreSQL database backup worker is opt-in and runs in the single bot
process. It is independent of `src/calypsa/backups.py`, which backs up only
guild configuration.

## Required Railway Bot variables

Set these on the **Calypsa bot service only**:

| Variable | Value |
| --- | --- |
| `BACKUP_ENABLED` | `true` |
| `B2_ENDPOINT_URL` | `https://s3.us-east-005.backblazeb2.com` |
| `B2_REGION` | `us-east-005` |
| `B2_BUCKET` | `calypsa-postgres-backups` |
| `B2_ACCESS_KEY_ID` | Backblaze Application Key ID |
| `B2_SECRET_ACCESS_KEY` | Backblaze Application Key (secret) |
| `BACKUP_ENCRYPTION_KEY` | Base64 encoding of exactly 32 random bytes |

Generate the encryption key locally with Python's standard library:

```sh
python -c "import base64,secrets; print(base64.b64encode(secrets.token_bytes(32)).decode())"
```

Never put credentials or the encryption key in Git, issue comments, logs, or
chat. Store the encryption key separately from B2 credentials; losing it makes
the client-side encrypted backups unrecoverable.

## Defaults and safety limits

- One full PostgreSQL custom-format dump per 24 hours, starting when the bot
  process starts.
- The bot's dedicated `Dockerfile.bot` installs the official PostgreSQL PGDG `postgresql-client-18` package, verifies the repository signing-key fingerprint during build, and asserts the resulting `pg_dump` major version is 18. The worker independently checks the binary version before connecting and fails closed if it is older than the PostgreSQL 18 server. Railway's Bot service must use `Dockerfile.bot` as its Dockerfile path.
- AES-256-GCM client-side encryption occurs before any upload.
- The object metadata contains SHA-256 of the encrypted object. After upload,
  Calypsa downloads the object and compares the complete remote SHA-256.
- Only a private bucket is accepted. Public ACL grants cause the backup to fail closed. Backblaze B2 buckets are always versioned; its S3-compatible API reports versioning as enabled and does not support disabling it.
- Retains the newest 14 backup object versions under `postgresql/`. The worker lists all versions (including noncurrent versions), counts their real storage size against the 8 GiB cap, and prunes old backups by exact `VersionId` only after a new encrypted upload passes full remote SHA-256 verification. It never uses key-only deletion, which would create hide markers while retaining old data.
- Refuses dumps larger than 256 MiB and refuses to upload when this bucket's
  backup prefix would exceed 8 GiB.
- No database restore is ever run automatically. Restore must be performed
  manually against a separate, disposable PostgreSQL instance first.

The 8 GiB cap is a per-bucket guard, not an account-wide billing cap. Backblaze's
first 10 GB is free; storage in other buckets on the same account also counts
toward that allowance. Keep total account storage below 10 GB and monitor the
Backblaze usage/billing page. Backblaze does not provide a hard spend cap in
this integration. Do not add a payment method or enable paid features to make
this workflow function.

## Restore outline

1. Download the desired encrypted object from the private bucket.
2. Decrypt it using the separately stored Base64 AES key and verify the GCM tag.
3. Verify the downloaded encrypted file's SHA-256 against the recorded object
   metadata or a separately retained checksum.
4. Use `pg_restore --list` to inspect the custom-format archive.
5. Restore only into a new disposable PostgreSQL database. Never point the
   restore command at the live Railway production database.

The code currently provides automated backup creation and upload verification;
it does not automatically perform or authorize a production restore.
