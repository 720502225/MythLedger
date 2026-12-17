"""Portable SQLAlchemy 2.0 ORM models shared by SQLite and MySQL 8.4.

Schema follows SPEC_ARCHITECTURE.md section 3 verbatim:

1. modules            2. character_vault      3. drafts
4. sessions           5. turn_events          6. world_fact_edges
7. session_snapshots  8. turn_requests

Only portable column types are used (String, Text, Integer, Boolean, JSON,
DateTime) so the exact same models run on both backends. JSON columns hold
``dict`` / ``list`` values transparently on SQLite and MySQL.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class UTCDateTime(TypeDecorator):
    """Timezone-aware UTC timestamp that round-trips on SQLite and MySQL.

    MySQL ``DATETIME`` and SQLite both drop tzinfo on retrieval; this decorator
    normalises incoming values to UTC and re-attaches ``timezone.utc`` on the
    way out, without relying on any backend-specific SQL functions.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


def utcnow() -> datetime:
    """Return the current timezone-aware UTC timestamp."""

    return datetime.now(UTC)


def new_id(prefix: str = "") -> str:
    """Generate a compact UUID-string identifier (<=64 chars)."""

    raw = uuid.uuid4().hex
    return f"{prefix}{raw}"[:64] if prefix else raw


class Base(DeclarativeBase):
    """Declarative base for all MythLedger tables."""


class Module(Base):
    __tablename__ = "modules"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    ruleset: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    teaser: Mapped[str] = mapped_column(Text, nullable=False, default="")
    recommended_skills: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    estimated_turns: Mapped[int] = mapped_column(Integer, nullable=False, default=12)
    is_builtin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_blind_import: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    blueprint_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    audit_report_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)

    def __repr__(self) -> str:  # never dump blueprint (contains GM truth)
        return f"<Module id={self.id!r} title={self.title!r} ruleset={self.ruleset!r}>"


class CharacterVault(Base):
    __tablename__ = "character_vault"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    ruleset: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    class_or_occupation: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    sheet_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    chronicle_history_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:
        return f"<CharacterVault id={self.id!r} name={self.name!r}>"


class Draft(Base):
    __tablename__ = "drafts"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    payload_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow
    )


class Session(Base):
    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    module_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    ruleset: Mapped[str] = mapped_column(String(16), nullable=False, default="coc7e")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active", index=True)
    current_turn: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ending_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    forked_from_session_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    forked_at_turn: Mapped[int | None] = mapped_column(Integer, nullable=True)
    player_vault_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    state_revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pending_reaction_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    end_report_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:
        return (
            f"<Session id={self.id!r} module_id={self.module_id!r} "
            f"status={self.status!r} turn={self.current_turn}>"
        )


class TurnEvent(Base):
    __tablename__ = "turn_events"
    __table_args__ = (
        UniqueConstraint("session_id", "turn_seq", "event_index", name="uq_turn_events_session_seq_idx"),
        Index("ix_turn_events_session_turn", "session_id", "turn_seq"),
        Index("ix_turn_events_session_type", "session_id", "event_type"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False)
    turn_seq: Mapped[int] = mapped_column(Integer, nullable=False)
    event_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    location_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    visibility: Mapped[str] = mapped_column(String(32), nullable=False, default="public")
    witness_ids_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    payload_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)


class WorldFactEdge(Base):
    __tablename__ = "world_fact_edges"
    __table_args__ = (
        Index("ix_world_facts_active", "session_id", "valid_to_turn", "predicate"),
        Index("ix_world_facts_subject", "session_id", "subject_id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False)
    predicate: Mapped[str] = mapped_column(String(64), nullable=False)
    subject_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    object_val: Mapped[str] = mapped_column(Text, nullable=False, default="")
    meta_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    valid_from_turn: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    valid_to_turn: Mapped[int | None] = mapped_column(Integer, nullable=True)
    causal_event_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)


class SessionSnapshot(Base):
    __tablename__ = "session_snapshots"
    __table_args__ = (
        UniqueConstraint("session_id", "turn_seq", name="uq_session_snapshots_session_turn"),
        Index("ix_session_snapshots_session_turn", "session_id", "turn_seq"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False)
    turn_seq: Mapped[int] = mapped_column(Integer, nullable=False)
    player_sheet: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    companion_sheet: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    npcs: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    rooms_state: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    clocks: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    unlocked_clues: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    in_game_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=1380)
    combat_state: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    turn_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    ref_pointers: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    # Full SessionState dict so a fork can restore every field verbatim.
    state_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)


