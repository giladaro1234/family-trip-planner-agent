"""History compaction and context caching configuration for ADK Apps.

Implements two complementary context-bloat safeguards:
1. Native ADK ``EventsCompactionConfig`` (dual sliding-window AND token-threshold
   triggers) powered by ``LlmEventSummarizer`` routed to the Fast Gemini tier,
   paired with ``ContextCacheConfig`` on the ADK ``App``.
2. A deterministic token-budget sliding-window ``ConversationCompactor`` utility
   used for offline testing and fallback truncation of oversized tool payloads.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..config.model_router import ModelRouter, TaskComplexity
from ..config.settings import Settings, get_settings

COMPACTION_PROMPT_TEMPLATE = (
    "You are compacting a Family Trip Planner conversation history. "
    "Preserve EVERY confirmed family detail: number of adults, number of kids, kids' ages, "
    "local vs abroad choice, origin city, destination region, check-in/check-out dates, "
    "budget cap, preferred hotel sites, and any selected hotel/flight direct links. "
    "Drop verbose intermediate search tables that have already been ranked. "
    "State the user's language at the top and list exact tool names called.\n\n"
    "{conversation_history}"
)


def build_adk_compaction_config(settings: Settings | None = None):
    """Build ADK's native ``EventsCompactionConfig`` with ``LlmEventSummarizer``."""
    from google.adk.apps.app import EventsCompactionConfig
    from google.adk.apps.llm_event_summarizer import LlmEventSummarizer
    from google.adk.models.google_llm import Gemini

    cfg = settings or get_settings()
    router = ModelRouter(cfg)
    fast_route = router.select_model(TaskComplexity.HISTORY_COMPACTION)

    summarizer = LlmEventSummarizer(
        llm=Gemini(model=fast_route.model_name),
        prompt_template=COMPACTION_PROMPT_TEMPLATE,
    )
    return EventsCompactionConfig(
        summarizer=summarizer,
        compaction_interval=cfg.compaction_interval,
        overlap_size=cfg.compaction_overlap_size,
        token_threshold=cfg.compaction_token_threshold,
        event_retention_size=cfg.compaction_event_retention_size,
    )


def build_context_cache_config(settings: Settings | None = None):
    """Build ADK's native ``ContextCacheConfig`` for Gemini prompt prefix caching."""
    from google.adk.agents.context_cache_config import ContextCacheConfig

    cfg = settings or get_settings()
    return ContextCacheConfig(
        cache_intervals=10,
        ttl_seconds=cfg.context_cache_ttl_seconds,
        min_tokens=2048,
    )


@dataclass(frozen=True)
class CompactionReport:
    """Result returned by ``ConversationCompactor.compact_messages``."""

    compacted_messages: list[dict[str, str]]
    was_compacted: bool
    original_token_estimate: int
    compacted_token_estimate: int
    summarized_count: int


class ConversationCompactor:
    """Token-aware sliding-window conversation compactor for deterministic testing."""

    def __init__(self, *, max_tokens: int = 1200, keep_recent: int = 4) -> None:
        self._max_tokens = max_tokens
        self._keep_recent = keep_recent

    @staticmethod
    def estimate_tokens(text: str) -> int:
        """Fast ~4 chars/token approximation."""
        return max(1, (len(text) + 3) // 4)

    def compact_messages(self, messages: list[dict[str, str]]) -> CompactionReport:
        """Compact older messages into a structured summary when token budget is exceeded."""
        orig_tokens = sum(self.estimate_tokens(m.get("content", "")) for m in messages)
        if orig_tokens <= self._max_tokens or len(messages) <= self._keep_recent:
            return CompactionReport(
                compacted_messages=list(messages),
                was_compacted=False,
                original_token_estimate=orig_tokens,
                compacted_token_estimate=orig_tokens,
                summarized_count=0,
            )

        older = messages[: -self._keep_recent]
        recent = messages[-self._keep_recent :]

        bullet_lines = [
            f"- [{m.get('role', 'user')}] {m.get('content', '')[:120].strip()}"
            for m in older
        ]
        summary_message = {
            "role": "system",
            "content": (
                f"Compacted summary of {len(older)} earlier turns:\n"
                + "\n".join(bullet_lines)
            ),
        }
        compacted = [summary_message, *recent]
        new_tokens = sum(self.estimate_tokens(m.get("content", "")) for m in compacted)
        return CompactionReport(
            compacted_messages=compacted,
            was_compacted=True,
            original_token_estimate=orig_tokens,
            compacted_token_estimate=new_tokens,
            summarized_count=len(older),
        )
