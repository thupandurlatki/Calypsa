from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.models import AuditLogEntry, Base, MassbanApprovalRequest
from calypsa.massban_approvals import (
    MAX_EXPIRED_MASSBAN_REQUESTS_PER_PASS,
    MassbanApprovalError,
    MassbanApprovalService,
    execute_approved_massban,
    execute_massban_without_approval,
)


@pytest_asyncio.fixture
async def sessions():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest.mark.asyncio
async def test_massban_request_is_durable_guild_scoped_and_audited(sessions):
    async with sessions() as session:
        service = MassbanApprovalService(session)
        request = await service._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11, 12],
            reason="Repeated raids",
        )
        await session.commit()
        assert request.status == "pending_approval"
        assert request.expires_at > datetime.now(UTC)
        pending = await service._list_pending_unchecked(guild_id=100)
        assert [item.id for item in pending] == [request.id]
        assert await service._list_pending_unchecked(guild_id=200) == []
        assert (await service._get_request_unchecked(guild_id=100, request_id=request.id)).id == request.id
        assert await service._get_request_unchecked(guild_id=200, request_id=request.id) is None
        event = await session.scalar(select(AuditLogEntry).where(
            AuditLogEntry.guild_id == 100,
            AuditLogEntry.event_type == "massban_approval_requested",
        ))
        assert event is not None
        assert event.actor_id == 42
        assert event.details == {"request_id": request.id, "target_count": 2}


@pytest.mark.asyncio
async def test_massban_approval_requires_different_staff_and_is_single_use(sessions):
    async with sessions() as session:
        service = MassbanApprovalService(session)
        request = await service._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11, 12],
            reason="Abuse",
        )
        await session.commit()
        async with session.begin():
            assert not await service._review_request_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=42, approve=True,
            )
            assert not await service._review_request_unchecked(
                guild_id=200, request_id=request.id, reviewer_id=99, approve=True,
            )
            assert await service._review_request_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99, approve=True,
                note="Reviewed",
            )
            assert not await service._review_request_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99, approve=True,
            )
            assert not await service._review_request_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=100, approve=False,
            )
        async with session.begin():
            assert await service._claim_execution_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=42,
            ) is None
            assert await service._claim_execution_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99,
            ) is not None
            assert await service._claim_execution_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99,
            ) is None
        stored = await session.get(MassbanApprovalRequest, request.id)
        assert stored.status == "executing"
        assert stored.reviewer_id == 99
        assert stored.review_note == "Reviewed"


@pytest.mark.asyncio
async def test_massban_rejection_and_expiry_are_terminal(sessions):
    now = datetime(2026, 12, 22, 12, tzinfo=UTC)
    async with sessions() as session:
        service = MassbanApprovalService(session)
        rejected = await service._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11],
            reason="Spam", now=now,
        )
        expired = await service._create_request_unchecked(
            guild_id=100, requester_id=43, target_user_ids=[12],
            reason="Spam", now=now - timedelta(days=2),
        )
        await session.commit()
        async with session.begin():
            assert await service._review_request_unchecked(
                guild_id=100, request_id=rejected.id, reviewer_id=99,
                approve=False, now=now,
            )
            assert not await service._review_request_unchecked(
                guild_id=100, request_id=expired.id, reviewer_id=99,
                approve=True, now=now,
            )
        assert (await session.get(MassbanApprovalRequest, rejected.id)).status == "rejected"
        assert (await session.get(MassbanApprovalRequest, expired.id)).status == "expired"


@pytest.mark.asyncio
async def test_massban_claim_keeps_approved_request_unclaimed_without_rbac_permission(sessions):
    async with sessions() as session:
        service = MassbanApprovalService(session)
        request = await service._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11],
            reason="RBAC revalidation",
        )
        await session.commit()
        async with session.begin():
            assert await service._review_request_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99, approve=True,
            )
        async with session.begin():
            claimed = await service._claim_execution_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99,
                rbac_permission_available=False,
            )
            assert claimed is None
        stored = await session.get(MassbanApprovalRequest, request.id)
        assert stored.status == "approved"
        assert stored.reviewer_id == 99


@pytest.mark.asyncio
async def test_massban_request_service_requires_rbac_before_persisting(sessions):
    from types import SimpleNamespace

    class Database:
        def session(self):
            return sessions()

    async with sessions() as session:
        guild = SimpleNamespace(id=100, owner_id=999)
        actor = SimpleNamespace(id=42, guild=SimpleNamespace(id=100))
        with pytest.raises(MassbanApprovalError, match="moderation.massban"):
            await MassbanApprovalService(session).create_request(
                guild=guild, actor=actor, guild_id=100, requester_id=42,
                target_user_ids=[11], reason="Unauthorized request",
            )
        assert await session.scalar(select(MassbanApprovalRequest)) is None


@pytest.mark.asyncio
async def test_massban_review_service_requires_rbac_before_decision(sessions):
    from types import SimpleNamespace

    async with sessions() as session:
        service = MassbanApprovalService(session)
        request = await service._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11],
            reason="Review authorization",
        )
        await session.commit()
        guild = SimpleNamespace(id=100, owner_id=999)
        actor = SimpleNamespace(id=99, guild=SimpleNamespace(id=100))
        async with session.begin():
            with pytest.raises(MassbanApprovalError, match="moderation.massban.approve"):
                await MassbanApprovalService(session).review_request(
                    guild=guild, actor=actor, guild_id=100, request_id=request.id,
                    reviewer_id=99, approve=False,
                )
        stored = await session.get(MassbanApprovalRequest, request.id)
        assert stored.status == "pending_approval"


@pytest.mark.asyncio
async def test_massban_owner_can_create_and_reject_request_through_service(sessions):
    from types import SimpleNamespace

    async with sessions() as session:
        guild = SimpleNamespace(id=100, owner_id=42)
        actor = SimpleNamespace(id=42, guild=SimpleNamespace(id=100))
        request = await MassbanApprovalService(session).create_request(
            guild=guild, actor=actor, guild_id=100, requester_id=42,
            target_user_ids=[11], reason="Owner RBAC bypass",
        )
        await session.commit()
        reviewer_guild = SimpleNamespace(id=100, owner_id=99)
        reviewer = SimpleNamespace(id=99, guild=SimpleNamespace(id=100))
        async with session.begin():
            reviewed = await MassbanApprovalService(session).review_request(
                guild=reviewer_guild, actor=reviewer, guild_id=100,
                request_id=request.id, reviewer_id=99, approve=False,
            )
            assert reviewed is True


@pytest.mark.asyncio
async def test_massban_execution_completion_records_per_target_results(sessions):
    async with sessions() as session:
        service = MassbanApprovalService(session)
        request = await service._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11, 12],
            reason="Spam",
        )
        await session.commit()
        async with session.begin():
            assert await service._review_request_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99, approve=True,
            )
            assert await service._claim_execution_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99,
            )
        async with session.begin():
            assert await service._record_target_result_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99,
                target_id=11, status="started",
            )
            assert await service._record_target_result_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99,
                target_id=11, status="completed", case_number=1,
            )
            assert await service._record_target_result_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99,
                target_id=12, status="started",
            )
            assert await service._record_target_result_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99,
                target_id=12, status="failed", message="Discord rejected action",
            )
            assert await service._finish_execution_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99,
            )
        stored = await session.get(MassbanApprovalRequest, request.id)
        assert stored.status == "partial"
        assert len(stored.results) == 2
        event = await session.scalar(select(AuditLogEntry).where(
            AuditLogEntry.event_type == "massban_execution_partial",
        ))
        assert event is not None


@pytest.mark.asyncio
async def test_massban_requester_can_cancel_only_own_pending_request(sessions):
    async with sessions() as session:
        service = MassbanApprovalService(session)
        own = await service._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11], reason="Spam",
        )
        other = await service._create_request_unchecked(
            guild_id=100, requester_id=43, target_user_ids=[12], reason="Spam",
        )
        await session.commit()
        async with session.begin():
            assert not await service._cancel_request_unchecked(
                guild_id=100, request_id=other.id, requester_id=42,
            )
            assert await service._cancel_request_unchecked(
                guild_id=100, request_id=own.id, requester_id=42,
            )
        assert (await session.get(MassbanApprovalRequest, own.id)).status == "cancelled"
        assert (await session.get(MassbanApprovalRequest, other.id)).status == "pending_approval"


