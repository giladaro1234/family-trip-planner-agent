"""Multi-agent Family Trip Planner built with Google ADK.

Orchestration Topology
----------------------
family_trip_coordinator (LlmAgent, Gemini Flash - Intake, Routing & HITL Booking Lock)
├── local_trip_pipeline (SequentialAgent)
│   ├── local_hotel_discovery_agent (LlmAgent, Gemini Flash - Booking.com/Agoda/Hotels.com/Expedia)
│   ├── local_ranker_synthesizer_agent (LlmAgent, Gemini Pro - Review + Price Ranking & Direct Links)
│   └── local_itinerary_self_eval_critic (LlmAgent, Gemini Pro - Self-Evaluation Quality Guardrail)
└── abroad_trip_pipeline (SequentialAgent)
    ├── abroad_parallel_research (ParallelAgent)
    │   ├── abroad_hotel_discovery_agent (LlmAgent, Gemini Flash - Regional Multi-Site Hotels)
    │   └── abroad_flight_discovery_agent (LlmAgent, Gemini Flash - International Round-Trip Flights)
    ├── abroad_package_planner_agent (LlmAgent, Gemini Pro - Combined Hotel + Flight Packages)
    └── abroad_itinerary_self_eval_critic (LlmAgent, Gemini Pro - Self-Evaluation Quality Guardrail)

App-Level AgentOps Capabilities
-------------------------------
- ``EventsCompactionConfig`` + ``ContextCacheConfig`` (History compaction & caching)
- ``ResumabilityConfig(is_resumable=True)`` (Human-in-the-Loop ToolConfirmation pause/resume)
- ``SafetyAndPolicyGuardrailPlugin`` (Prompt-injection defense, Model Armor hook, URL allowlist, self-eval)
- ``ObservabilityAndMemoryPlugin`` (Structured JSON logging, Intent vs. Outcome capture, OpenTelemetry spans)
"""

from __future__ import annotations

from google.adk.agents import LlmAgent, ParallelAgent, SequentialAgent
from google.adk.apps import App, ResumabilityConfig
from google.adk.tools import FunctionTool

from .config.model_router import ModelRouter, TaskComplexity
from .config.settings import Settings, get_settings
from .memory.compaction import build_adk_compaction_config, build_context_cache_config
from .observability.structured_logging import configure_structured_logging
from .observability.tracing import configure_tracing
from .plugins.guardrails_plugin import SafetyAndPolicyGuardrailPlugin
from .plugins.observability_plugin import ObservabilityAndMemoryPlugin
from .prompts.constitutions import (
    ABROAD_PACKAGE_PLANNER_CONSTITUTION,
    COORDINATOR_CONSTITUTION,
    FLIGHT_DISCOVERY_CONSTITUTION,
    HOTEL_DISCOVERY_CONSTITUTION,
    LOCAL_RANKER_SYNTHESIZER_CONSTITUTION,
    SELF_EVAL_CRITIC_CONSTITUTION,
)
from .tools.trip_tools import (
    assemble_abroad_flight_and_hotel_packages,
    capture_family_trip_requirements,
    lock_family_trip_booking_plan,
    rank_hotels_by_reviews_and_price,
    recall_family_travel_preferences,
    search_international_family_flights,
    search_regional_family_hotels,
)


def _build_hotel_discovery_agent(name: str, model_name: str) -> LlmAgent:
    return LlmAgent(
        name=name,
        model=model_name,
        description=(
            "Searches Booking.com, Agoda, Hotels.com, and Expedia for family-friendly "
            "hotels matching adults, kids, region, and dates."
        ),
        instruction=HOTEL_DISCOVERY_CONSTITUTION,
        tools=[search_regional_family_hotels],
        output_key="hotel_discovery_summary",
    )


def _build_self_eval_critic_agent(name: str, model_name: str) -> LlmAgent:
    return LlmAgent(
        name=name,
        model=model_name,
        description=(
            "Self-evaluation quality guardrail verifying every hotel and flight includes "
            "verified direct https:// links, review+price ordering, and zero PII leakage."
        ),
        instruction=SELF_EVAL_CRITIC_CONSTITUTION,
        output_key="self_eval_verdict",
    )


