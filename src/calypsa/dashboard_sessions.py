"""Encrypted, revocable server-side Discord OAuth sessions."""
from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from calypsa.models import DashboardSession


class DashboardSessionError(RuntimeError):
    """Raised when a dashboard session cannot be safely stored or decrypted."""


@dataclass(frozen=True, slots=True)
class DashboardSessionIdentity:
    user_id: str
    username: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class DashboardSessionData:
    user_id: str
    username: str
    access_token: str
    refresh_token: str
    access_token_expires_at: datetime
    expires_at: datetime


class DashboardSessionStore:
    """Persists only hashed session IDs and encrypted OAuth credentials."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession], secret: str) -> None:
        if len(secret) < 32:
            raise ValueError("Dashboard session secret must contain at least 32 characters.")
        key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode("utf-8")).digest())
        self.sessions = sessions
        self.fernet = Fernet(key)

    @staticmethod
    def _current_time(now: datetime | None = None) -> datetime:
        if now is None:
            return datetime.now(UTC)
        if not isinstance(now, datetime) or now.tzinfo is None:
            raise DashboardSessionError("Dashboard session timestamps must be timezone-aware.")
        try:
            if now.utcoffset() is None:
                raise DashboardSessionError("Dashboard session timestamps must be timezone-aware.")
            return now.astimezone(UTC)
        except (OverflowError, ValueError) as exc:
            raise DashboardSessionError("Dashboard session timestamp is invalid.") from exc

    @staticmethod
    def _session_is_expired(expires_at: datetime, current: datetime) -> bool:
        # SQLite drops timezone metadata for DateTime(timezone=True); treat
        # those persisted UTC values consistently with PostgreSQL timestamps.
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        else:
            expires_at = expires_at.astimezone(UTC)
        return expires_at <= current

    @staticmethod
    def _session_hash(session_id: str) -> str:
        if (
            not isinstance(session_id, str)
            or not 32 <= len(session_id) <= 128
            or not session_id.isascii()
            or any(not (character.isalnum() or character in "_-") for character in session_id)
        ):
            raise DashboardSessionError("Invalid dashboard session identifier.")
        return hashlib.sha256(session_id.encode("ascii")).hexdigest()

    def _encrypt(self, value: str) -> str:
        return self.fernet.encrypt(value.encode("utf-8")).decode("ascii")

    def _decrypt(self, value: str) -> str:
        try:
            return self.fernet.decrypt(value.encode("ascii")).decode("utf-8")
        except (InvalidToken, UnicodeError, ValueError) as exc:
            raise DashboardSessionError("Stored dashboard credentials could not be decrypted.") from exc

    async def create(
        self,
        session_id: str,
        *,
        user_id: str,
        username: str,
        access_token: str,
        refresh_token: str,
        expires_in: int,
        now: datetime | None = None,
    ) -> DashboardSessionData:
        if (
            not isinstance(user_id, str) or not user_id.isascii() or not user_id.isdigit()
            or len(user_id) > 19 or not 1 <= int(user_id) <= 9_223_372_036_854_775_807
            or not isinstance(username, str) or not username
            or not isinstance(access_token, str) or not access_token
            or not isinstance(refresh_token, str) or not refresh_token
        ):
            raise DashboardSessionError("Discord OAuth session data is incomplete or outside the accepted ID range.")
        if (
            isinstance(expires_in, bool) or not isinstance(expires_in, int)
            or not 1 <= expires_in <= 31_536_000
        ):
            raise DashboardSessionError("Discord access-token lifetime is outside the accepted range.")
        current = self._current_time(now)
        access_expires = current + timedelta(seconds=expires_in)
        session_expires = current + timedelta(days=30)
        row = DashboardSession(
            session_id_hash=self._session_hash(session_id),
            discord_user_id=int(user_id),
            username=username[:100],
            access_token_ciphertext=self._encrypt(access_token),
            refresh_token_ciphertext=self._encrypt(refresh_token),
            access_token_expires_at=access_expires,
            expires_at=session_expires,
            last_seen_at=current,
        )
        async with self.sessions() as session:
            session.add(row)
            await session.commit()
        return DashboardSessionData(
            user_id=user_id,
            username=username[:100],
            access_token=access_token,
            refresh_token=refresh_token,
            access_token_expires_at=access_expires,
            expires_at=session_expires,
        )

    async def get(self, session_id: str, *, now: datetime | None = None) -> DashboardSessionData | None:
        current = self._current_time(now)
        async with self.sessions() as session:
            row = await session.scalar(select(DashboardSession).where(
                DashboardSession.session_id_hash == self._session_hash(session_id),
                DashboardSession.revoked_at.is_(None),
                DashboardSession.expires_at > current,
            ))
            if row is None:
                return None
            row.last_seen_at = current
            data = DashboardSessionData(
                user_id=str(row.discord_user_id),
                username=row.username,
                access_token=self._decrypt(row.access_token_ciphertext),
                refresh_token=self._decrypt(row.refresh_token_ciphertext),
                access_token_expires_at=row.access_token_expires_at,
                expires_at=row.expires_at,
            )
            await session.commit()
            return data

    async def get_identity(
        self, session_id: str, *, now: datetime | None = None,
    ) -> DashboardSessionIdentity | None:
        """Load the browser-visible identity without decrypting OAuth credentials."""
        current = self._current_time(now)
        async with self.sessions() as session:
            row = await session.scalar(select(DashboardSession).where(
                DashboardSession.session_id_hash == self._session_hash(session_id),
                DashboardSession.revoked_at.is_(None),
                DashboardSession.expires_at > current,
            ))
            if row is None:
                return None
            row.last_seen_at = current
            identity = DashboardSessionIdentity(
                user_id=str(row.discord_user_id), username=row.username, expires_at=row.expires_at,
            )
            await session.commit()
            return identity

    async def update_tokens(
        self,
        session_id: str,
        *,
        access_token: str,
        refresh_token: str,
        expires_in: int,
        now: datetime | None = None,
    ) -> bool:
        if (
            not isinstance(access_token, str) or not access_token
            or not isinstance(refresh_token, str) or not refresh_token
            or isinstance(expires_in, bool) or not isinstance(expires_in, int)
            or not 1 <= expires_in <= 31_536_000
        ):
            raise DashboardSessionError("Refreshed Discord credentials are invalid.")
        current = self._current_time(now)
        async with self.sessions() as session:
            row = await session.scalar(select(DashboardSession).where(
                DashboardSession.session_id_hash == self._session_hash(session_id),
                DashboardSession.revoked_at.is_(None),
                DashboardSession.expires_at > current,
            ).with_for_update())
            if row is None:
                return False
            row.access_token_ciphertext = self._encrypt(access_token)
            row.refresh_token_ciphertext = self._encrypt(refresh_token)
            row.access_token_expires_at = current + timedelta(seconds=expires_in)
            row.last_seen_at = current
            await session.commit()
            return True

    async def refresh_tokens(
        self,
        session_id: str,
        *,
        expected_refresh_token: str,
        refresh: Callable[[], Awaitable[tuple[str, str, int]]],
        now: datetime | None = None,
    ) -> DashboardSessionData | None:
        """Refresh OAuth credentials once while holding a database row lock.

        The callback runs inside the transaction after SELECT FOR UPDATE. On
        PostgreSQL, concurrent workers serialize on the session row; a waiter
        observes the first worker's rotated refresh token and reuses its
        credentials instead of submitting the single-use token again.
        """
        if not isinstance(expected_refresh_token, str) or not expected_refresh_token:
            raise DashboardSessionError("Expected Discord refresh token is missing.")
        current = self._current_time(now)
        async with self.sessions() as session:
            row = await session.scalar(select(DashboardSession).where(
                DashboardSession.session_id_hash == self._session_hash(session_id),
                DashboardSession.revoked_at.is_(None),
                DashboardSession.expires_at > current,
            ).with_for_update())
            if row is None:
                return None

            # A SELECT FOR UPDATE may wait behind another worker. Re-check the
            # absolute session deadline after acquiring the row lock instead of
            # relying on the timestamp captured before that wait.
            current = self._current_time(now)
            if self._session_is_expired(row.expires_at, current):
                return None

            if self._decrypt(row.refresh_token_ciphertext) == expected_refresh_token:
                access_token, refresh_token, expires_in = await refresh()
                if (
                    not isinstance(access_token, str) or not access_token
                    or not isinstance(refresh_token, str) or not refresh_token
                    or isinstance(expires_in, bool) or not isinstance(expires_in, int)
                    or not 1 <= expires_in <= 31_536_000
                ):
                    raise DashboardSessionError("Refreshed Discord credentials are invalid.")
                # The provider call can itself take several seconds. Never let
                # a refresh that finishes after absolute expiry revive the row.
                current = self._current_time(now)
                if self._session_is_expired(row.expires_at, current):
                    return None
                row.access_token_ciphertext = self._encrypt(access_token)
                row.refresh_token_ciphertext = self._encrypt(refresh_token)
                row.access_token_expires_at = current + timedelta(seconds=expires_in)
            row.last_seen_at = current
            result = DashboardSessionData(
                user_id=str(row.discord_user_id),
                username=row.username,
                access_token=self._decrypt(row.access_token_ciphertext),
                refresh_token=self._decrypt(row.refresh_token_ciphertext),
                access_token_expires_at=row.access_token_expires_at,
                expires_at=row.expires_at,
            )
            await session.commit()
            return result

    async def revoke(self, session_id: str, *, now: datetime | None = None) -> bool:
        current = self._current_time(now)
        async with self.sessions() as session:
            row = await session.scalar(select(DashboardSession).where(
                DashboardSession.session_id_hash == self._session_hash(session_id),
                DashboardSession.revoked_at.is_(None),
            ).with_for_update())
            if row is None:
                return False
            row.revoked_at = current
            # Remove usable OAuth credentials immediately; retention cleanup can
            # later delete the revoked metadata row in a bounded batch.
            row.access_token_ciphertext = self._encrypt("")
            row.refresh_token_ciphertext = self._encrypt("")
            row.access_token_expires_at = current
            await session.commit()
            return True

    async def prune(
        self, *, now: datetime | None = None, retention_days: int = 30,
        batch_size: int = 500,
    ) -> int:
        if (
            isinstance(retention_days, bool)
            or not isinstance(retention_days, int)
            or not 1 <= retention_days <= 365
        ):
            raise ValueError("Dashboard session retention must be an integer between 1 and 365 days.")
        if (
            isinstance(batch_size, bool)
            or not isinstance(batch_size, int)
            or not 1 <= batch_size <= 5000
        ):
            raise ValueError("Dashboard session prune batch must be an integer between 1 and 5000.")
        cutoff = self._current_time(now) - timedelta(days=retention_days)
        async with self.sessions() as session:
            result = await session.scalars(
                select(DashboardSession.session_id_hash).where(
                    or_(
                        DashboardSession.expires_at <= cutoff,
                        DashboardSession.revoked_at <= cutoff,
                    )
                ).order_by(
                    DashboardSession.expires_at.asc(), DashboardSession.session_id_hash.asc(),
                ).limit(batch_size)
            )
            expired_ids = list(result.all())
            if not expired_ids:
                return 0
            await session.execute(
                delete(DashboardSession).where(
                    DashboardSession.session_id_hash.in_(expired_ids),
                ).execution_options(synchronize_session=False)
            )
            await session.commit()
            return len(expired_ids)