@pytest.mark.asyncio
async def test_massban_cancel_service_rejects_spoofed_or_cross_guild_actor(sessions):
    from types import SimpleNamespace

    async with sessions() as session:
        service = MassbanApprovalService(session)
        request = await service._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11], reason="Spam",
        )
        await session.commit()
        guild = SimpleNamespace(id=100, owner_id=1)
        actor = SimpleNamespace(id=42, guild=SimpleNamespace(id=101))
        with pytest.raises(MassbanApprovalError, match="belong to the target server"):
            await service.cancel_request(
                guild=guild, actor=actor, guild_id=100,
                request_id=request.id, requester_id=42,
            )
        actor.guild.id = 100
        with pytest.raises(MassbanApprovalError, match="identity does not match"):
            await service.cancel_request(
                guild=guild, actor=actor, guild_id=100,
                request_id=request.id, requester_id=43,
            )
        stored = await session.get(MassbanApprovalRequest, request.id)
        assert stored.status == "pending_approval"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("actor_id", "actor_guild_id", "targets", "reason", "message"),
    [
        (99, 100, [], "Raid", "1–5 target members"),
        (99, 100, [{"id": 11, "guild_id": 101}], "Raid", "valid member"),
        (True, 100, [{"id": 11, "guild_id": 100}], "Raid", "Actor ID"),
        (99, 101, [{"id": 11, "guild_id": 100}], "Raid", "belong to the target server"),
        (99, 100, [{"id": 11, "guild_id": 100}], "   ", "reason"),
    ],
)
async def test_direct_massban_rejects_invalid_context_before_permission_or_database_lookup(
    actor_id, actor_guild_id, targets, reason, message, monkeypatch,
):
    import calypsa.massban_approvals as approvals_module

    def unexpected_permission_check(*args, **kwargs):
        raise AssertionError("Discord permission check must not run for invalid input")

    async def unexpected_rbac_check(*args, **kwargs):
        raise AssertionError("RBAC lookup must not run for invalid input")

    class Database:
        def session(self):
            raise AssertionError("Database must not be accessed for invalid input")

    monkeypatch.setattr(
        approvals_module, "_discord_ban_permissions_available", unexpected_permission_check,
    )
    monkeypatch.setattr(
        approvals_module, "_massban_rbac_permissions_available", unexpected_rbac_check,
    )
    guild = SimpleNamespace(id=100)
    actor = SimpleNamespace(id=actor_id, guild=SimpleNamespace(id=actor_guild_id))
    member_targets = [
        SimpleNamespace(id=item["id"], guild=SimpleNamespace(id=item["guild_id"]))
        for item in targets
    ]
    with pytest.raises(MassbanApprovalError, match=message):
        await approvals_module.execute_massban_without_approval(
            Database(), guild=guild, actor=actor, targets=member_targets, reason=reason,
        )


@pytest.mark.asyncio
async def test_massban_execution_result_writes_reject_spoofed_or_cross_guild_actor(sessions):
    from types import SimpleNamespace

    async with sessions() as session:
        service = MassbanApprovalService(session)
        guild = SimpleNamespace(id=100, owner_id=1)
        actor = SimpleNamespace(id=99, guild=SimpleNamespace(id=100))
        with pytest.raises(MassbanApprovalError, match="belong to the target server"):
            await service.record_target_result(
                guild=guild, actor=SimpleNamespace(id=99, guild=SimpleNamespace(id=101)),
                guild_id=100, request_id=1, reviewer_id=99,
                target_id=11, status="started",
            )
        with pytest.raises(MassbanApprovalError, match="identity does not match"):
            await service.finish_execution(
                guild=guild, actor=actor, guild_id=100,
                request_id=1, reviewer_id=98,
            )


@pytest.mark.asyncio
async def test_massban_execution_claim_revalidates_actor_and_permissions_at_service_boundary(
    sessions, monkeypatch,
):
    from types import SimpleNamespace
    import calypsa.massban_approvals as approvals_module

    async def deny(*args, **kwargs):
        return False

    async with sessions() as session:
        service = MassbanApprovalService(session)
        request = await service._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11], reason="Approved batch",
        )
        await session.commit()
        assert await service._review_request_unchecked(
            guild_id=100, request_id=request.id, reviewer_id=99, approve=True,
        )
        await session.commit()
        guild = SimpleNamespace(
            id=100, owner_id=1,
            me=SimpleNamespace(guild_permissions=SimpleNamespace(ban_members=True)),
        )
        actor = SimpleNamespace(
            id=99, guild=SimpleNamespace(id=100),
            guild_permissions=SimpleNamespace(ban_members=True),
        )
        monkeypatch.setattr(
            approvals_module, "_massban_rbac_permissions_available", deny,
        )
        assert await service.claim_execution(
            guild=guild, actor=actor, guild_id=100, request_id=request.id,
        ) is None
        await session.commit()
        stored = await session.get(MassbanApprovalRequest, request.id)
        assert stored is not None and stored.status == "approved"

        foreign_actor = SimpleNamespace(
            id=99, guild=SimpleNamespace(id=101),
            guild_permissions=SimpleNamespace(ban_members=True),
        )
        with pytest.raises(MassbanApprovalError, match="belong to the target server"):
            await service.claim_execution(
                guild=guild, actor=foreign_actor, guild_id=100, request_id=request.id,
            )


@pytest.mark.asyncio
async def test_massban_execution_claim_validates_request_id_before_rbac(sessions, monkeypatch):
    from types import SimpleNamespace
    import calypsa.massban_approvals as approvals_module

    async def unexpected_lookup(*args, **kwargs):
        raise AssertionError("RBAC must not run for invalid request IDs")

    async with sessions() as session:
        service = MassbanApprovalService(session)
        guild = SimpleNamespace(
            id=100, owner_id=1,
            me=SimpleNamespace(guild_permissions=SimpleNamespace(ban_members=True)),
        )
        actor = SimpleNamespace(
            id=99, guild=SimpleNamespace(id=100),
            guild_permissions=SimpleNamespace(ban_members=True),
        )
        monkeypatch.setattr(
            approvals_module, "_massban_rbac_permissions_available", unexpected_lookup,
        )
        with pytest.raises(MassbanApprovalError, match="Request ID"):
            await service.claim_execution(
                guild=guild, actor=actor, guild_id=100, request_id=True,
            )


@pytest.mark.asyncio
async def test_massban_read_service_authorizes_staff_and_allows_requester_inspection(sessions, monkeypatch):
    from types import SimpleNamespace
    import calypsa.massban_approvals as approvals_module

    async def deny(*args, **kwargs):
        return False

    async with sessions() as session:
        service = MassbanApprovalService(session)
        request = await service._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11], reason="Spam",
        )
        await session.commit()
        guild = SimpleNamespace(id=100, owner_id=1)
        requester = SimpleNamespace(id=42, guild=SimpleNamespace(id=100))
        reviewer = SimpleNamespace(id=99, guild=SimpleNamespace(id=100))
        monkeypatch.setattr(approvals_module, "_massban_rbac_permissions_available", deny)

        own = await service.get_request(
            guild=guild, actor=requester, guild_id=100, request_id=request.id,
        )
        assert own is not None and own.id == request.id
        with pytest.raises(MassbanApprovalError, match="moderation.massban.approve"):
            await service.get_request(
                guild=guild, actor=reviewer, guild_id=100, request_id=request.id,
            )
        with pytest.raises(MassbanApprovalError, match="moderation.massban.approve"):
            await service.list_pending(guild=guild, actor=reviewer, guild_id=100)
        assert await service._get_request_unchecked(guild_id=100, request_id=request.id) is not None


@pytest.mark.asyncio
async def test_massban_pending_list_validates_inputs_before_rbac_lookup(sessions, monkeypatch):
    from types import SimpleNamespace
    import calypsa.massban_approvals as approvals_module

    async def unexpected_lookup(*args, **kwargs):
        raise AssertionError("RBAC lookup must not run for invalid list input")

    async with sessions() as session:
        service = MassbanApprovalService(session)
        guild = SimpleNamespace(id=100, owner_id=1)
        actor = SimpleNamespace(id=99, guild=SimpleNamespace(id=100))
        monkeypatch.setattr(
            approvals_module, "_massban_rbac_permissions_available", unexpected_lookup,
        )
        with pytest.raises(MassbanApprovalError, match="List limit"):
            await service.list_pending(
                guild=guild, actor=actor, guild_id=100, limit=True,
            )


@pytest.mark.asyncio
@pytest.mark.parametrize("ids", [[0], [-1], [True], [1, 1], [], [1, 2, 3, 4, 5, 6], [2**63]])
async def test_massban_request_rejects_invalid_target_sets(ids, sessions):
    async with sessions() as session:
        with pytest.raises(MassbanApprovalError):
            await MassbanApprovalService(session)._create_request_unchecked(
                guild_id=100, requester_id=42, target_user_ids=ids,
                reason="Invalid",
            )


