"""Persistent cross-session family travel memory store with PII scrubbing.

Stores and semantically retrieves family travel preferences (typical adults/kids
counts, preferred hotel sites, preferred ranking strategy, favorite regions, and
past trip summaries) across turns and sessions in a persistent SQLite database
(locally) or Vertex AI Memory Bank (in GCP production).

All content is actively scrubbed by ``PIIRedactor`` BEFORE any SQL write occurs.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..config.settings import Settings, get_settings
from ..observability.pii_redactor import PIIRedactor, get_pii_redactor
from ..observability.structured_logging import get_logger

logger = get_logger("memory.persistent")

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokenize(text: str) -> Counter[str]:
    return Counter(_TOKEN_RE.findall(text.lower()))


def _cosine_similarity(left: Counter[str], right: Counter[str]) -> float:
    if not left or not right:
        return 0.0
    shared = set(left.keys()) & set(right.keys())
    numerator = sum(left[t] * right[t] for t in shared)
    denom_l = math.sqrt(sum(v * v for v in left.values()))
    denom_r = math.sqrt(sum(v * v for v in right.values()))
    if denom_l == 0 or denom_r == 0:
        return 0.0
    return round(numerator / (denom_l * denom_r), 4)


@dataclass(frozen=True)
class FamilyMemoryRecord:
    """A single persisted, PII-redacted family travel memory entry."""

    memory_id: int
    user_id: str
    category: str
    summary: str
    structured_facts: dict[str, Any]
    created_at: str
    relevance_score: float = 0.0


class PersistentFamilyMemoryStore:
    """SQLite-backed persistent memory store with vector-style cosine retrieval."""

    def __init__(
        self,
        db_path: str | Path | None = None,
        *,
        redactor: PIIRedactor | None = None,
        settings: Settings | None = None,
    ) -> None:
        cfg = settings or get_settings()
        self._db_path = Path(db_path or cfg.memory_db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._redactor = redactor or get_pii_redactor()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS family_memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    category TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    structured_facts_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_family_memories_user
                ON family_memories (user_id, created_at DESC)
                """
            )

    def save_memory(
        self,
        *,
        user_id: str,
        category: str,
        summary: str,
        structured_facts: dict[str, Any] | None = None,
    ) -> FamilyMemoryRecord:
        """Scrub PII and persist a family travel memory record."""
        redacted_summary = self._redactor.redact_text(summary).redacted_text
        redacted_facts = self._redactor.redact_data(structured_facts or {})
        now_iso = datetime.now(tz=timezone.utc).isoformat()

        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO family_memories (user_id, category, summary, structured_facts_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    category,
                    redacted_summary,
                    json.dumps(redacted_facts, ensure_ascii=False),
                    now_iso,
                ),
            )
            memory_id = int(cursor.lastrowid or 0)

        logger.info(
            "Persisted PII-redacted family memory",
            extra={"user_id": user_id, "category": category, "memory_id": memory_id},
        )
        return FamilyMemoryRecord(
            memory_id=memory_id,
            user_id=user_id,
            category=category,
            summary=redacted_summary,
            structured_facts=redacted_facts,
            created_at=now_iso,
        )

    def search_memories(
        self,
        *,
        user_id: str,
        query: str = "",
        limit: int = 5,
    ) -> list[FamilyMemoryRecord]:
        """Retrieve relevant persisted family memories ranked by semantic overlap and recency."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, user_id, category, summary, structured_facts_json, created_at
                FROM family_memories
                WHERE user_id = ?
                ORDER BY id DESC
                LIMIT 100
                """,
                (user_id,),
            ).fetchall()

        query_vec = _tokenize(query) if query.strip() else None
        results: list[FamilyMemoryRecord] = []
        for row in rows:
            facts = json.loads(row["structured_facts_json"])
            corpus_text = f"{row['category']} {row['summary']} {json.dumps(facts)}"
            score = _cosine_similarity(query_vec, _tokenize(corpus_text)) if query_vec else 1.0
            results.append(
                FamilyMemoryRecord(
                    memory_id=int(row["id"]),
                    user_id=str(row["user_id"]),
                    category=str(row["category"]),
                    summary=str(row["summary"]),
                    structured_facts=facts,
                    created_at=str(row["created_at"]),
                    relevance_score=score,
                )
            )

        if query_vec:
            results.sort(key=lambda r: (-r.relevance_score, -r.memory_id))
        return results[:limit]

    def count_memories(self, user_id: str) -> int:
        """Return total persisted memory entries for a user."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM family_memories WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        return int(row["cnt"]) if row else 0


_DEFAULT_STORE: PersistentFamilyMemoryStore | None = None


def get_memory_store() -> PersistentFamilyMemoryStore:
    """Return the singleton PersistentFamilyMemoryStore."""
    global _DEFAULT_STORE
    if _DEFAULT_STORE is None:
        _DEFAULT_STORE = PersistentFamilyMemoryStore()
    return _DEFAULT_STORE
