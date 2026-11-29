"""Strategic Model Routing for the Family Trip Planner multi-agent system.

Routes agent workloads to the most cost- and quality-appropriate Gemini model:
- ``ModelTier.FAST`` (``gemini-2.5-flash``): low-latency conversational intake,
  structured hotel/flight tool execution, conversation compaction summarization,
  and lightweight safety classification.
- ``ModelTier.REASONING`` (``gemini-2.5-pro``): multi-criteria family trip
  trade-off synthesis (review score vs. total family cost vs. kid-friendly
  amenities and flight layover constraints), abroad package optimization, and
  self-evaluation quality audits.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .settings import Settings, get_settings


class ModelTier(str, Enum):
    """Supported Gemini model tiers."""

    FAST = "fast"
    REASONING = "reasoning"


class TaskComplexity(str, Enum):
    """Semantic task categories routed across model tiers."""

    INTAKE_AND_ROUTING = "intake_and_routing"
    TOOL_DISCOVERY = "tool_discovery"
    HISTORY_COMPACTION = "history_compaction"
    GUARDRAIL_CLASSIFICATION = "guardrail_classification"
    MULTI_CRITERIA_RANKING = "multi_criteria_ranking"
    ABROAD_PACKAGE_SYNTHESIS = "abroad_package_synthesis"
    SELF_EVALUATION_CRITIQUE = "self_evaluation_critique"


@dataclass(frozen=True)
class ModelRouteDecision:
    """Auditable model selection record returned by ``ModelRouter``."""

    task: TaskComplexity
    tier: ModelTier
    model_name: str
    rationale: str


_TASK_TO_TIER: dict[TaskComplexity, tuple[ModelTier, str]] = {
    TaskComplexity.INTAKE_AND_ROUTING: (
        ModelTier.FAST,
        "Low-latency conversational slot-filling for family size, destination, and dates.",
    ),
    TaskComplexity.TOOL_DISCOVERY: (
        ModelTier.FAST,
        "High-throughput structured tool dispatch for parallel hotel and flight search.",
    ),
    TaskComplexity.HISTORY_COMPACTION: (
        ModelTier.FAST,
        "Cost-efficient sliding-window summarization for session compaction.",
    ),
    TaskComplexity.GUARDRAIL_CLASSIFICATION: (
        ModelTier.FAST,
        "Sub-second safety and policy compliance screening.",
    ),
    TaskComplexity.MULTI_CRITERIA_RANKING: (
        ModelTier.REASONING,
        "Deep reasoning over review scores, total family cost, and child-friendly trade-offs.",
    ),
    TaskComplexity.ABROAD_PACKAGE_SYNTHESIS: (
        ModelTier.REASONING,
        "Complex cross-domain synthesis aligning international flight schedules with hotel check-in/out.",
    ),
    TaskComplexity.SELF_EVALUATION_CRITIQUE: (
        ModelTier.REASONING,
        "High-precision policy, direct-link, and ranking quality verification.",
    ),
}


class ModelRouter:
    """Deterministic model routing policy across all agents and services."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def select_model(self, task: TaskComplexity) -> ModelRouteDecision:
        """Select the optimal Gemini model for a given agent task."""
        tier, rationale = _TASK_TO_TIER[task]
        model_name = (
            self._settings.reasoning_model_name
            if tier == ModelTier.REASONING
            else self._settings.fast_model_name
        )
        return ModelRouteDecision(
            task=task,
            tier=tier,
            model_name=model_name,
            rationale=rationale,
        )

    def select_for_trip_scope(
        self,
        *,
        is_abroad: bool,
        num_kids: int,
        multi_site_compare: bool = True,
    ) -> ModelRouteDecision:
        """Dynamic request-level router based on trip complexity signals.

        Abroad family trips or multi-child complex comparisons route to the
        Reasoning tier (Gemini Pro); simple local intake routes to Fast (Flash).
        """
        if is_abroad or (num_kids >= 3 and multi_site_compare):
            return self.select_model(TaskComplexity.ABROAD_PACKAGE_SYNTHESIS)
        return self.select_model(TaskComplexity.INTAKE_AND_ROUTING)