@pytest.mark.asyncio
async def test_interrupted_massban_keeps_completed_and_started_target_state_for_manual_recovery(sessions):
    async with sessions() as session:
        service = MassbanApprovalService(session)
        request = await service._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11, 12], reason="Raid",
        )
        await session.commit()
        async with session.begin():
            assert await service._review_request_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99, approve=True,
            )
            assert await service._claim_execution_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99,
            )
        async with session.begin():
            assert await service._record_target_result_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99,
                target_id=11, status="started",
            )
            assert await service._record_target_result_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99,
                target_id=11, status="completed", case_number=8,
            )
            assert await service._record_target_result_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99,
                target_id=12, status="started",
            )
        stored = await session.get(MassbanApprovalRequest, request.id)
        assert stored.status == "executing"
        assert stored.results == [
            {"target_id": 11, "status": "completed", "case_number": 8},
            {"target_id": 12, "status": "started"},
        ]
        await session.commit()
        async with session.begin():
            assert not await service._claim_execution_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99,
            )
            assert not await service._finish_execution_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99,
            )


@pytest.mark.asyncio
async def test_listing_expires_stale_requests_and_enforces_pending_limits(sessions):
    now = datetime(2026, 12, 22, 12, tzinfo=UTC)
    async with sessions() as session:
        service = MassbanApprovalService(session)
        stale = await service._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11], reason="Expired",
            now=now - timedelta(days=2),
        )
        active = await service._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[12], reason="Active",
            now=now,
        )
        await session.commit()
        async with session.begin():
            pending = await service._list_pending_unchecked(guild_id=100, now=now)
            assert [item.id for item in pending] == [active.id]
        assert (await session.get(MassbanApprovalRequest, stale.id)).status == "expired"
        for target_id in (13, 14, 15, 16):
            await service._create_request_unchecked(
                guild_id=100, requester_id=42, target_user_ids=[target_id],
                reason="Additional pending request", now=now,
            )
        with pytest.raises(MassbanApprovalError, match="maximum number"):
            await service._create_request_unchecked(
                guild_id=100, requester_id=42, target_user_ids=[17], reason="Too many",
                now=now,
            )


def test_discord_ban_permission_respects_owner_implicit_authority_and_bot_boundary():
    from types import SimpleNamespace
    from calypsa.massban_approvals import _discord_ban_permissions_available

    guild = SimpleNamespace(
        id=100, owner_id=42,
        me=SimpleNamespace(guild_permissions=SimpleNamespace(ban_members=True)),
    )
    owner = SimpleNamespace(
        id=42, guild=SimpleNamespace(id=100),
        guild_permissions=SimpleNamespace(ban_members=False),
    )
    ordinary_member = SimpleNamespace(
        id=43, guild=SimpleNamespace(id=100),
        guild_permissions=SimpleNamespace(ban_members=False),
    )
    wrong_guild_owner = SimpleNamespace(
        id=42, guild=SimpleNamespace(id=200),
        guild_permissions=SimpleNamespace(ban_members=False),
    )
    assert _discord_ban_permissions_available(guild, owner)
    assert not _discord_ban_permissions_available(guild, ordinary_member)
    assert not _discord_ban_permissions_available(guild, wrong_guild_owner)

    guild.me.guild_permissions.ban_members = False
    assert not _discord_ban_permissions_available(guild, owner)


@pytest.mark.asyncio
async def test_direct_massban_bypass_is_audited_and_uses_moderation_service(monkeypatch, sessions):
    from types import SimpleNamespace

    calls = []

    class FakeModerationService:
        def __init__(self, session):
            self.session = session

        async def execute(self, guild, actor, target, action, reason):
            calls.append((guild.id, actor.id, target.id, action, reason))
            return SimpleNamespace(case_number=900 + target.id)

    monkeypatch.setattr("calypsa.moderation.ModerationService", FakeModerationService)

    class Database:
        def session(self):
            return sessions()

    guild = SimpleNamespace(
        id=100, owner_id=42, me=SimpleNamespace(guild_permissions=SimpleNamespace(ban_members=True)),
    )
    actor = SimpleNamespace(
        id=42, guild=SimpleNamespace(id=100),
        # The guild owner can ban even without an explicit Discord Ban Members flag.
        guild_permissions=SimpleNamespace(ban_members=False),
    )
    targets = [
        SimpleNamespace(id=11, guild=SimpleNamespace(id=100)),
        SimpleNamespace(id=12, guild=SimpleNamespace(id=100)),
    ]
    from calypsa.massban_approvals import execute_massban_without_approval

    results = await execute_massban_without_approval(
        Database(), guild=guild, actor=actor, targets=targets, reason="Emergency cleanup",
    )
    assert [item["status"] for item in results] == ["completed", "completed"]
    assert calls == [
        (100, 42, 11, "ban", "Emergency cleanup"),
        (100, 42, 12, "ban", "Emergency cleanup"),
    ]
    async with sessions() as session:
        event = await session.scalar(select(AuditLogEntry).where(
            AuditLogEntry.guild_id == 100,
            AuditLogEntry.event_type == "massban_approval_bypassed",
        ))
        assert event is not None
        assert event.actor_id == 42
        assert event.details["target_ids"] == [11, 12]


@pytest.mark.asyncio
async def test_direct_massban_requires_moderation_ban_before_bypass_audit(sessions):
    from types import SimpleNamespace

    class Database:
        def session(self):
            return sessions()

    guild = SimpleNamespace(
        id=100, owner_id=500,
        me=SimpleNamespace(guild_permissions=SimpleNamespace(ban_members=True)),
    )
    actor = SimpleNamespace(
        id=42, guild=SimpleNamespace(id=100),
        guild_permissions=SimpleNamespace(ban_members=True),
    )
    with pytest.raises(MassbanApprovalError, match="moderation.ban"):
        await execute_massban_without_approval(
            Database(), guild=guild, actor=actor,
            targets=[SimpleNamespace(id=11, guild=SimpleNamespace(id=100))],
            reason="RBAC boundary test",
        )
    async with sessions() as session:
        assert await session.scalar(select(AuditLogEntry)) is None


@pytest.mark.asyncio
async def test_approved_massban_executor_uses_reviewer_and_persists_cases(monkeypatch, sessions):
    from types import SimpleNamespace

    calls = []

    class FakeModerationService:
        def __init__(self, session):
            self.session = session

        async def execute(self, guild, actor, target, action, reason):
            calls.append((guild.id, actor.id, target.id, action, reason))
            return SimpleNamespace(case_number=700 + target.id)

    monkeypatch.setattr("calypsa.moderation.ModerationService", FakeModerationService)

    class Database:
        def session(self):
            return sessions()

    guild = SimpleNamespace(
        id=100, owner_id=99,
        me=SimpleNamespace(guild_permissions=SimpleNamespace(ban_members=True)),
        get_member=lambda target_id: SimpleNamespace(id=target_id),
        fetch_member=None,
    )
    reviewer = SimpleNamespace(
        id=99, guild=SimpleNamespace(id=100),
        guild_permissions=SimpleNamespace(ban_members=True),
    )
    async with sessions() as session:
        request = await MassbanApprovalService(session)._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11, 12],
            reason="Confirmed raid",
        )
        await session.commit()
        async with session.begin():
            assert await MassbanApprovalService(session)._review_request_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=reviewer.id,
                approve=True,
            )
    outcome = await execute_approved_massban(
        Database(), guild=guild, reviewer=reviewer, request_id=request.id,
    )
    assert outcome is not None
    status, results = outcome
    assert status == "completed"
    assert [item["status"] for item in results] == ["completed", "completed"]
    assert calls == [
        (100, 99, 11, "ban", "Confirmed raid"),
        (100, 99, 12, "ban", "Confirmed raid"),
    ]
    async with sessions() as session:
        stored = await session.get(MassbanApprovalRequest, request.id)
        assert stored.status == "completed"
        assert stored.results == [
            {"target_id": 11, "status": "completed", "case_number": 711},
            {"target_id": 12, "status": "completed", "case_number": 712},
        ]


@pytest.mark.asyncio
async def test_direct_massban_marks_unexpected_outcome_unknown(monkeypatch, sessions):
    from types import SimpleNamespace

    calls = []

    class FakeModerationService:
        def __init__(self, session):
            self.session = session

        async def execute(self, guild, actor, target, action, reason):
            calls.append(target.id)
            if target.id == 11:
                raise RuntimeError("simulated failure after external API call")
            return SimpleNamespace(case_number=912)

    monkeypatch.setattr("calypsa.moderation.ModerationService", FakeModerationService)

    class Database:
        def session(self):
            return sessions()

    from calypsa.massban_approvals import execute_massban_without_approval

    results = await execute_massban_without_approval(
        Database(),
        guild=SimpleNamespace(
            id=100, owner_id=42, me=SimpleNamespace(guild_permissions=SimpleNamespace(ban_members=True)),
        ),
        actor=SimpleNamespace(
            id=42, guild=SimpleNamespace(id=100),
            guild_permissions=SimpleNamespace(ban_members=True),
        ),
        targets=[
            SimpleNamespace(id=11, guild=SimpleNamespace(id=100)),
            SimpleNamespace(id=12, guild=SimpleNamespace(id=100)),
        ],
        reason="Ambiguous outcome test",
    )

    assert [item["status"] for item in results] == ["unknown", "completed"]
    assert results[0]["target_id"] == 11
    assert "ambiguous" in results[0]["message"].lower()
    assert results[1]["case_number"] == 912
    assert calls == [11, 12]


