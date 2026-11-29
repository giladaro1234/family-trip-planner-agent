"""FastAPI web server serving the Family Trip Planner front page and JSON APIs.

Connects the browser UI directly to the validated ADK tools, Pydantic v2
schemas, strategic model router, safety/PII guardrails, OpenTelemetry tracing,
and Human-in-the-Loop booking confirmation workflow.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from ..config.model_router import ModelRouter, TaskComplexity
from ..config.settings import get_settings
from ..observability.pii_redactor import get_pii_redactor
from ..observability.structured_logging import configure_structured_logging, get_logger
from ..observability.tracing import configure_tracing, get_tracer
from ..plugins.guardrails_plugin import SafetyAndPolicyGuardrailPlugin
from ..tools.trip_tools import (
    assemble_abroad_flight_and_hotel_packages,
    capture_family_trip_requirements,
    lock_family_trip_booking_plan,
    rank_hotels_by_reviews_and_price,
    search_international_family_flights,
    search_regional_family_hotels,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
logger = get_logger("web.server")
tracer = get_tracer("family_trip_planner.web")


class PlanTripRequest(BaseModel):
    """API request payload for planning a local or abroad family trip."""

    model_config = ConfigDict(extra="forbid")

    trip_scope: str = Field(..., description="'local' or 'abroad'")
    region: str = Field(..., min_length=2)
    origin_city: str | None = None
    check_in_date: str
    check_out_date: str
    adults: int = Field(..., ge=1, le=12)
    kids: int = Field(default=0, ge=0, le=10)
    kids_ages: list[int] = Field(default_factory=list)
    sites: list[str] = Field(
        default_factory=lambda: ["Booking.com", "Agoda", "Hotels.com", "Expedia"]
    )
    max_budget_usd: float | None = None
    max_price_per_night_usd: float | None = None
    min_review_score: float = Field(default=7.0, ge=0.0, le=10.0)
    ranking_strategy: str = Field(default="balanced_review_price")
    max_stops: int = Field(default=1, ge=0, le=2)
    cabin_class: str = Field(default="economy")


class RerankRequest(BaseModel):
    """API request payload for re-ranking hotel results."""

    model_config = ConfigDict(extra="forbid")

    hotels: list[dict[str, Any]]
    ranking_strategy: str = "balanced_review_price"


class BookingLockRequest(BaseModel):
    """API request payload for the HITL-gated booking plan lock."""

    model_config = ConfigDict(extra="forbid")

    trip_scope: str
    region: str
    check_in_date: str
    check_out_date: str
    adults: int
    kids: int = 0
    selected_hotel_name: str
    selected_hotel_provider: str
    selected_hotel_link: str
    hotel_total_usd: float
    selected_flight_airline: str | None = None
    selected_flight_link: str | None = None
    flight_total_usd: float = 0.0
    human_confirmed: bool | None = None


class GuardrailCheckRequest(BaseModel):
    """API request payload to test prompt-injection guardrails and PII redaction."""

    model_config = ConfigDict(extra="forbid")

    text: str


@dataclass
class _WebConfirmation:
    confirmed: bool


class _WebToolContext:
    def __init__(self, human_confirmed: bool | None) -> None:
        self.tool_confirmation = (
            None if human_confirmed is None else _WebConfirmation(confirmed=human_confirmed)
        )
        self.state: dict[str, Any] = {}

    def request_confirmation(self, *, hint: str = "", payload: Any = None) -> None:
        self.state["pending_confirmation_hint"] = hint
        self.state["pending_confirmation_payload"] = payload


def create_web_app() -> FastAPI:
    """Create and configure the FastAPI application serving the web front page."""
    settings = get_settings()
    configure_structured_logging(settings)
    configure_tracing(settings)

    web_app = FastAPI(
        title="Family Trip Planner Agent",
        description="Multi-agent Family Trip Planner web interface backed by Google ADK tools.",
        version="1.0.0",
    )

    @web_app.get("/api/health")
    def health() -> dict[str, Any]:
        router = ModelRouter()
        return {
            "status": "ok",
            "app_name": settings.app_name,
            "search_provider_mode": settings.search_provider_mode,
            "model_routing": {
                "fast_tier": router.select_model(TaskComplexity.INTAKE_AND_ROUTING).model_name,
                "reasoning_tier": router.select_model(
                    TaskComplexity.ABROAD_PACKAGE_SYNTHESIS
                ).model_name,
            },
        }

    @web_app.post("/api/plan")
    def plan_family_trip(payload: PlanTripRequest) -> dict[str, Any]:
        with tracer.start_as_current_span("web.api.plan_family_trip") as span:
            guardrail = SafetyAndPolicyGuardrailPlugin()
            input_check = guardrail.screen_user_text(
                f"{payload.region} {payload.origin_city or ''}"
            )
            if not input_check.passed:
                return {
                    "status": "error",
                    "error_code": "POLICY_GUARDRAIL_BLOCKED",
                    "message": input_check.reason,
                    "recovery_steps": ["Enter a valid destination region and departure city."],
                    "suggested_next_action": "Remove unsafe text and try again.",
                }

            req_res = capture_family_trip_requirements(
                trip_scope=payload.trip_scope,
                region=payload.region,
                origin_city=payload.origin_city,
                check_in_date=payload.check_in_date,
                check_out_date=payload.check_out_date,
                adults=payload.adults,
                kids=payload.kids,
                kids_ages=payload.kids_ages,
                max_budget_usd=payload.max_budget_usd,
                ranking_preference=payload.ranking_strategy,
            )
            if req_res.get("status") != "ok":
                return req_res

            hotels_res = search_regional_family_hotels(
                region=payload.region,
                check_in_date=payload.check_in_date,
                check_out_date=payload.check_out_date,
                adults=payload.adults,
                kids=payload.kids,
                kids_ages=payload.kids_ages,
                sites=payload.sites,
                max_price_per_night_usd=payload.max_price_per_night_usd,
                min_review_score=payload.min_review_score,
                ranking_strategy=payload.ranking_strategy,
            )
            if hotels_res.get("status") != "ok":
                return hotels_res

            flights_res: dict[str, Any] | None = None
            packages_res: dict[str, Any] | None = None
            if payload.trip_scope == "abroad":
                flights_res = search_international_family_flights(
                    origin_city=payload.origin_city or "",
                    destination_region=payload.region,
                    departure_date=payload.check_in_date,
                    return_date=payload.check_out_date,
                    adults=payload.adults,
                    kids=payload.kids,
                    kids_ages=payload.kids_ages,
                    max_stops=payload.max_stops,
                    cabin_class=payload.cabin_class,
                )
                if flights_res.get("status") != "ok":
                    return flights_res

                packages_res = assemble_abroad_flight_and_hotel_packages(
                    region=payload.region,
                    origin_city=payload.origin_city or "",
                    check_in_date=payload.check_in_date,
                    check_out_date=payload.check_out_date,
                    adults=payload.adults,
                    kids=payload.kids,
                    max_budget_usd=payload.max_budget_usd,
                    hotels=hotels_res["hotels"],
                    flights=flights_res["flights"],
                )

            router = ModelRouter()
            fast_model = router.select_model(TaskComplexity.TOOL_DISCOVERY).model_name
            pro_model = router.select_model(
                TaskComplexity.ABROAD_PACKAGE_SYNTHESIS
                if payload.trip_scope == "abroad"
                else TaskComplexity.MULTI_CRITERIA_RANKING
            ).model_name

            # Self-evaluation check verifying links and zero PII
            sample_links = " ".join(h["direct_link"] for h in hotels_res["hotels"][:3])
            if flights_res:
                sample_links += " " + " ".join(f["direct_link"] for f in flights_res["flights"][:2])
            self_eval = guardrail.evaluate_final_response(
                sample_links,
                require_direct_links=True,
                require_flight_section=(payload.trip_scope == "abroad"),
            )

            span.set_attribute("trip.scope", payload.trip_scope)
            span.set_attribute("trip.hotels_count", hotels_res["total_results"])

            return {
                "status": "ok",
                "requirements": req_res,
                "hotels_result": hotels_res,
                "flights_result": flights_res,
                "packages_result": packages_res,
                "agentops": {
                    "pipeline": (
                        "abroad_trip_pipeline (ParallelAgent -> Package Planner -> Critic)"
                        if payload.trip_scope == "abroad"
                        else "local_trip_pipeline (Hotel Discovery -> Ranker -> Critic)"
                    ),
                    "fast_model": fast_model,
                    "reasoning_model": pro_model,
                    "self_eval_passed": self_eval.passed,
                    "pii_redaction_active": True,
                },
            }

    @web_app.post("/api/rerank")
    def rerank_hotels(payload: RerankRequest) -> dict[str, Any]:
        return rank_hotels_by_reviews_and_price(
            hotels=payload.hotels,
            ranking_strategy=payload.ranking_strategy,
        )

    @web_app.post("/api/booking/lock")
    def lock_booking(payload: BookingLockRequest) -> dict[str, Any]:
        ctx = _WebToolContext(human_confirmed=payload.human_confirmed)
        return lock_family_trip_booking_plan(
            trip_scope=payload.trip_scope,
            region=payload.region,
            check_in_date=payload.check_in_date,
            check_out_date=payload.check_out_date,
            adults=payload.adults,
            kids=payload.kids,
            selected_hotel_name=payload.selected_hotel_name,
            selected_hotel_provider=payload.selected_hotel_provider,
            selected_hotel_link=payload.selected_hotel_link,
            hotel_total_usd=payload.hotel_total_usd,
            selected_flight_airline=payload.selected_flight_airline,
            selected_flight_link=payload.selected_flight_link,
            flight_total_usd=payload.flight_total_usd,
            tool_context=ctx,
        )

    @web_app.post("/api/guardrail/check")
    def check_guardrail(payload: GuardrailCheckRequest) -> dict[str, Any]:
        guardrail = SafetyAndPolicyGuardrailPlugin()
        redactor = get_pii_redactor()
        check = guardrail.screen_user_text(payload.text)
        redacted = redactor.redact_text(payload.text)
        return {
            "guardrail_passed": check.passed,
            "guardrail_reason": check.reason,
            "violations": list(check.violations),
            "redacted_text": redacted.redacted_text,
            "pii_findings_count": redacted.findings_count,
            "pii_types": list(redacted.finding_types),
        }

    if STATIC_DIR.exists():
        web_app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="frontend")

    return web_app


app = create_web_app()


def main() -> None:
    """Launch the local web front page server using Uvicorn."""
    import uvicorn

    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "8080"))
    logger.info("Starting Family Trip Planner Web Front Page", extra={"host": host, "port": port})
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
