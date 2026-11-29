"""Tests for Category 2: Persistent Memory, Async Memory Queue, PII Redaction, and Compaction."""

from __future__ import annotations

from pathlib import Path

import pytest

from family_trip_planner.memory.async_memory_manager import AsyncMemoryManager
from family_trip_planner.memory.compaction import ConversationCompactor
from family_trip_planner.memory.persistent_memory import PersistentFamilyMemoryStore


def test_persistent_memory_scrubs_pii_and_persists_across_restarts(tmp_path: Path) -> None:
    db_file = tmp_path / "family_mem.db"
    store1 = PersistentFamilyMemoryStore(db_path=db_file)
    saved = store1.save_memory(
        user_id="family_42",
        category="family_profile",
        summary=(
            "Family of 2 adults and 2 kids prefers Booking.com and Agoda in Galilee. "
            "Contact parent@example.com or +1-555-234-5678, passport AB1234567."
        ),
        structured_facts={
            "adults": 2,
            "kids": 2,
            "email": "parent@example.com",
            "preferred_sites": ["Booking.com", "Agoda"],
        },
    )
    assert "[REDACTED_EMAIL]" in saved.summary
    assert "[REDACTED_PHONE]" in saved.summary
    assert "[REDACTED_PASSPORT]" in saved.summary
    assert "parent@example.com" not in saved.summary
    assert saved.structured_facts["email"] == "[REDACTED_SENSITIVE_FIELD]"

    # Re-open a fresh store instance pointing to the same SQLite DB to verify persistence
    store2 = PersistentFamilyMemoryStore(db_path=db_file)
    recalled = store2.search_memories(user_id="family_42", query="Galilee Booking.com kids", limit=3)
    assert len(recalled) == 1
    assert recalled[0].relevance_score > 0
    assert recalled[0].structured_facts["adults"] == 2


@pytest.mark.asyncio
async def test_async_memory_manager_runs_non_blocking_in_background(tmp_path: Path) -> None:
    store = PersistentFamilyMemoryStore(db_path=tmp_path / "async_mem.db")
    manager = AsyncMemoryManager(store=store)

    queued = manager.enqueue_consolidation(
        user_id="family_async",
        session_id="sess-001",
        category="trip_search",
        raw_summary="Searched Rome family hotels and flights from TLV.",
        facts={"region": "Rome", "adults": 2, "kids": 3},
    )
    assert queued is True
    await manager.drain(timeout_seconds=3.0)
    await manager.close()

    assert manager.processed_count == 1
    assert store.count_memories("family_async") == 1


def test_conversation_compactor_reduces_token_bloat() -> None:
    compactor = ConversationCompactor(max_tokens=100, keep_recent=2)
    messages = [
        {"role": "user", "content": f"Turn {i}: comparing family hotels in Galilee and Rome " * 6}
        for i in range(8)
    ]
    report = compactor.compact_messages(messages)
    assert report.was_compacted is True
    assert report.summarized_count == 6
    assert len(report.compacted_messages) == 3  # 1 summary + 2 recent
    assert report.compacted_token_estimate < report.original_token_estimate