@pytest.mark.asyncio
async def test_approved_unclaimed_massban_expires_before_execution(sessions):
    now = datetime(2026, 12, 22, 12, tzinfo=UTC)
    async with sessions() as session:
        service = MassbanApprovalService(session)
        request = await service._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11],
            reason="Approved but not claimed", now=now,
        )
        await session.commit()
        async with session.begin():
            assert await service._review_request_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99,
                approve=True, now=now + timedelta(hours=1),
            )
        async with session.begin():
            claimed = await service._claim_execution_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99,
                now=now + timedelta(hours=25),
            )
            assert claimed is None
        stored = await session.get(MassbanApprovalRequest, request.id)
        assert stored.status == "expired"
        event = await session.scalar(select(AuditLogEntry).where(
            AuditLogEntry.guild_id == 100,
            AuditLogEntry.event_type == "massban_approval_expired",
        ))
        assert event is not None
        assert event.details == {"request_id": request.id, "stage": "approved_unclaimed"}


@pytest.mark.asyncio
async def test_executor_commits_expiry_when_approved_request_is_past_deadline(sessions):
    from types import SimpleNamespace

    from calypsa.massban_approvals import execute_approved_massban

    created = datetime.now(UTC) - timedelta(hours=26)

    class Database:
        def session(self):
            return sessions()

    async with sessions() as session:
        service = MassbanApprovalService(session)
        request = await service._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11],
            reason="Stale approved request", now=created,
        )
        await session.commit()
        async with session.begin():
            assert await service._review_request_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99,
                approve=True, now=created + timedelta(hours=1),
            )

    guild = SimpleNamespace(
        id=100, owner_id=99,
        me=SimpleNamespace(guild_permissions=SimpleNamespace(ban_members=True)),
    )
    reviewer = SimpleNamespace(
        id=99, guild=SimpleNamespace(id=100),
        guild_permissions=SimpleNamespace(ban_members=True),
    )
    outcome = await execute_approved_massban(
        Database(), guild=guild, reviewer=reviewer, request_id=request.id,
    )
    assert outcome is None
    async with sessions() as session:
        stored = await session.get(MassbanApprovalRequest, request.id)
        assert stored.status == "expired"
        event = await session.scalar(select(AuditLogEntry).where(
            AuditLogEntry.guild_id == 100,
            AuditLogEntry.event_type == "massban_approval_expired",
        ))
        assert event is not None



@pytest.mark.asyncio
async def test_direct_massban_preserves_moderation_outcome_unknown(monkeypatch, sessions):
    from types import SimpleNamespace

    from calypsa.moderation import ModerationOutcomeUnknown
    from calypsa.massban_approvals import execute_massban_without_approval

    class FakeModerationService:
        def __init__(self, session):
            self.session = session

        async def execute(self, guild, actor, target, action, reason):
            if target.id == 11:
                raise ModerationOutcomeUnknown("Discord HTTP 503; outcome unknown.")
            return SimpleNamespace(case_number=913)

    monkeypatch.setattr("calypsa.moderation.ModerationService", FakeModerationService)

    class Database:
        def session(self):
            return sessions()

    results = await execute_massban_without_approval(
        Database(),
        guild=SimpleNamespace(
            id=100, owner_id=42, me=SimpleNamespace(guild_permissions=SimpleNamespace(ban_members=True)),
        ),
        actor=SimpleNamespace(
            id=42, guild=SimpleNamespace(id=100),
            guild_permissions=SimpleNamespace(ban_members=True),
        ),
        targets=[
            SimpleNamespace(id=11, guild=SimpleNamespace(id=100)),
            SimpleNamespace(id=12, guild=SimpleNamespace(id=100)),
        ], reason="Unknown status",
    )
    assert [item["status"] for item in results] == ["unknown", "completed"]
    assert "503" in results[0]["message"]
    assert results[1]["case_number"] == 913


@pytest.mark.asyncio
async def test_approved_massban_preserves_moderation_outcome_unknown(monkeypatch, sessions):
    from types import SimpleNamespace

    from calypsa.moderation import ModerationOutcomeUnknown
    from calypsa.massban_approvals import execute_approved_massban

    class FakeModerationService:
        def __init__(self, session):
            self.session = session

        async def execute(self, guild, actor, target, action, reason):
            if target.id == 11:
                raise ModerationOutcomeUnknown("Discord transport timeout; outcome unknown.")
            return SimpleNamespace(case_number=914)

    monkeypatch.setattr("calypsa.moderation.ModerationService", FakeModerationService)

    class Database:
        def session(self):
            return sessions()

    guild = SimpleNamespace(
        id=100, owner_id=99,
        me=SimpleNamespace(guild_permissions=SimpleNamespace(ban_members=True)),
        get_member=lambda target_id: SimpleNamespace(id=target_id),
        fetch_member=None,
    )
    reviewer = SimpleNamespace(
        id=99, guild=SimpleNamespace(id=100),
        guild_permissions=SimpleNamespace(ban_members=True),
    )
    async with sessions() as session:
        request = await MassbanApprovalService(session)._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11, 12],
            reason="Unknown outcome handling",
        )
        await session.commit()
        async with session.begin():
            assert await MassbanApprovalService(session)._review_request_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99, approve=True,
            )

    outcome = await execute_approved_massban(
        Database(), guild=guild, reviewer=reviewer, request_id=request.id,
    )
    assert outcome is not None
    status, results = outcome
    assert status == "partial"
    assert [item["status"] for item in results] == ["unknown", "completed"]
    async with sessions() as session:
        stored = await session.get(MassbanApprovalRequest, request.id)
        assert stored.status == "partial"
        assert stored.results[0]["status"] == "unknown"



@pytest.mark.asyncio
async def test_massban_service_rejects_invalid_inputs_before_database_access():
    service = MassbanApprovalService(object())

    async def assert_rejected(call):
        with pytest.raises(MassbanApprovalError):
            await call()

    valid_request = {
        "guild_id": 100,
        "requester_id": 42,
        "target_user_ids": [11],
        "reason": "Validation test",
    }
    await assert_rejected(
        lambda: service._create_request_unchecked(**{**valid_request, "guild_id": True})
    )
    await assert_rejected(
        lambda: service._create_request_unchecked(
            **{**valid_request, "requester_id": 9_223_372_036_854_775_808}
        )
    )
    await assert_rejected(
        lambda: service._create_request_unchecked(
            **valid_request, now=datetime(2026, 12, 22, 12)
        )
    )
    await assert_rejected(lambda: service._list_pending_unchecked(guild_id=True))
    await assert_rejected(lambda: service._list_pending_unchecked(guild_id=100, limit=True))
    await assert_rejected(
        lambda: service._get_request_unchecked(guild_id=100, request_id=True)
    )
    await assert_rejected(
        lambda: service._review_request_unchecked(
            guild_id=100, request_id=1, reviewer_id=99, approve=1
        )
    )
    await assert_rejected(
        lambda: service._review_request_unchecked(
            guild_id=100, request_id=1, reviewer_id=99,
            approve=True, note=123,
        )
    )
    await assert_rejected(
        lambda: service._review_request_unchecked(
            guild_id=100, request_id=1, reviewer_id=True, approve=True,
        )
    )
    await assert_rejected(
        lambda: service._claim_execution_unchecked(
            guild_id=100, request_id=1, reviewer_id=True,
        )
    )
    await assert_rejected(
        lambda: service._record_target_result_unchecked(
            guild_id=100, request_id=1, reviewer_id=99,
            target_id=11, status=[],
        )
    )
    await assert_rejected(
        lambda: service._record_target_result_unchecked(
            guild_id=100, request_id=1, reviewer_id=99,
            target_id=11, status="completed", case_number=True,
        )
    )
    await assert_rejected(
        lambda: service._record_target_result_unchecked(
            guild_id=100, request_id=1, reviewer_id=99,
            target_id=11, status="completed", message=123,
        )
    )
    await assert_rejected(
        lambda: service._finish_execution_unchecked(
            guild_id=100, request_id=1, reviewer_id=99,
            now=datetime(2026, 12, 22, 12),
        )
    )
    await assert_rejected(
        lambda: service._cancel_request_unchecked(
            guild_id=100, request_id=1, requester_id=True,
        )
    )