class SessionNPCRow(Base):
    """Materialised NPC roster for a session (built-in + GM-created dynamic)."""

    __tablename__ = "session_npcs"
    __table_args__ = (
        UniqueConstraint("session_id", "npc_id", name="uq_session_npcs_session_npc"),
        Index("ix_session_npcs_session_dynamic", "session_id", "is_dynamic"),
        Index("ix_session_npcs_session_updated", "session_id", "updated_turn"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    npc_id: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    room_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    role: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="alive")
    attitude: Mapped[str] = mapped_column(String(64), nullable=False, default="neutral")
    is_dynamic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    state_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_turn: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_turn: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    def __repr__(self) -> str:
        return (
            f"<SessionNPCRow id={self.id!r} session_id={self.session_id!r} "
            f"npc_id={self.npc_id!r} status={self.status!r}>"
        )


class SessionMemoryRow(Base):
    """A tagged, optionally embedded memory chunk recorded during a session."""

    __tablename__ = "session_memories"
    __table_args__ = (
        Index("ix_session_memories_session_turn", "session_id", "turn_seq"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    turn_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tags_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    embedding_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)

    def __repr__(self) -> str:
        return (
            f"<SessionMemoryRow id={self.id!r} session_id={self.session_id!r} "
            f"turn_seq={self.turn_seq}>"
        )


class TurnRequest(Base):
    __tablename__ = "turn_requests"
    __table_args__ = (
        UniqueConstraint("session_id", "client_request_id", name="uq_turn_requests_session_request"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    client_request_id: Mapped[str] = mapped_column(String(191), nullable=False)
    response_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)


class RulebookRow(Base):
    """A custom, player-imported rulebook (PDF/MD/TXT) metadata row."""

    __tablename__ = "rulebooks"

    rulebook_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    ruleset: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    source_type: Mapped[str] = mapped_column(String(16), nullable=False, default="txt")
    filename: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    chapters_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)

    def __repr__(self) -> str:
        return (
            f"<RulebookRow id={self.rulebook_id!r} title={self.title!r} "
            f"ruleset={self.ruleset!r}>"
        )


class RulebookChunkRow(Base):
    """A single retrievable text chunk belonging to a custom rulebook."""

    __tablename__ = "rulebook_chunks"
    __table_args__ = (
        Index("ix_rulebook_chunks_rulebook_chunk", "rulebook_id", "chunk_index"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    rulebook_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    ruleset: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    chapter: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    page_num: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    title: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    keywords: Mapped[str] = mapped_column(Text, nullable=False, default="")

    def __repr__(self) -> str:
        return (
            f"<RulebookChunkRow id={self.id!r} rulebook_id={self.rulebook_id!r} "
            f"chunk_index={self.chunk_index}>"
        )


TABLE_MODELS: tuple[type[Base], ...] = (
    Module,
    CharacterVault,
    Draft,
    Session,
    TurnEvent,
    WorldFactEdge,
    SessionSnapshot,
    SessionNPCRow,
    SessionMemoryRow,
    TurnRequest,
    RulebookRow,
    RulebookChunkRow,
)

__all__ = [
    "Base",
    "CharacterVault",
    "Draft",
    "Module",
    "RulebookChunkRow",
    "RulebookRow",
    "Session",
    "SessionMemoryRow",
    "SessionNPCRow",
    "SessionSnapshot",
    "TurnEvent",
    "TurnRequest",
    "UTCDateTime",
    "WorldFactEdge",
    "TABLE_MODELS",
    "new_id",
    "utcnow",
]
