"""P2-T02: unique constraints, FK cascade, CHECK, and defaults behaviours."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from mike_common.db.models import (
    ApprovalBatch,
    ApprovalRequest,
    AuditLog,
    AuthToken,
    Conversation,
    ConversationMessage,
    InterestKeyword,
    KnowledgeDomain,
    KnowledgeEntity,
    KnowledgeItem,
    KnowledgeRelationship,
    NewsItem,
    OutboxMessage,
    Task,
    User,
    WeatherCache,
)


@pytest.fixture()
def user(dbsession: Session) -> User:
    u = User(
        username=f"testuser-{uuid.uuid4().hex[:8]}",
        password_hash="argon2id$fakehash",
        role="user",
    )
    dbsession.add(u)
    dbsession.flush()
    return u


def test_user_defaults(dbsession: Session, user: User) -> None:
    assert user.totp_enabled is False
    assert user.role == "user"
    assert user.default_approval_tier == 2
    assert user.auto_allow_paths == []
    assert user.created_at is not None and user.updated_at is not None


def test_user_role_check(dbsession: Session, user: User) -> None:
    dbsession.add(User(username="badrole", password_hash="x", role="superuser"))
    with pytest.raises(IntegrityError):
        dbsession.commit()


def test_unique_username(dbsession: Session, user: User) -> None:
    dbsession.add(User(username=user.username, password_hash="x"))
    with pytest.raises(IntegrityError):
        dbsession.commit()


def test_auth_token_revocation_flow(dbsession: Session, user: User) -> None:
    now = datetime.now(UTC)
    tok = AuthToken(
        user_id=user.id,
        token_hash="sha256:" + uuid.uuid4().hex,
        issued_at=now,
        expires_at=now + timedelta(days=7),
        ip_address="192.168.1.50",
        user_agent="pytest",
    )
    dbsession.add(tok)
    dbsession.commit()
    tok.revoked = True
    dbsession.commit()
    assert tok.revoked is True


def test_interest_keyword_weight_check(dbsession: Session, user: User) -> None:
    dbsession.add(
        InterestKeyword(user_id=user.id, keyword="AI", weight=1.5)
    )
    with pytest.raises(IntegrityError):
        dbsession.commit()


def test_unique_interest_per_user(dbsession: Session, user: User) -> None:
    dbsession.add(InterestKeyword(user_id=user.id, keyword="Rust", weight=0.5))
    dbsession.commit()
    dbsession.add(InterestKeyword(user_id=user.id, keyword="Rust", weight=0.9))
    with pytest.raises(IntegrityError):
        dbsession.commit()


def test_weather_cache_expires(dbsession: Session, user: User) -> None:
    from mike_common.db.models import UserLocation

    loc = UserLocation(
        user_id=user.id,
        label="Home",
        lat=40.71,
        lon=-74.0,
        city_name="New York",
        timezone="America/New_York",
        is_primary=True,
    )
    dbsession.add(loc)
    dbsession.flush()
    now = datetime.now(UTC)
    wc = WeatherCache(
        user_id=user.id,
        location_id=loc.id,
        forecast_data={"temp_c": 21.5, "forecast": [{"day": "Mon", "rain": 0.2}]},
        fetched_at=now,
        expires_at=now + timedelta(minutes=30),
    )
    dbsession.commit()
    assert wc.forecast_data["temp_c"] == 21.5
    assert wc.expires_at > wc.fetched_at


def test_outbox_requires_valid_approval(dbsession: Session, user: User) -> None:
    msg = OutboxMessage(
        user_id=user.id,
        recipient="friend@example.com",
        subject="Hi",
        body="Hello from Mike",
        approval_id=uuid.uuid4(),  # non-existent approval -> FK violation
    )
    dbsession.add(msg)
    with pytest.raises(IntegrityError):
        dbsession.commit()


def test_outbox_status_transitions(dbsession: Session, user: User) -> None:
    msg = OutboxMessage(
        user_id=user.id, recipient="a@b.com", subject="s", body="b"
    )
    dbsession.add(msg)
    dbsession.commit()
    assert msg.status == "pending" and msg.attempts == 0
    msg.status = "sent"
    msg.sent_at = datetime.now(UTC)
    msg.attempts = 1
    dbsession.commit()
    assert msg.status == "sent"


def test_approval_tier_and_expiry(dbsession: Session, user: User) -> None:
    batch = ApprovalBatch(user_id=user.id, title="Batch of 3", max_tier=1, size=3)
    dbsession.add(batch)
    dbsession.flush()
    ar = ApprovalRequest(
        requester=user.id,
        actor_service="search-notification",
        batch_id=batch.id,
        action_type="knowledge_add",
        summary="Save AI article",
        diff="-",
        risk_level="low",
        risk_score=0.1,
        urgency_score=0.6,
        scope_score=0.1,
        tier=1,
        tier_reasoning="score 0.22, floor knowledge_add=1",
        context_profile="knowledge_save_auto_discovered",
        expires_at=datetime.now(UTC) + timedelta(hours=24),
    )
    dbsession.add(ar)
    dbsession.commit()
    assert ar.batch_id == batch.id
    assert ar.status == "pending" and ar.mfa_required is False
    assert ar.approval_token_hash is None


def test_news_item_dedup_hash(dbsession: Session, user: User) -> None:
    h = uuid.uuid4().hex * 2  # 64 chars
    item = NewsItem(
        user_id=user.id,
        title="AI breakthrough",
        url="https://example.com/a",
        content_hash=h,
        source="newsapi",
        relevance_score=0.97,
        matched_keywords=["AI"],
        is_breakthrough=True,
    )
    dbsession.add(item)
    dbsession.commit()
    dup = NewsItem(
        user_id=user.id,
        title="AI breakthrough (copy)",
        url="https://example.com/b",
        content_hash=h,
        source="newsapi",
    )
    dbsession.add(dup)
    with pytest.raises(IntegrityError):
        dbsession.commit()


def test_task_self_referential_subtask(dbsession: Session, user: User) -> None:
    parent = Task(user_id=user.id, title="Plan trip", priority=3)
    dbsession.add(parent)
    dbsession.flush()
    child = Task(user_id=user.id, title="Book flights", parent_task_id=parent.id)
    dbsession.add(child)
    dbsession.commit()
    assert child.parent_task_id == parent.id


def test_conversation_cascade_delete(
    dbsession: Session, user: User
) -> None:
    convo = Conversation(user_id=user.id, message_count=2)
    dbsession.add(convo)
    dbsession.flush()
    for role in ("user", "assistant"):
        dbsession.add(
            ConversationMessage(
                conversation_id=convo.id, role=role, content="hello " + role
            )
        )
    dbsession.commit()
    dbsession.delete(convo)
    dbsession.commit()
    remaining = (
        dbsession.query(ConversationMessage)
        .filter_by(conversation_id=convo.id)
        .count()
    )
    assert remaining == 0


def test_audit_log_insert_only_shape(dbsession: Session, user: User) -> None:
    entry = AuditLog(
        actor=user.username,
        actor_type="user",
        action="approval_approved",
        target="approval_request:" + str(uuid.uuid4()),
        metadata_json={"tier": 2, "channel": "ui"},
        ip_address="10.0.0.9",
        result="success",
    )
    dbsession.add(entry)
    dbsession.commit()
    assert entry.result == "success"
    assert entry.metadata_json["tier"] == 2


def test_knowledge_graph_relationships(
    dbsession: Session, user: User
) -> None:
    domain = KnowledgeDomain(user_id=user.id, path="1.", name="Root", depth=0)
    dbsession.add(domain)
    dbsession.flush()
    item_a = KnowledgeItem(
        user_id=user.id,
        domain_id=domain.id,
        path="1/a.md",
        file_hash=uuid.uuid4().hex * 2,
        title="Doc A",
        type="note",
        format="md",
        source="manual",
    )
    item_b = KnowledgeItem(
        user_id=user.id,
        domain_id=domain.id,
        path="1/b.md",
        file_hash=uuid.uuid4().hex * 2,
        title="Doc B",
        type="note",
        format="md",
        source="manual",
    )
    dbsession.add_all([item_a, item_b])
    dbsession.flush()
    rel = KnowledgeRelationship(
        source_item_id=item_a.id,
        target_item_id=item_b.id,
        relationship_type="references",
        extracted_by="llm",
        confidence=0.83,
    )
    dbsession.add(rel)
    dbsession.commit()

    dup = KnowledgeRelationship(
        source_item_id=item_a.id,
        target_item_id=item_b.id,
        relationship_type="references",
        extracted_by="manual",
    )
    dbsession.add(dup)
    with pytest.raises(IntegrityError):
        dbsession.commit()


def test_knowledge_entity_unique(dbsession: Session, user: User) -> None:
    dbsession.add(
        KnowledgeEntity(user_id=user.id, name="FastAPI", entity_type="Tech")
    )
    dbsession.commit()
    dbsession.add(
        KnowledgeEntity(user_id=user.id, name="FastAPI", entity_type="Tech")
    )
    with pytest.raises(IntegrityError):
        dbsession.commit()