@pytest.mark.asyncio
async def test_massban_requester_cannot_approve_own_request_even_with_reviewer_permissions(
    sessions, monkeypatch,
):
    """The command must keep the two-person boundary even for privileged requesters."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    import calypsa.bot as bot_module

    class FakeMember:
        def __init__(self, user_id):
            self.id = user_id
            self.guild_permissions = SimpleNamespace(ban_members=True)

    class FakeBot:
        def __init__(self):
            self.database = SimpleNamespace(session=sessions)

    requester = FakeMember(42)
    guild = SimpleNamespace(
        id=100,
        owner_id=900,
        me=FakeMember(901),
    )
    requester.guild = guild
    interaction = SimpleNamespace(
        guild=guild,
        user=requester,
        client=FakeBot(),
        response=SimpleNamespace(defer=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
    )

    monkeypatch.setattr(bot_module.discord, "Member", FakeMember)
    monkeypatch.setattr(bot_module, "CalypsaBot", FakeBot)

    async def grant_massban_review_permissions(self, subject, permission):
        return SimpleNamespace(
            allowed=permission in {"moderation.massban.approve", "moderation.ban"}
        )

    monkeypatch.setattr(
        bot_module.RBACService, "check", grant_massban_review_permissions
    )

    async def grant_massban_review_permissions_many(self, subject, permissions):
        return {
            permission: SimpleNamespace(allowed=True)
            for permission in permissions
        }

    monkeypatch.setattr(
        bot_module.RBACService, "check_many", grant_massban_review_permissions_many
    )
    execute = AsyncMock()
    monkeypatch.setattr(bot_module, "execute_approved_massban", execute)

    async with sessions() as session:
        request = await MassbanApprovalService(session)._create_request_unchecked(
            guild_id=100,
            requester_id=requester.id,
            target_user_ids=[11, 12],
            reason="Self-review regression",
        )
        await session.commit()

    await bot_module.massban_review_command.callback(
        interaction,
        request.id,
        bot_module.app_commands.Choice(
            name="Approve and execute", value="approve"
        ),
        "",
    )

    async with sessions() as session:
        stored = await session.get(MassbanApprovalRequest, request.id)
        assert stored.status == "pending_approval"
        assert stored.reviewer_id is None
        approval_event = await session.scalar(
            select(AuditLogEntry).where(
                AuditLogEntry.guild_id == 100,
                AuditLogEntry.event_type == "massban_approval_approved",
            )
        )
        assert approval_event is None

    interaction.followup.send.assert_awaited_once()
    assert "you are its requester" in interaction.followup.send.await_args.args[0]
    execute.assert_not_awaited()


@pytest.mark.parametrize(
    "corrupt_results",
    [
        {"unexpected": "mapping"},
        [None],
        [
            {"target_id": 11, "status": "started"},
            {"target_id": 11, "status": "started"},
        ],
        [{"target_id": 11, "status": "started", "case_number": True}],
        [{"target_id": 11, "status": []}],
    ],
)
@pytest.mark.asyncio
async def test_record_target_result_fails_closed_on_corrupt_persisted_rows(
    sessions, corrupt_results,
):
    async with sessions() as session:
        service = MassbanApprovalService(session)
        request = await service._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11],
            reason="Corrupt result regression",
        )
        await session.commit()
        assert await service._review_request_unchecked(
            guild_id=100, request_id=request.id, reviewer_id=99, approve=True,
        )
        await session.commit()
        assert await service._claim_execution_unchecked(
            guild_id=100, request_id=request.id, reviewer_id=99,
        ) is not None
        await session.commit()

        stored = await session.get(MassbanApprovalRequest, request.id)
        stored.results = corrupt_results
        await session.commit()

        assert not await service._record_target_result_unchecked(
            guild_id=100, request_id=request.id, reviewer_id=99,
            target_id=11, status="completed",
        )
        await session.commit()
        assert (await session.get(MassbanApprovalRequest, request.id)).results == corrupt_results


@pytest.mark.parametrize(
    "corrupt_results",
    [
        {"first": "row", "second": "row"},
        [None, None],
        [
            {"target_id": 11, "status": "completed"},
            {"target_id": 11, "status": "completed"},
        ],
        [
            {"target_id": 11, "status": "completed"},
            {"target_id": 12, "status": "completed", "case_number": True},
        ],
        [
            {"target_id": 11, "status": []},
            {"target_id": 12, "status": "completed"},
        ],
    ],
)
@pytest.mark.asyncio
async def test_finish_execution_fails_closed_on_corrupt_persisted_rows(
    sessions, corrupt_results,
):
    async with sessions() as session:
        service = MassbanApprovalService(session)
        request = await service._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11, 12],
            reason="Corrupt result completion regression",
        )
        await session.commit()
        assert await service._review_request_unchecked(
            guild_id=100, request_id=request.id, reviewer_id=99, approve=True,
        )
        await session.commit()
        assert await service._claim_execution_unchecked(
            guild_id=100, request_id=request.id, reviewer_id=99,
        ) is not None
        await session.commit()

        stored = await session.get(MassbanApprovalRequest, request.id)
        stored.results = corrupt_results
        await session.commit()

        assert not await service._finish_execution_unchecked(
            guild_id=100, request_id=request.id, reviewer_id=99,
        )
        await session.commit()
        stored = await session.get(MassbanApprovalRequest, request.id)
        assert stored.status == "executing"
        assert stored.results == corrupt_results

@pytest.mark.parametrize(
    ("field", "corrupt_value"),
    [
        ("target_user_ids", {}),
        ("target_user_ids", []),
        ("target_user_ids", [11, True]),
        ("target_user_ids", [11, 11]),
        ("target_user_ids", [9_223_372_036_854_775_808]),
        ("reason", ""),
        ("reason", "   "),
        ("reason", "x" * 1001),
    ],
)
@pytest.mark.asyncio
async def test_massban_review_fails_closed_on_corrupt_persisted_request_content(
    sessions, field, corrupt_value,
):
    async with sessions() as session:
        service = MassbanApprovalService(session)
        request = await service._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11],
            reason="Review content integrity",
        )
        await session.commit()

        stored = await session.get(MassbanApprovalRequest, request.id)
        setattr(stored, field, corrupt_value)
        await session.commit()

        assert not await service._review_request_unchecked(
            guild_id=100, request_id=request.id, reviewer_id=99, approve=True,
        )
        await session.commit()

    async with sessions() as session:
        stored = await session.get(MassbanApprovalRequest, request.id)
        assert stored.status == "pending_approval"
        assert stored.reviewer_id is None
        event = await session.scalar(
            select(AuditLogEntry).where(
                AuditLogEntry.guild_id == 100,
                AuditLogEntry.event_type == "massban_approval_approved",
            )
        )
        assert event is None


@pytest.mark.parametrize(
    ("field", "corrupt_value"),
    [
        ("target_user_ids", {}),
        ("target_user_ids", []),
        ("target_user_ids", [11, False]),
        ("target_user_ids", [11, 11]),
        ("target_user_ids", [9_223_372_036_854_775_808]),
        ("reason", ""),
        ("reason", "   "),
        ("reason", "x" * 1001),
    ],
)
@pytest.mark.asyncio
async def test_massban_execution_claim_fails_closed_on_corrupt_persisted_request_content(
    sessions, field, corrupt_value,
):
    async with sessions() as session:
        service = MassbanApprovalService(session)
        request = await service._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11],
            reason="Execution content integrity",
        )
        await session.commit()
        assert await service._review_request_unchecked(
            guild_id=100, request_id=request.id, reviewer_id=99, approve=True,
        )
        await session.commit()

        stored = await session.get(MassbanApprovalRequest, request.id)
        setattr(stored, field, corrupt_value)
        await session.commit()

        assert await service._claim_execution_unchecked(
            guild_id=100, request_id=request.id, reviewer_id=99,
        ) is None
        await session.commit()

    async with sessions() as session:
        stored = await session.get(MassbanApprovalRequest, request.id)
        assert stored.status == "approved"
        assert stored.reviewer_id == 99
        event = await session.scalar(
            select(AuditLogEntry).where(
                AuditLogEntry.guild_id == 100,
                AuditLogEntry.event_type == "massban_execution_started",
            )
        )
        assert event is None

@pytest.mark.asyncio
async def test_massban_pending_list_expires_old_requests_in_bounded_ordered_batches(sessions):
    now = datetime(2026, 12, 22, 12, tzinfo=UTC)
    async with sessions() as session:
        service = MassbanApprovalService(session)
        requests = []
        # Space creations exactly one day apart so each earlier request is
        # already expired at the next request's capacity check.
        for index in range(105):
            created_at = now - timedelta(days=105 - index)
            requests.append(await service._create_request_unchecked(
                guild_id=100,
                requester_id=42,
                target_user_ids=[10_000 + index],
                reason="Expired backlog fixture",
                now=created_at,
            ))
        await session.commit()

        assert await service._list_pending_unchecked(guild_id=100, now=now) == []
        await session.flush()
        expired = list((await session.scalars(
            select(MassbanApprovalRequest).where(
                MassbanApprovalRequest.guild_id == 100,
                MassbanApprovalRequest.status == "expired",
            ).order_by(
                MassbanApprovalRequest.expires_at.asc(),
                MassbanApprovalRequest.id.asc(),
            )
        )).all())
        still_pending = list((await session.scalars(
            select(MassbanApprovalRequest).where(
                MassbanApprovalRequest.guild_id == 100,
                MassbanApprovalRequest.status == "pending_approval",
            ).order_by(MassbanApprovalRequest.id.asc())
        )).all())
        assert len(expired) == MAX_EXPIRED_MASSBAN_REQUESTS_PER_PASS
        assert len(still_pending) == 5
        assert [item.id for item in expired] == [item.id for item in requests[:100]]

        assert await service._list_pending_unchecked(guild_id=100, now=now) == []
        await session.commit()

        remaining = list((await session.scalars(
            select(MassbanApprovalRequest.id).where(
                MassbanApprovalRequest.guild_id == 100,
                MassbanApprovalRequest.status == "pending_approval",
            )
        )).all())
        assert remaining == []
        audit_events = list((await session.scalars(
            select(AuditLogEntry).where(
                AuditLogEntry.guild_id == 100,
                AuditLogEntry.event_type == "massban_approval_expired",
            )
        )).all())
        assert len(audit_events) == 105

@pytest.mark.asyncio
async def test_massban_requester_cannot_cancel_expired_request_and_expiry_is_audited(sessions):
    created = datetime(2026, 12, 20, 12, tzinfo=UTC)
    expired_at = created + timedelta(hours=25)
    async with sessions() as session:
        service = MassbanApprovalService(session)
        request = await service._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11],
            reason="Expired cancel race", now=created,
        )
        await session.commit()

        assert not await service._cancel_request_unchecked(
            guild_id=100, request_id=request.id, requester_id=42,
            now=expired_at,
        )
        await session.commit()

    async with sessions() as session:
        stored = await session.get(MassbanApprovalRequest, request.id)
        assert stored.status == "expired"
        cancelled = await session.scalar(
            select(AuditLogEntry).where(
                AuditLogEntry.guild_id == 100,
                AuditLogEntry.event_type == "massban_approval_cancelled",
            )
        )
        expired = await session.scalar(
            select(AuditLogEntry).where(
                AuditLogEntry.guild_id == 100,
                AuditLogEntry.event_type == "massban_approval_expired",
            )
        )
        assert cancelled is None
        assert expired is not None
        assert expired.details == {
            "request_id": request.id,
            "stage": "requester_cancel",
        }

@pytest.mark.parametrize(
    "extra_fields",
    [
        {"internal_token": "not-for-inspection"},
        {"moderator_note": "private staff data"},
        {"payload": {"secret": "unexpected"}},
        {"debug": None},
    ],
)
def test_massban_result_row_validation_rejects_unrecognized_fields(extra_fields):
    from calypsa.massban_approvals import _valid_massban_result_rows

    row = {"target_id": 11, "status": "completed", **extra_fields}
    assert not _valid_massban_result_rows(
        [row], [11], allow_started=False,
    )


@pytest.mark.parametrize(
    "row",
    [
        {"target_id": 11},
        {"status": "completed"},
        {"target_id": 11, "status": "completed", "message": "safe", "extra": 1},
    ],
)
def test_massban_result_row_validation_requires_known_identity_and_status_fields(row):
    from calypsa.massban_approvals import _valid_massban_result_rows

    assert not _valid_massban_result_rows(
        [row], [11], allow_started=False,
    )

@pytest.mark.parametrize(
    "row",
    [
        {"target_id": 11, "status": "started", "message": "must not be set yet"},
        {"target_id": 11, "status": "started", "case_number": 7},
        {"target_id": 11, "status": "failed", "case_number": 7},
        {"target_id": 11, "status": "skipped", "case_number": 7},
        {"target_id": 11, "status": "unknown", "case_number": 7},
    ],
)
def test_massban_result_row_validation_rejects_status_incompatible_fields(row):
    from calypsa.massban_approvals import _valid_massban_result_rows

    assert not _valid_massban_result_rows(
        [row], [11], allow_started=True,
    )



@pytest.mark.asyncio
async def test_approved_unclaimed_massban_is_recoverable_only_by_original_reviewer(sessions):
    now = datetime(2026, 12, 22, 12, tzinfo=UTC)
    async with sessions() as session:
        service = MassbanApprovalService(session)
        request = await service._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11],
            reason="Reviewer-bound recovery", now=now,
        )
        await session.commit()
        async with session.begin():
            assert await service._review_request_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99,
                approve=True, now=now + timedelta(hours=1),
            )
        async with session.begin():
            assert not await service._review_request_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99,
                approve=True, now=now + timedelta(hours=2),
            )
            existing = await service._get_request_unchecked(guild_id=100, request_id=request.id)
            assert existing is not None
            assert existing.status == "approved"
            assert existing.reviewer_id == 99
            assert await service._claim_execution_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=100,
                now=now + timedelta(hours=2),
            ) is None
            claimed = await service._claim_execution_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=99,
                now=now + timedelta(hours=2),
            )
            assert claimed is not None
            assert claimed.status == "executing"


@pytest.mark.parametrize(
    ("actor_guild_id", "actor_can_ban", "bot_can_ban"),
    [(100, False, True), (101, True, True), (100, True, False)],
)
@pytest.mark.asyncio
async def test_direct_massban_rechecks_discord_permissions_before_audit(
    sessions, actor_guild_id, actor_can_ban, bot_can_ban,
):
    from types import SimpleNamespace

    class Database:
        def session(self):
            return sessions()

    guild = SimpleNamespace(
        id=100, owner_id=500,
        me=SimpleNamespace(guild_permissions=SimpleNamespace(ban_members=bot_can_ban)),
    )
    actor = SimpleNamespace(
        id=42, guild=SimpleNamespace(id=actor_guild_id),
        guild_permissions=SimpleNamespace(ban_members=actor_can_ban),
    )
    with pytest.raises(MassbanApprovalError, match="Discord Ban Members|belong to the target server"):
        await execute_massban_without_approval(
            Database(), guild=guild, actor=actor,
            targets=[SimpleNamespace(id=11, guild=SimpleNamespace(id=100))],
            reason="Permission drift",
        )
    async with sessions() as session:
        assert await session.scalar(select(AuditLogEntry)) is None


def test_massban_permission_gate_preserves_guild_owner_bypass():
    from types import SimpleNamespace

    from calypsa.massban_approvals import _discord_ban_permissions_available

    guild = SimpleNamespace(
        id=100, owner_id=42,
        me=SimpleNamespace(guild_permissions=SimpleNamespace(ban_members=True)),
    )
    owner = SimpleNamespace(
        id=42, guild=SimpleNamespace(id=100),
        guild_permissions=SimpleNamespace(ban_members=False),
    )
    assert _discord_ban_permissions_available(guild, owner)


@pytest.mark.asyncio
async def test_approved_massban_does_not_consume_claim_after_bot_permission_is_removed(sessions):
    from types import SimpleNamespace

    class Database:
        def session(self):
            return sessions()

    guild = SimpleNamespace(
        id=100,
        me=SimpleNamespace(guild_permissions=SimpleNamespace(ban_members=False)),
        get_member=lambda target_id: SimpleNamespace(id=target_id),
        fetch_member=None,
    )
    reviewer = SimpleNamespace(
        id=99, guild=SimpleNamespace(id=100),
        guild_permissions=SimpleNamespace(ban_members=True),
    )
    async with sessions() as session:
        request = await MassbanApprovalService(session)._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11],
            reason="Permission removed after approval",
        )
        await session.commit()
        async with session.begin():
            assert await MassbanApprovalService(session)._review_request_unchecked(
                guild_id=100, request_id=request.id, reviewer_id=reviewer.id,
                approve=True,
            )
    assert await execute_approved_massban(
        Database(), guild=guild, reviewer=reviewer, request_id=request.id,
    ) is None
    async with sessions() as session:
        stored = await session.get(MassbanApprovalRequest, request.id)
        assert stored is not None
        assert stored.status == "approved"
        assert stored.results is None
        started = await session.scalar(select(AuditLogEntry).where(
            AuditLogEntry.guild_id == 100,
            AuditLogEntry.event_type == "massban_execution_started",
        ))
        assert started is None


@pytest.mark.parametrize(
    "target_specs",
    [
        [],
        [(11, 100)] * 6,
        [(11, 100), (11, 100)],
        [(True, 100)],
        [(12, 101)],
    ],
)
@pytest.mark.asyncio
async def test_direct_massban_rejects_invalid_target_batches_before_bypass_audit(sessions, target_specs):
    from types import SimpleNamespace

    class Database:
        def session(self):
            return sessions()

    guild = SimpleNamespace(
        id=100, owner_id=500,
        me=SimpleNamespace(guild_permissions=SimpleNamespace(ban_members=True)),
    )
    actor = SimpleNamespace(
        id=42, guild=SimpleNamespace(id=100),
        guild_permissions=SimpleNamespace(ban_members=True),
    )
    targets = [
        SimpleNamespace(id=target_id, guild=SimpleNamespace(id=guild_id))
        for target_id, guild_id in target_specs
    ]
    with pytest.raises(MassbanApprovalError):
        await execute_massban_without_approval(
            Database(), guild=guild, actor=actor, targets=targets,
            reason="Validate the whole batch first",
        )
    async with sessions() as session:
        assert await session.scalar(select(AuditLogEntry)) is None


@pytest.mark.parametrize("reason", ["", "   ", "x" * 1001, None])
@pytest.mark.asyncio
async def test_direct_massban_rejects_invalid_reason_before_bypass_audit(sessions, reason):
    from types import SimpleNamespace

    class Database:
        def session(self):
            return sessions()

    guild = SimpleNamespace(
        id=100, owner_id=500,
        me=SimpleNamespace(guild_permissions=SimpleNamespace(ban_members=True)),
    )
    actor = SimpleNamespace(
        id=42, guild=SimpleNamespace(id=100),
        guild_permissions=SimpleNamespace(ban_members=True),
    )
    targets = [SimpleNamespace(id=11, guild=SimpleNamespace(id=100))]
    with pytest.raises(MassbanApprovalError, match="reason must contain"):
        await execute_massban_without_approval(
            Database(), guild=guild, actor=actor, targets=targets, reason=reason,
        )
    async with sessions() as session:
        assert await session.scalar(select(AuditLogEntry)) is None



@pytest.mark.parametrize(
    "missing_permission",
    [
        "moderation.massban",
        "moderation.massban.bypass_approval",
        "moderation.ban",
    ],
)
@pytest.mark.asyncio
async def test_direct_massban_rechecks_all_bypass_grants_at_service_boundary(
    sessions, monkeypatch, missing_permission,
):
    from types import SimpleNamespace
    import calypsa.massban_approvals as approvals_module

    checked_permissions = []

    async def permission_gate(session, guild, actor, permissions):
        checked_permissions.append(tuple(permissions))
        return missing_permission not in permissions

    monkeypatch.setattr(
        approvals_module, "_massban_rbac_permissions_available", permission_gate,
    )

    class Database:
        def session(self):
            return sessions()

    guild = SimpleNamespace(
        id=100,
        owner_id=500,
        me=SimpleNamespace(guild_permissions=SimpleNamespace(ban_members=True)),
    )
    actor = SimpleNamespace(
        id=42,
        guild=SimpleNamespace(id=100),
        guild_permissions=SimpleNamespace(ban_members=True),
    )
    targets = [SimpleNamespace(id=11, guild=SimpleNamespace(id=100))]

    with pytest.raises(MassbanApprovalError, match="moderation.massban"):
        await execute_massban_without_approval(
            Database(),
            guild=guild,
            actor=actor,
            targets=targets,
            reason="Missing direct-bypass grant",
        )

    assert checked_permissions == [(
        "moderation.massban",
        "moderation.massban.bypass_approval",
        "moderation.ban",
    )]
    async with sessions() as session:
        bypass_event = await session.scalar(select(AuditLogEntry).where(
            AuditLogEntry.guild_id == 100,
            AuditLogEntry.event_type == "massban_approval_bypassed",
        ))
        assert bypass_event is None


@pytest.mark.asyncio
async def test_massban_requester_cannot_self_approve_through_public_service_even_as_owner(sessions):
    async with sessions() as session:
        guild = SimpleNamespace(id=100, owner_id=42)
        actor = SimpleNamespace(id=42, guild=SimpleNamespace(id=100))
        service = MassbanApprovalService(session)
        request = await service.create_request(
            guild=guild,
            actor=actor,
            guild_id=100,
            requester_id=42,
            target_user_ids=[11, 12],
            reason="Self-approval regression",
        )
        await session.commit()

        async with session.begin():
            approved = await service.review_request(
                guild=guild,
                actor=actor,
                guild_id=100,
                request_id=request.id,
                reviewer_id=42,
                approve=True,
            )
            approval_events = list((await session.scalars(
                select(AuditLogEntry).where(
                    AuditLogEntry.guild_id == 100,
                    AuditLogEntry.event_type == "massban_approval_approved",
                )
            )).all())

        assert approved is False
        assert request.status == "pending_approval"
        assert request.reviewer_id is None
        assert approval_events == []


@pytest.mark.asyncio
async def test_self_reviewed_legacy_massban_record_cannot_be_claimed_for_execution(sessions):
    async with sessions() as session:
        service = MassbanApprovalService(session)
        request = await service._create_request_unchecked(
            guild_id=100,
            requester_id=42,
            target_user_ids=[11],
            reason="Legacy self-review regression",
        )
        await session.commit()

        async with session.begin():
            request.status = "approved"
            request.reviewer_id = 42
            request.reviewed_at = datetime.now(UTC)
            await session.flush()
            claimed = await service._claim_execution_unchecked(
                guild_id=100,
                request_id=request.id,
                reviewer_id=42,
            )

        assert claimed is None
        assert request.status == "approved"
        assert request.reviewer_id == request.requester_id


@pytest.mark.asyncio
async def test_direct_massban_uses_the_audited_target_snapshot_when_input_list_changes(
    sessions, monkeypatch,
):
    from types import SimpleNamespace
    import calypsa.massban_approvals as approvals_module
    import calypsa.moderation as moderation_module

    original_targets = [
        SimpleNamespace(id=11, guild=SimpleNamespace(id=100)),
        SimpleNamespace(id=12, guild=SimpleNamespace(id=100)),
    ]
    replacement_target = SimpleNamespace(id=99, guild=SimpleNamespace(id=100))
    executed_ids = []

    async def mutate_input_during_authorization(session, guild, actor, permissions):
        # This runs after synchronous validation, at the first awaited service gate.
        original_targets[:] = [replacement_target]
        return True

    class FakeModerationService:
        def __init__(self, session):
            self.session = session

        async def execute(self, guild, actor, target, action, reason):
            executed_ids.append(target.id)
            return SimpleNamespace(case_number=len(executed_ids))

    class Database:
        def session(self):
            return sessions()

    monkeypatch.setattr(
        approvals_module,
        "_massban_rbac_permissions_available",
        mutate_input_during_authorization,
    )
    monkeypatch.setattr(moderation_module, "ModerationService", FakeModerationService)

    guild = SimpleNamespace(
        id=100,
        owner_id=500,
        me=SimpleNamespace(guild_permissions=SimpleNamespace(ban_members=True)),
    )
    actor = SimpleNamespace(
        id=42,
        guild=SimpleNamespace(id=100),
        guild_permissions=SimpleNamespace(ban_members=True),
    )
    results = await execute_massban_without_approval(
        Database(), guild=guild, actor=actor, targets=original_targets,
        reason="Freeze the audited batch",
    )

    assert original_targets == [replacement_target]
    assert executed_ids == [11, 12]
    assert [row["target_id"] for row in results] == [11, 12]
    async with sessions() as session:
        bypass = await session.scalar(select(AuditLogEntry).where(
            AuditLogEntry.guild_id == 100,
            AuditLogEntry.event_type == "massban_approval_bypassed",
        ))
        assert bypass is not None
        assert bypass.details["target_ids"] == [11, 12]



@pytest.mark.asyncio
async def test_non_owner_with_explicit_bypass_grants_executes_without_approval(
    sessions, monkeypatch,
):
    """An explicit bypass grant chooses the direct path, not self-review."""
    from calypsa.models import GuildRole, MemberRoleAssignment, RolePermission

    executed = []

    class FakeModerationService:
        def __init__(self, session):
            self.session = session

        async def execute(self, guild, actor, target, action, reason):
            executed.append((actor.id, target.id, action, reason))
            return SimpleNamespace(case_number=1200 + target.id)

    monkeypatch.setattr(
        "calypsa.moderation.ModerationService", FakeModerationService,
    )

    class Database:
        def session(self):
            return sessions()

    async with sessions() as session:
        role = GuildRole(
            guild_id=100, name="Massban bypass operator",
            priority=80, is_system=False,
        )
        session.add(role)
        await session.flush()
        session.add_all([
            RolePermission(role_id=role.id, permission="moderation.massban"),
            RolePermission(
                role_id=role.id, permission="moderation.massban.bypass_approval",
            ),
            RolePermission(role_id=role.id, permission="moderation.ban"),
            MemberRoleAssignment(
                guild_id=100, user_id=42, role_id=role.id, granted_by=500,
            ),
        ])
        await session.commit()

    guild = SimpleNamespace(
        id=100, owner_id=500,
        me=SimpleNamespace(guild_permissions=SimpleNamespace(ban_members=True)),
    )
    actor = SimpleNamespace(
        id=42, guild=SimpleNamespace(id=100),
        guild_permissions=SimpleNamespace(ban_members=True),
    )
    targets = [SimpleNamespace(id=11, guild=SimpleNamespace(id=100))]

    results = await execute_massban_without_approval(
        Database(), guild=guild, actor=actor, targets=targets,
        reason="Explicit bypass grant",
    )

    assert results == [
        {"target_id": 11, "status": "completed", "case_number": 1211},
    ]
    assert executed == [(42, 11, "ban", "Explicit bypass grant")]
    async with sessions() as session:
        bypass = await session.scalar(select(AuditLogEntry).where(
            AuditLogEntry.guild_id == 100,
            AuditLogEntry.event_type == "massban_approval_bypassed",
        ))
        assert bypass is not None
        assert bypass.actor_id == 42
        assert bypass.details["target_ids"] == [11]
        assert await session.scalar(select(MassbanApprovalRequest)) is None
        assert await session.scalar(select(AuditLogEntry).where(
            AuditLogEntry.event_type == "massban_approval_requested",
        )) is None


@pytest.mark.asyncio
async def test_massban_create_request_snapshots_targets_before_awaited_rbac_check(
    sessions, monkeypatch,
):
    from types import SimpleNamespace
    import calypsa.massban_approvals as approvals_module

    targets = [11, 12]

    async def mutate_during_rbac(_session, _guild, _actor, _permissions):
        targets[:] = [91, 92, 93]
        return True

    monkeypatch.setattr(
        approvals_module, "_massban_rbac_permissions_available",
        mutate_during_rbac,
    )
    async with sessions() as session:
        guild = SimpleNamespace(id=100, owner_id=999)
        actor = SimpleNamespace(id=42, guild=SimpleNamespace(id=100))
        request = await MassbanApprovalService(session).create_request(
            guild=guild, actor=actor, guild_id=100, requester_id=42,
            target_user_ids=targets, reason="Snapshot before RBAC await",
        )
        assert targets == [91, 92, 93]
        assert request.target_user_ids == [11, 12]
        await session.commit()
        stored = await session.get(MassbanApprovalRequest, request.id)
        assert stored.target_user_ids == [11, 12]


@pytest.mark.asyncio
async def test_internal_massban_create_request_snapshots_targets_before_capacity_await(
    sessions,
):
    from unittest.mock import AsyncMock

    targets = [21, 22]
    async with sessions() as session:
        service = MassbanApprovalService(session)

        async def mutate_during_capacity(_guild_id):
            targets[:] = [81, 82, 83]

        service._lock_pending_request_capacity = AsyncMock(
            side_effect=mutate_during_capacity,
        )
        request = await service._create_request_unchecked(
            guild_id=100, requester_id=42,
            target_user_ids=targets, reason="Snapshot before capacity await",
        )
        assert targets == [81, 82, 83]
        assert request.target_user_ids == [21, 22]


@pytest.mark.asyncio
async def test_dashboard_bypass_request_is_preapproved_and_audited(sessions):
    from calypsa.massban_approvals import MASSBAN_APPROVAL_BYPASS_NOTE

    async with sessions() as session:
        request = await MassbanApprovalService(session)._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11, 12],
            reason="Confirmed raid", bypass_approval_by=42,
        )
        await session.commit()
        assert request.status == "approved"
        assert request.reviewer_id == 42
        assert request.review_note == MASSBAN_APPROVAL_BYPASS_NOTE
        event = await session.scalar(select(AuditLogEntry).where(
            AuditLogEntry.guild_id == 100,
            AuditLogEntry.event_type == "massban_approval_bypassed",
        ))
        assert event is not None
        assert event.actor_id == 42
        assert event.details == {
            "request_id": request.id,
            "target_count": 2,
            "target_ids": [11, 12],
            "reason": "Confirmed raid",
        }
        assert await session.scalar(select(AuditLogEntry).where(
            AuditLogEntry.event_type == "massban_approval_requested",
        )) is None


@pytest.mark.asyncio
async def test_dashboard_bypass_execution_revalidates_owner_bypass_permission(sessions):
    from calypsa.massban_approvals import MASSBAN_APPROVAL_BYPASS_NOTE

    guild = SimpleNamespace(
        id=100, owner_id=42,
        me=SimpleNamespace(guild_permissions=SimpleNamespace(ban_members=True)),
    )
    actor = SimpleNamespace(
        id=42, guild=SimpleNamespace(id=100),
        guild_permissions=SimpleNamespace(ban_members=True),
    )
    async with sessions() as session:
        request = await MassbanApprovalService(session)._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11],
            reason="Owner bypass", bypass_approval_by=42,
        )
        await session.commit()
        async with session.begin():
            claimed = await MassbanApprovalService(session).claim_execution(
                guild=guild, actor=actor, guild_id=100, request_id=request.id,
            )
        assert claimed is not None
        assert claimed.review_note == MASSBAN_APPROVAL_BYPASS_NOTE
        stored = await session.get(MassbanApprovalRequest, request.id)
        assert stored.status == "executing"


@pytest.mark.asyncio
async def test_dashboard_bypass_execution_stays_unclaimed_without_bypass_permission(monkeypatch, sessions):
    from calypsa import massban_approvals

    async def deny_permissions(session, guild, actor, permissions):
        assert permissions == (
            "moderation.massban", "moderation.massban.bypass_approval", "moderation.ban",
        )
        return False

    monkeypatch.setattr(massban_approvals, "_massban_rbac_permissions_available", deny_permissions)
    guild = SimpleNamespace(
        id=100, owner_id=999,
        me=SimpleNamespace(guild_permissions=SimpleNamespace(ban_members=True)),
    )
    actor = SimpleNamespace(
        id=42, guild=SimpleNamespace(id=100),
        guild_permissions=SimpleNamespace(ban_members=True),
    )
    async with sessions() as session:
        request = await MassbanApprovalService(session)._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11],
            reason="Permission removed after request", bypass_approval_by=42,
        )
        await session.commit()
        async with session.begin():
            claimed = await MassbanApprovalService(session).claim_execution(
                guild=guild, actor=actor, guild_id=100, request_id=request.id,
            )
        assert claimed is None
        stored = await session.get(MassbanApprovalRequest, request.id)
        assert stored.status == "approved"


@pytest.mark.asyncio
async def test_dashboard_bypass_worker_executes_and_persists_each_target(monkeypatch, sessions):
    calls = []

    class FakeModerationService:
        def __init__(self, session):
            self.session = session

        async def execute(self, guild, actor, target, action, reason):
            calls.append((guild.id, actor.id, target.id, action, reason))
            return SimpleNamespace(case_number=800 + target.id)

    monkeypatch.setattr("calypsa.moderation.ModerationService", FakeModerationService)

    class Database:
        def session(self):
            return sessions()

    guild = SimpleNamespace(
        id=100, owner_id=42,
        me=SimpleNamespace(guild_permissions=SimpleNamespace(ban_members=True)),
        get_member=lambda target_id: SimpleNamespace(id=target_id),
        fetch_member=None,
    )
    owner = SimpleNamespace(
        id=42, guild=SimpleNamespace(id=100),
        guild_permissions=SimpleNamespace(ban_members=True),
    )
    async with sessions() as session:
        request = await MassbanApprovalService(session)._create_request_unchecked(
            guild_id=100, requester_id=42, target_user_ids=[11, 12],
            reason="Owner dashboard bypass", bypass_approval_by=42,
        )
        await session.commit()

    outcome = await execute_approved_massban(
        Database(), guild=guild, reviewer=owner, request_id=request.id,
    )
    assert outcome is not None
    status, results = outcome
    assert status == "completed"
    assert [item["status"] for item in results] == ["completed", "completed"]
    assert calls == [
        (100, 42, 11, "ban", "Owner dashboard bypass"),
        (100, 42, 12, "ban", "Owner dashboard bypass"),
    ]
    async with sessions() as session:
        stored = await session.get(MassbanApprovalRequest, request.id)
        assert stored.status == "completed"
        assert stored.reviewer_id == 42
        assert stored.results == [
            {"target_id": 11, "status": "completed", "case_number": 811},
            {"target_id": 12, "status": "completed", "case_number": 812},
        ]