def build_family_trip_app(settings: Settings | None = None) -> tuple[LlmAgent, App]:
    """Construct the complete multi-agent Family Trip Planner hierarchy and ADK App."""
    cfg = settings or get_settings()
    configure_structured_logging(cfg)
    configure_tracing(cfg)

    router = ModelRouter(cfg)
    fast_intake_model = router.select_model(TaskComplexity.INTAKE_AND_ROUTING).model_name
    fast_discovery_model = router.select_model(TaskComplexity.TOOL_DISCOVERY).model_name
    pro_ranking_model = router.select_model(TaskComplexity.MULTI_CRITERIA_RANKING).model_name
    pro_abroad_model = router.select_model(TaskComplexity.ABROAD_PACKAGE_SYNTHESIS).model_name
    pro_critic_model = router.select_model(TaskComplexity.SELF_EVALUATION_CRITIQUE).model_name

    # --- Local Trip Sequential Pipeline ---
    local_hotel_discovery = _build_hotel_discovery_agent(
        name="local_hotel_discovery_agent",
        model_name=fast_discovery_model,
    )
    local_ranker_synthesizer = LlmAgent(
        name="local_ranker_synthesizer_agent",
        model=pro_ranking_model,
        description=(
            "Arranges local regional hotel results from Booking.com, Agoda, Hotels.com, "
            "and Expedia by reviews and price with direct clickable links."
        ),
        instruction=LOCAL_RANKER_SYNTHESIZER_CONSTITUTION,
        tools=[rank_hotels_by_reviews_and_price],
        output_key="local_trip_recommendations",
    )
    local_critic = _build_self_eval_critic_agent(
        name="local_itinerary_self_eval_critic",
        model_name=pro_critic_model,
    )
    local_trip_pipeline = SequentialAgent(
        name="local_trip_pipeline",
        description=(
            "End-to-end sequential workflow for LOCAL (domestic) family trips: "
            "multi-site regional hotel search -> review & price ranking -> self-evaluation."
        ),
        sub_agents=[local_hotel_discovery, local_ranker_synthesizer, local_critic],
    )

    # --- Abroad Trip Parallel Research + Sequential Synthesis Pipeline ---
    abroad_hotel_discovery = _build_hotel_discovery_agent(
        name="abroad_hotel_discovery_agent",
        model_name=fast_discovery_model,
    )
    abroad_flight_discovery = LlmAgent(
        name="abroad_flight_discovery_agent",
        model=fast_discovery_model,
        description=(
            "Searches international round-trip family flights with child fare pricing "
            "and direct booking links."
        ),
        instruction=FLIGHT_DISCOVERY_CONSTITUTION,
        tools=[search_international_family_flights],
        output_key="flight_discovery_summary",
    )
    abroad_parallel_research = ParallelAgent(
        name="abroad_parallel_research",
        description=(
            "Executes regional multi-site hotel search and international round-trip "
            "flight search concurrently for abroad family trips."
        ),
        sub_agents=[abroad_hotel_discovery, abroad_flight_discovery],
    )
    abroad_package_planner = LlmAgent(
        name="abroad_package_planner_agent",
        model=pro_abroad_model,
        description=(
            "Combines ranked hotels and round-trip international flights into curated "
            "family trip packages with direct links for both hotel and flight."
        ),
        instruction=ABROAD_PACKAGE_PLANNER_CONSTITUTION,
        tools=[
            assemble_abroad_flight_and_hotel_packages,
            rank_hotels_by_reviews_and_price,
        ],
        output_key="abroad_trip_recommendations",
    )
    abroad_critic = _build_self_eval_critic_agent(
        name="abroad_itinerary_self_eval_critic",
        model_name=pro_critic_model,
    )
    abroad_trip_pipeline = SequentialAgent(
        name="abroad_trip_pipeline",
        description=(
            "End-to-end workflow for ABROAD (international) family trips: parallel hotel "
            "and flight discovery -> combined package synthesis -> self-evaluation."
        ),
        sub_agents=[abroad_parallel_research, abroad_package_planner, abroad_critic],
    )

    # High-stakes action explicitly wrapped with ADK Human-in-the-Loop confirmation
    hitl_booking_tool = FunctionTool(
        lock_family_trip_booking_plan,
        require_confirmation=True,
    )

    coordinator = LlmAgent(
        name="family_trip_coordinator",
        model=fast_intake_model,
        description=(
            "Root coordinator that welcomes families, gathers adults/kids counts, "
            "local vs. abroad choice, region, and dates, routes to local or abroad "
            "pipelines, and gates final booking locks behind human confirmation."
        ),
        instruction=COORDINATOR_CONSTITUTION,
        tools=[
            recall_family_travel_preferences,
            capture_family_trip_requirements,
            rank_hotels_by_reviews_and_price,
            hitl_booking_tool,
        ],
        sub_agents=[local_trip_pipeline, abroad_trip_pipeline],
    )

    adk_app = App(
        name=cfg.app_name,
        root_agent=coordinator,
        plugins=[
            SafetyAndPolicyGuardrailPlugin(settings=cfg),
            ObservabilityAndMemoryPlugin(),
        ],
        events_compaction_config=build_adk_compaction_config(cfg),
        context_cache_config=build_context_cache_config(cfg),
        resumability_config=ResumabilityConfig(is_resumable=True),
    )
    return coordinator, adk_app


root_agent, app = build_family_trip_app()
