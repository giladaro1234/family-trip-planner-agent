"""Asynchronous background memory consolidation worker.

Expensive memory extraction, preference consolidation, PII redaction, and
database persistence run asynchronously on a background ``asyncio.Task`` queue
so the conversational turn returns immediately without UI blocking.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from ..observability.structured_logging import get_logger
from ..observability.tracing import get_tracer
from .persistent_memory import PersistentFamilyMemoryStore, get_memory_store

logger = get_logger("memory.async_manager")
tracer = get_tracer("family_trip_planner.memory")


@dataclass(frozen=True)
class MemoryConsolidationJob:
    """Payload queued for background memory extraction and persistence."""

    user_id: str
    session_id: str
    category: str
    raw_summary: str
    facts: dict[str, Any]


class AsyncMemoryManager:
    """Non-blocking background queue for family travel memory consolidation."""

    def __init__(
        self,
        store: PersistentFamilyMemoryStore | None = None,
        *,
        max_queue_size: int = 256,
    ) -> None:
        self._store = store or get_memory_store()
        self._queue: asyncio.Queue[MemoryConsolidationJob] = asyncio.Queue(maxsize=max_queue_size)
        self._worker_task: asyncio.Task[None] | None = None
        self._processed_count: int = 0

    def _ensure_worker_started(self) -> None:
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = asyncio.create_task(
                self._worker_loop(),
                name="family-trip-async-memory-worker",
            )

    def enqueue_consolidation(
        self,
        *,
        user_id: str,
        session_id: str,
        category: str,
        raw_summary: str,
        facts: dict[str, Any],
    ) -> bool:
        """Schedule memory consolidation asynchronously without awaiting I/O.

        Returns:
            ``True`` if queued onto the background loop, ``False`` if dropped due to backpressure.
        """
        job = MemoryConsolidationJob(
            user_id=user_id,
            session_id=session_id,
            category=category,
            raw_summary=raw_summary,
            facts=facts,
        )
        try:
            loop = asyncio.get_running_loop()
            if loop.is_running():
                self._ensure_worker_started()
                self._queue.put_nowait(job)
                return True
        except RuntimeError:
            # No running event loop (e.g., synchronous caller): persist cleanly in fallback path.
            self._consolidate_job_sync(job)
            return True
        except asyncio.QueueFull:
            logger.warning(
                "Async memory queue full; dropping consolidation job to protect UI latency",
                extra={"user_id": user_id, "session_id": session_id, "category": category},
            )
            return False
        return False

    def _consolidate_job_sync(self, job: MemoryConsolidationJob) -> None:
        with tracer.start_as_current_span("memory.consolidate_async") as span:
            span.set_attribute("memory.category", job.category)
            span.set_attribute("session.id", job.session_id)
            self._store.save_memory(
                user_id=job.user_id,
                category=job.category,
                summary=job.raw_summary,
                structured_facts=job.facts,
            )
            self._processed_count += 1

    async def _worker_loop(self) -> None:
        while True:
            job = await self._queue.get()
            try:
                # Offload blocking SQLite/DLP I/O to worker thread so event loop never stalls.
                await asyncio.to_thread(self._consolidate_job_sync, job)
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "Background memory consolidation failed",
                    extra={
                        "session_id": job.session_id,
                        "category": job.category,
                        "error_type": type(exc).__name__,
                    },
                )
            finally:
                self._queue.task_done()

    async def drain(self, timeout_seconds: float = 5.0) -> None:
        """Wait for all queued background memory jobs to finish (used in tests/shutdown)."""
        await asyncio.wait_for(self._queue.join(), timeout=timeout_seconds)

    async def close(self) -> None:
        """Drain pending jobs and cleanly cancel the background worker task."""
        if not self._queue.empty():
            try:
                await self.drain(timeout_seconds=3.0)
            except asyncio.TimeoutError:
                pass
        if self._worker_task and not self._worker_task.done():
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass

    @property
    def processed_count(self) -> int:
        return self._processed_count


_DEFAULT_MANAGER: AsyncMemoryManager | None = None


def get_async_memory_manager() -> AsyncMemoryManager:
    """Return the singleton AsyncMemoryManager."""
    global _DEFAULT_MANAGER
    if _DEFAULT_MANAGER is None:
        _DEFAULT_MANAGER = AsyncMemoryManager()
    return _DEFAULT_MANAGER
