"""ADK tool functions for family trip planning (local hotels & abroad hotels + flights).

All tools follow AgentOps Tool & Interface Design standards:
- Highly descriptive, domain-specific function names.
- Comprehensive Google-style docstrings describing purpose, arguments, constraints, and returns.
- Strict Pydantic v2 input/output JSON schemas (``extra="forbid"``).
- Guided error handling returning actionable recovery instructions to the LLM.
- Explicit Human-in-the-Loop (HITL) confirmation hook on high-stakes booking actions.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from pydantic import ValidationError

from ..memory.async_memory_manager import get_async_memory_manager
from ..memory.persistent_memory import get_memory_store
from ..observability.structured_logging import get_logger
from ..observability.tracing import get_tracer
from ..schemas.models import (
    AbroadTripPackagesOutput,
    BookingPlanInput,
    BookingPlanOutput,
    FlightOffer,
    FlightSearchInput,
    FlightSearchOutput,
    HotelOffer,
    HotelSearchInput,
    HotelSearchOutput,
    RankedHotelsOutput,
    ToolErrorResponse,
    TripRequirementsInput,
    TripRequirementsOutput,
)
from .providers import TravelSearchProvider
from .ranking import build_abroad_trip_packages, rank_flights, score_and_rank_hotels

logger = get_logger("tools.trip_tools")
tracer = get_tracer("family_trip_planner.tools")


def _validation_error_response(
    *,
    error_code: str,
    exc: ValidationError,
    recovery_steps: list[str],
    suggested_next_action: str,
) -> dict[str, Any]:
    """Convert a Pydantic ValidationError into a guided ToolErrorResponse dict."""
    field_errors = "; ".join(
        f"{'.'.join(str(loc) for loc in err['loc']) or 'input'}: {err['msg']}"
        for err in exc.errors()
    )
    return ToolErrorResponse(
        error_code=error_code,
        message=f"Input validation failed: {field_errors}",
        recovery_steps=recovery_steps,
        suggested_next_action=suggested_next_action,
    ).model_dump()


def _extract_user_and_session(tool_context: Any | None) -> tuple[str, str]:
    """Safely extract user_id and session_id from ADK ToolContext when available."""
    if tool_context is None:
        return "anonymous_family", "local_session"
    inv = getattr(tool_context, "_invocation_context", None)
    session = getattr(inv, "session", None) if inv is not None else None
    user_id = getattr(session, "user_id", None) or "anonymous_family"
    session_id = getattr(session, "id", None) or "local_session"
    return str(user_id), str(session_id)


def recall_family_travel_preferences(
    query: str = "family preferences",
    limit: int = 5,
    tool_context: Any | None = None,
) -> dict[str, Any]:
    """Retrieve persisted past family travel preferences from long-term memory.

    Call this tool at the start of a planning conversation to check whether this
    family has previously saved their typical number of adults and kids, kids'
    ages, preferred hotel booking sites, or preferred departure airport.

    Args:
        query: Natural-language search query describing what preferences to recall
            (e.g., ``"kids ages and favorite booking sites"`` or ``"abroad flights"``).
        limit: Maximum number of relevant memory entries to return (1 to 10).
        tool_context: Injected by Google ADK to identify the active user session.

    Returns:
        A dictionary with ``status="ok"``, ``memories`` (list of PII-redacted
        memory summaries and structured facts), and ``total_found``. On invalid
        input, returns a guided ``ToolErrorResponse``.
    """
    if not (1 <= limit <= 10):
        return ToolErrorResponse(
            error_code="INVALID_MEMORY_LIMIT",
            message=f"Requested memory limit {limit} is outside the allowed range [1, 10].",
            recovery_steps=[
                "Retry recall_family_travel_preferences with limit between 1 and 10 (e.g., limit=5)."
            ],
            suggested_next_action="Call recall_family_travel_preferences(query='family preferences', limit=5).",
        ).model_dump()

    user_id, _ = _extract_user_and_session(tool_context)
    with tracer.start_as_current_span("tool.recall_family_travel_preferences") as span:
        span.set_attribute("memory.query_length", len(query))
        store = get_memory_store()
        records = store.search_memories(user_id=user_id, query=query, limit=limit)
        return {
            "status": "ok",
            "user_id": user_id,
            "total_found": len(records),
            "memories": [
                {
                    "memory_id": r.memory_id,
                    "category": r.category,
                    "summary": r.summary,
                    "structured_facts": r.structured_facts,
                    "relevance_score": r.relevance_score,
                    "created_at": r.created_at,
                }
                for r in records
            ],
        }


def capture_family_trip_requirements(
    trip_scope: str,
    region: str,
    check_in_date: str,
    check_out_date: str,
    adults: int,
    kids: int = 0,
    kids_ages: list[int] | None = None,
    origin_city: str | None = None,
    max_budget_usd: float | None = None,
    ranking_preference: str = "balanced_review_price",
    tool_context: Any | None = None,
) -> dict[str, Any]:
    """Validate and save all family trip requirements to session state before searching.

    Call this tool as soon as the family has provided their participant count
    (adults and kids), whether the trip is ``local`` or ``abroad``, destination
    region, dates, and (for abroad trips) departure city/airport. Also queues an
    asynchronous background memory consolidation job to remember non-sensitive
    family travel preferences for future sessions.

    Args:
        trip_scope: Trip type; must be ``"local"`` (domestic) or ``"abroad"`` (international).
        region: Target destination region or city (e.g., ``"Galilee"``, ``"Eilat"``,
            ``"Lake Tahoe"``, ``"Rome, Italy"``, ``"Athens, Greece"``).
        check_in_date: Trip start / hotel check-in date in ISO ``YYYY-MM-DD`` format.
        check_out_date: Trip end / hotel check-out date in ISO ``YYYY-MM-DD`` format
            (must be strictly after ``check_in_date``).
        adults: Number of adult travelers (integer between 1 and 12).
        kids: Number of children traveling (integer between 0 and 10). Defaults to 0.
        kids_ages: Optional list of integer ages (0-17) matching ``kids`` length.
        origin_city: Departure city or 3-letter IATA airport code (REQUIRED when
            ``trip_scope="abroad"``, e.g., ``"TLV"``, ``"Tel Aviv"``, ``"JFK"``).
        max_budget_usd: Optional total trip budget ceiling in USD.
        ranking_preference: Sorting priority for hotels: ``"balanced_review_price"``
            (default), ``"highest_reviews"``, or ``"lowest_price"``.
        tool_context: Injected by Google ADK to persist validated trip state.

    Returns:
        Validated ``TripRequirementsOutput`` dict including ``nights`` and
        ``requires_flight_search``, or a guided ``ToolErrorResponse`` explaining
        exactly which missing or invalid field to clarify with the family.
    """
    with tracer.start_as_current_span("tool.capture_family_trip_requirements") as span:
        try:
            validated = TripRequirementsInput(
                trip_scope=trip_scope,  # type: ignore[arg-type]
                region=region,
                check_in_date=check_in_date,
                check_out_date=check_out_date,
                adults=adults,
                kids=kids,
                kids_ages=kids_ages or [],
                origin_city=origin_city,
                max_budget_usd=max_budget_usd,
                ranking_preference=ranking_preference,  # type: ignore[arg-type]
            )
        except ValidationError as exc:
            recovery = [
                "Verify check_in_date and check_out_date use YYYY-MM-DD with check_out_date after check_in_date.",
                "Verify adults >= 1, kids >= 0, and if kids_ages is supplied its length equals kids.",
                "If trip_scope is 'abroad', ensure origin_city (departure city or IATA airport code) is provided.",
            ]
            return _validation_error_response(
                error_code="INVALID_TRIP_REQUIREMENTS",
                exc=exc,
                recovery_steps=recovery,
                suggested_next_action="Ask the family to confirm the missing or invalid trip field(s) before retrying.",
            )

        output = TripRequirementsOutput(
            trip_scope=validated.trip_scope,
            region=validated.region,
            origin_city=validated.origin_city,
            check_in_date=validated.check_in_date,
            check_out_date=validated.check_out_date,
            nights=validated.nights,
            adults=validated.adults,
            kids=validated.kids,
            kids_ages=validated.kids_ages,
            total_travelers=validated.adults + validated.kids,
            max_budget_usd=validated.max_budget_usd,
            ranking_preference=validated.ranking_preference,
            requires_flight_search=(validated.trip_scope == "abroad"),
        )
        result_dict = output.model_dump()

        span.set_attribute("trip.scope", validated.trip_scope)
        span.set_attribute("trip.region", validated.region)
        span.set_attribute("trip.adults", validated.adults)
        span.set_attribute("trip.kids", validated.kids)

        if tool_context is not None and hasattr(tool_context, "state"):
            tool_context.state["trip_requirements"] = result_dict

        # Non-blocking async background memory consolidation (never blocks UI turn)
        user_id, session_id = _extract_user_and_session(tool_context)
        get_async_memory_manager().enqueue_consolidation(
            user_id=user_id,
            session_id=session_id,
            category="family_trip_profile",
            raw_summary=(
                f"Family of {validated.adults} adults and {validated.kids} kids planning a "
                f"{validated.trip_scope} trip to {validated.region} "
                f"({validated.check_in_date} to {validated.check_out_date})."
            ),
            facts={
                "adults": validated.adults,
                "kids": validated.kids,
                "kids_ages": validated.kids_ages,
                "trip_scope": validated.trip_scope,
                "region": validated.region,
                "origin_city": validated.origin_city,
                "ranking_preference": validated.ranking_preference,
            },
        )
        return result_dict


def search_regional_family_hotels(
    region: str,
    check_in_date: str,
    check_out_date: str,
    adults: int,
    kids: int = 0,
    kids_ages: list[int] | None = None,
    sites: list[str] | None = None,
    max_price_per_night_usd: float | None = None,
    min_review_score: float = 7.0,
    ranking_strategy: str = "balanced_review_price",
    tool_context: Any | None = None,
) -> dict[str, Any]:
    """Search multiple hotel booking sites in a region and rank results by reviews and price.

    Queries Booking.com, Agoda, Hotels.com, and Expedia for family-suitable rooms
    matching the exact number of adults and children, scores and ranks results by
    guest reviews and price, and attaches a verified direct ``https://`` booking
    link to every single hotel result.

    Args:
        region: Target destination region or city (e.g., ``"Galilee"``, ``"Eilat"``,
            ``"Rome, Italy"``).
        check_in_date: Check-in date in ISO format ``YYYY-MM-DD``.
        check_out_date: Check-out date in ISO format ``YYYY-MM-DD``.
        adults: Number of adult guests (1-12).
        kids: Number of child guests (0-10). Defaults to 0.
        kids_ages: Optional ages of each child (0-17) for Booking.com/Agoda/Expedia links.
        sites: Optional subset of sites to search from
            ``["Booking.com", "Agoda", "Hotels.com", "Expedia"]``. Defaults to all four.
        max_price_per_night_usd: Optional maximum nightly rate filter in USD.
        min_review_score: Minimum guest rating (0.0 to 10.0). Defaults to 7.0.
        ranking_strategy: Sorting order: ``"balanced_review_price"`` (default),
            ``"highest_reviews"``, or ``"lowest_price"``.
        tool_context: Injected by Google ADK to cache search output in session state.

    Returns:
        A ``HotelSearchOutput`` dict containing ``hotels`` sorted according to
        ``ranking_strategy``, where every item has ``review_score``,
        ``price_per_night_usd``, ``total_stay_price_usd``, ``provider_site``,
        ``composite_rank_score``, and a verified ``direct_link``. On invalid
        filters or empty matches, returns a guided ``ToolErrorResponse``.
    """
    with tracer.start_as_current_span("tool.search_regional_family_hotels") as span:
        try:
            validated = HotelSearchInput(
                region=region,
                check_in_date=check_in_date,
                check_out_date=check_out_date,
                adults=adults,
                kids=kids,
                kids_ages=kids_ages or [],
                sites=sites or ["Booking.com", "Agoda", "Hotels.com", "Expedia"],  # type: ignore[arg-type]
                max_price_per_night_usd=max_price_per_night_usd,
                min_review_score=min_review_score,
                ranking_strategy=ranking_strategy,  # type: ignore[arg-type]
            )
        except ValidationError as exc:
            return _validation_error_response(
                error_code="INVALID_HOTEL_SEARCH_ARGS",
                exc=exc,
                recovery_steps=[
                    "Check that check_out_date is strictly after check_in_date (YYYY-MM-DD).",
                    "Ensure sites only include 'Booking.com', 'Agoda', 'Hotels.com', or 'Expedia'.",
                    "Ensure min_review_score is between 0.0 and 10.0 and max_price_per_night_usd > 0.",
                ],
                suggested_next_action="Correct the invalid hotel search parameter and call search_regional_family_hotels again.",
            )

        provider = TravelSearchProvider()
        raw_offers, data_source = provider.search_hotels(validated)
        if not raw_offers:
            return ToolErrorResponse(
                error_code="NO_HOTELS_MATCHED_FILTERS",
                message=(
                    f"No family hotels in '{validated.region}' matched "
                    f"min_review_score={validated.min_review_score} and "
                    f"max_price_per_night_usd={validated.max_price_per_night_usd}."
                ),
                recovery_steps=[
                    "Relax max_price_per_night_usd by 20-30% or remove the nightly cap.",
                    "Lower min_review_score to 7.0 or include all four booking sites (Booking.com, Agoda, Hotels.com, Expedia).",
                ],
                suggested_next_action="Retry search_regional_family_hotels with broader price/review filters and inform the family.",
            ).model_dump()

        ranked = score_and_rank_hotels(raw_offers, strategy=validated.ranking_strategy)
        nights = (
            date.fromisoformat(validated.check_out_date)
            - date.fromisoformat(validated.check_in_date)
        ).days

        output = HotelSearchOutput(
            data_source=data_source,  # type: ignore[arg-type]
            region=validated.region,
            check_in_date=validated.check_in_date,
            check_out_date=validated.check_out_date,
            nights=nights,
            adults=validated.adults,
            kids=validated.kids,
            sites_searched=list(validated.sites),
            ranking_strategy=validated.ranking_strategy,
            total_results=len(ranked),
            hotels=ranked,
        )
        result_dict = output.model_dump()

        span.set_attribute("hotel.region", validated.region)
        span.set_attribute("hotel.data_source", data_source)
        span.set_attribute("hotel.results_count", len(ranked))

        if tool_context is not None and hasattr(tool_context, "state"):
            tool_context.state["hotel_search_results"] = result_dict
        return result_dict


def rank_hotels_by_reviews_and_price(
    hotels: list[dict[str, Any]],
    ranking_strategy: str = "balanced_review_price",
) -> dict[str, Any]:
    """Re-rank a list of hotel offers according to guest reviews and price.

    Use this tool when the family asks to re-sort previously fetched hotels by
    a different criterion (for example, switching from balanced review+price to
    lowest price first or highest guest reviews first) without re-querying APIs.

    Args:
        hotels: List of hotel offer dictionaries matching the ``HotelOffer`` schema.
        ranking_strategy: Desired sorting criterion: ``"balanced_review_price"``,
            ``"highest_reviews"``, or ``"lowest_price"``.

    Returns:
        A ``RankedHotelsOutput`` dict with re-scored and re-ordered hotels, or a
        guided ``ToolErrorResponse`` if any hotel payload is malformed.
    """
    if ranking_strategy not in ("balanced_review_price", "highest_reviews", "lowest_price"):
        return ToolErrorResponse(
            error_code="INVALID_RANKING_STRATEGY",
            message=f"Unsupported ranking_strategy '{ranking_strategy}'.",
            recovery_steps=[
                "Choose one of: 'balanced_review_price', 'highest_reviews', or 'lowest_price'."
            ],
            suggested_next_action="Re-call rank_hotels_by_reviews_and_price with a valid strategy.",
        ).model_dump()

    if not hotels:
        return ToolErrorResponse(
            error_code="EMPTY_HOTEL_LIST",
            message="Cannot rank an empty list of hotels.",
            recovery_steps=[
                "Call search_regional_family_hotels first to retrieve regional hotel offers."
            ],
            suggested_next_action="Run search_regional_family_hotels before ranking.",
        ).model_dump()

    try:
        parsed_hotels = [HotelOffer.model_validate(item) for item in hotels]
    except ValidationError as exc:
        return _validation_error_response(
            error_code="INVALID_HOTEL_OFFER_SCHEMA",
            exc=exc,
            recovery_steps=[
                "Pass hotel offer objects directly from search_regional_family_hotels without dropping direct_link or price fields."
            ],
            suggested_next_action="Re-run search_regional_family_hotels or supply valid HotelOffer items.",
        )

    ranked = score_and_rank_hotels(parsed_hotels, strategy=ranking_strategy)  # type: ignore[arg-type]
    return RankedHotelsOutput(
        ranking_strategy=ranking_strategy,  # type: ignore[arg-type]
        total_ranked=len(ranked),
        hotels=ranked,
    ).model_dump()


def search_international_family_flights(
    origin_city: str,
    destination_region: str,
    departure_date: str,
    return_date: str,
    adults: int,
    kids: int = 0,
    kids_ages: list[int] | None = None,
    max_stops: int = 1,
    cabin_class: str = "economy",
    tool_context: Any | None = None,
) -> dict[str, Any]:
    """Search round-trip international family flights with direct booking links.

    ONLY call this tool when the family is traveling **abroad**. Searches
    round-trip flights for all adults and children (applying child/infant fare
    discounts), ranks flights by total family price and fewest stops, and attaches
    a verified direct link (Google Flights, Skyscanner, or Kayak) to every option.

    Args:
        origin_city: Departure city name or 3-letter IATA airport code (e.g., ``"TLV"``,
            ``"Tel Aviv"``, ``"New York"``, ``"JFK"``).
        destination_region: International destination city, region, or IATA code
            (e.g., ``"Rome, Italy"``, ``"Athens"``, ``"Tokyo"``).
        departure_date: Outbound flight date in ISO format ``YYYY-MM-DD``.
        return_date: Return flight date in ISO format ``YYYY-MM-DD`` (must be after
            ``departure_date``).
        adults: Number of adult passengers (1-12).
        kids: Number of child passengers (0-10). Defaults to 0.
        kids_ages: Optional ages of each child (0-17) for infant/child fare rules.
        max_stops: Maximum layovers per direction (0 for nonstop, 1 or 2). Defaults to 1.
        cabin_class: Cabin tier: ``"economy"`` (default), ``"premium_economy"``, or ``"business"``.
        tool_context: Injected by Google ADK to cache flight results in session state.

    Returns:
        A ``FlightSearchOutput`` dict with ranked ``flights`` and direct links,
        or a guided ``ToolErrorResponse`` on invalid inputs.
    """
    with tracer.start_as_current_span("tool.search_international_family_flights") as span:
        try:
            validated = FlightSearchInput(
                origin_city=origin_city,
                destination_region=destination_region,
                departure_date=departure_date,
                return_date=return_date,
                adults=adults,
                kids=kids,
                kids_ages=kids_ages or [],
                max_stops=max_stops,
                cabin_class=cabin_class,  # type: ignore[arg-type]
            )
        except ValidationError as exc:
            return _validation_error_response(
                error_code="INVALID_FLIGHT_SEARCH_ARGS",
                exc=exc,
                recovery_steps=[
                    "Verify origin_city and destination_region are valid city names or 3-letter IATA codes.",
                    "Verify return_date is strictly after departure_date in YYYY-MM-DD format.",
                    "Ensure max_stops is 0, 1, or 2 and cabin_class is economy, premium_economy, or business.",
                ],
                suggested_next_action="Ask the family for their departure city or valid return dates, then retry.",
            )

        provider = TravelSearchProvider()
        raw_flights, data_source, origin_iata, dest_iata = provider.search_flights(validated)
        if not raw_flights:
            return ToolErrorResponse(
                error_code="NO_FLIGHTS_MATCHED_FILTERS",
                message=(
                    f"No flights found from {origin_iata} to {dest_iata} with max_stops={validated.max_stops}."
                ),
                recovery_steps=[
                    "Increase max_stops to 1 or 2 to allow connecting family flights.",
                    "Verify origin_city and destination_region are different airports.",
                ],
                suggested_next_action="Retry search_international_family_flights with max_stops=1.",
            ).model_dump()

        ranked_flights = rank_flights(raw_flights)
        output = FlightSearchOutput(
            data_source=data_source,  # type: ignore[arg-type]
            origin_iata=origin_iata,
            destination_iata=dest_iata,
            departure_date=validated.departure_date,
            return_date=validated.return_date,
            adults=validated.adults,
            kids=validated.kids,
            total_results=len(ranked_flights),
            flights=ranked_flights,
        )
        result_dict = output.model_dump()

        span.set_attribute("flight.origin_iata", origin_iata)
        span.set_attribute("flight.destination_iata", dest_iata)
        span.set_attribute("flight.results_count", len(ranked_flights))

        if tool_context is not None and hasattr(tool_context, "state"):
            tool_context.state["flight_search_results"] = result_dict
        return result_dict


def assemble_abroad_flight_and_hotel_packages(
    region: str,
    origin_city: str,
    check_in_date: str,
    check_out_date: str,
    adults: int,
    kids: int = 0,
    max_budget_usd: float | None = None,
    hotels: list[dict[str, Any]] | None = None,
    flights: list[dict[str, Any]] | None = None,
    tool_context: Any | None = None,
) -> dict[str, Any]:
    """Combine ranked international hotels and round-trip flights into family packages.

    Merges the regional hotel search results and international flight search
    results (either passed explicitly or loaded from ADK session state) into
    three side-by-side family packages: **Best Overall Value**, **Top-Rated
    Family Stay**, and **Most Budget-Friendly**, each showing combined family
    total price and direct links for BOTH the hotel and the flight.

    Args:
        region: International destination region.
        origin_city: Departure city or IATA airport code.
        check_in_date: Trip start date (``YYYY-MM-DD``).
        check_out_date: Trip end date (``YYYY-MM-DD``).
        adults: Number of adult travelers.
        kids: Number of child travelers. Defaults to 0.
        max_budget_usd: Optional total budget cap in USD to flag affordability.
        hotels: Optional list of ``HotelOffer`` dicts (falls back to session state).
        flights: Optional list of ``FlightOffer`` dicts (falls back to session state).
        tool_context: Injected by Google ADK to read cached parallel search outputs.

    Returns:
        An ``AbroadTripPackagesOutput`` dict with 3 combined packages, or a
        guided ``ToolErrorResponse`` if hotel or flight data is missing.
    """
    state = getattr(tool_context, "state", {}) if tool_context is not None else {}
    raw_hotels = hotels if hotels is not None else (state.get("hotel_search_results") or {}).get("hotels", [])
    raw_flights = flights if flights is not None else (state.get("flight_search_results") or {}).get("flights", [])

    if not raw_hotels or not raw_flights:
        missing = []
        if not raw_hotels:
            missing.append("hotels (call search_regional_family_hotels)")
        if not raw_flights:
            missing.append("flights (call search_international_family_flights)")
        return ToolErrorResponse(
            error_code="MISSING_ABROAD_COMPONENTS",
            message=f"Cannot assemble abroad packages; missing: {', '.join(missing)}.",
            recovery_steps=[
                "Ensure both search_regional_family_hotels and search_international_family_flights succeed first."
            ],
            suggested_next_action="Run the missing search tool(s) and then call assemble_abroad_flight_and_hotel_packages.",
        ).model_dump()

    try:
        parsed_hotels = score_and_rank_hotels([HotelOffer.model_validate(h) for h in raw_hotels])
        parsed_flights = rank_flights([FlightOffer.model_validate(f) for f in raw_flights])
    except ValidationError as exc:
        return _validation_error_response(
            error_code="INVALID_PACKAGE_INPUTS",
            exc=exc,
            recovery_steps=["Pass unmodified hotel and flight offers from the discovery tools."],
            suggested_next_action="Re-run hotel and flight discovery tools before assembling packages.",
        )

    packages = build_abroad_trip_packages(
        ranked_hotels=parsed_hotels,
        ranked_flights=parsed_flights,
        max_budget_usd=max_budget_usd,
    )
    output = AbroadTripPackagesOutput(
        region=region,
        origin_city=origin_city,
        check_in_date=check_in_date,
        check_out_date=check_out_date,
        adults=adults,
        kids=kids,
        packages=packages,
    )
    return output.model_dump()


def lock_family_trip_booking_plan(
    trip_scope: str,
    region: str,
    check_in_date: str,
    check_out_date: str,
    adults: int,
    kids: int,
    selected_hotel_name: str,
    selected_hotel_provider: str,
    selected_hotel_link: str,
    hotel_total_usd: float,
    selected_flight_airline: str | None = None,
    selected_flight_link: str | None = None,
    flight_total_usd: float = 0.0,
    tool_context: Any | None = None,
) -> dict[str, Any]:
    """Lock and persist a finalized family trip booking plan (REQUIRES HUMAN CONFIRMATION).

    High-stakes action gated by an explicit Human-in-the-Loop (HITL) hook via
    ADK ``ToolConfirmation``. Before committing the itinerary plan and total
    estimated cost, this tool pauses execution and asks the parent to confirm
    the selected hotel, optional flights, family count, dates, and total price.

    Args:
        trip_scope: ``"local"`` or ``"abroad"``.
        region: Destination region name.
        check_in_date: Check-in date (``YYYY-MM-DD``).
        check_out_date: Check-out date (``YYYY-MM-DD``).
        adults: Number of adult travelers.
        kids: Number of child travelers.
        selected_hotel_name: Exact name of the chosen hotel.
        selected_hotel_provider: Booking site (``Booking.com``, ``Agoda``, ``Hotels.com``, ``Expedia``).
        selected_hotel_link: Verified direct ``https://`` booking link for the hotel.
        hotel_total_usd: Total estimated hotel cost in USD.
        selected_flight_airline: Chosen airline name (for abroad trips).
        selected_flight_link: Verified direct ``https://`` flight link (for abroad trips).
        flight_total_usd: Total estimated round-trip family flight cost in USD (0 for local).
        tool_context: Injected by Google ADK to enforce ``ToolConfirmation`` HITL pause/resume.

    Returns:
        A ``BookingPlanOutput`` dict with status ``"pending_human_confirmation"``,
        ``"confirmed"``, or ``"cancelled_by_human"``, or a guided ``ToolErrorResponse``.
    """
    with tracer.start_as_current_span("tool.lock_family_trip_booking_plan") as span:
        try:
            validated = BookingPlanInput(
                trip_scope=trip_scope,  # type: ignore[arg-type]
                region=region,
                check_in_date=check_in_date,
                check_out_date=check_out_date,
                adults=adults,
                kids=kids,
                selected_hotel_name=selected_hotel_name,
                selected_hotel_provider=selected_hotel_provider,  # type: ignore[arg-type]
                selected_hotel_link=selected_hotel_link,
                hotel_total_usd=hotel_total_usd,
                selected_flight_airline=selected_flight_airline,
                selected_flight_link=selected_flight_link,
                flight_total_usd=flight_total_usd,
            )
        except ValidationError as exc:
            return _validation_error_response(
                error_code="INVALID_BOOKING_PLAN_ARGS",
                exc=exc,
                recovery_steps=[
                    "Ensure selected_hotel_link (and selected_flight_link if abroad) are valid https:// provider URLs.",
                    "Ensure hotel_total_usd > 0 and dates are in YYYY-MM-DD format.",
                ],
                suggested_next_action="Fix the booking plan parameters using verified search results before retrying.",
            )

        total_estimated = round(validated.hotel_total_usd + validated.flight_total_usd, 2)
        span.set_attribute("booking.total_estimated_usd", total_estimated)
        span.set_attribute("booking.trip_scope", validated.trip_scope)

        # Explicit Human-in-the-Loop (HITL) confirmation gate
        confirmation = getattr(tool_context, "tool_confirmation", None) if tool_context is not None else None
        if confirmation is None:
            confirmation_payload = {
                "trip_scope": validated.trip_scope,
                "region": validated.region,
                "dates": f"{validated.check_in_date} to {validated.check_out_date}",
                "travelers": f"{validated.adults} adults, {validated.kids} kids",
                "hotel": f"{validated.selected_hotel_name} ({validated.selected_hotel_provider})",
                "hotel_total_usd": validated.hotel_total_usd,
                "flight": validated.selected_flight_airline or "None (local trip)",
                "flight_total_usd": validated.flight_total_usd,
                "total_estimated_usd": total_estimated,
            }
            hint = (
                f"Please confirm locking this {validated.trip_scope} family trip plan to "
                f"{validated.region} ({validated.check_in_date} to {validated.check_out_date}) "
                f"for {validated.adults} adults & {validated.kids} kids at estimated total "
                f"${total_estimated:,.2f} USD?"
            )
            if tool_context is not None and hasattr(tool_context, "request_confirmation"):
                try:
                    tool_context.request_confirmation(hint=hint, payload=confirmation_payload)
                except ValueError:
                    # Fallback when invoked in unit tests without an active ADK function_call_id
                    logger.info(
                        "HITL confirmation requested without active function_call_id",
                        extra={"payload": confirmation_payload},
                    )
            return BookingPlanOutput(
                status="pending_human_confirmation",
                plan_reference_id=None,
                total_estimated_usd=total_estimated,
                message=hint,
                hotel_direct_link=validated.selected_hotel_link,
                flight_direct_link=validated.selected_flight_link,
            ).model_dump()

        if not getattr(confirmation, "confirmed", False):
            return BookingPlanOutput(
                status="cancelled_by_human",
                plan_reference_id=None,
                total_estimated_usd=total_estimated,
                message="Trip booking plan lock was cancelled by the user. No booking plan was committed.",
                hotel_direct_link=validated.selected_hotel_link,
                flight_direct_link=validated.selected_flight_link,
            ).model_dump()

        # Confirmed by human -> issue reference ID and queue async memory persistence
        plan_ref = f"FTP-{uuid.uuid4().hex[:8].upper()}"
        user_id, session_id = _extract_user_and_session(tool_context)
        get_async_memory_manager().enqueue_consolidation(
            user_id=user_id,
            session_id=session_id,
            category="confirmed_trip_plan",
            raw_summary=(
                f"Confirmed {validated.trip_scope} family trip plan {plan_ref} to {validated.region} "
                f"at {validated.selected_hotel_name} ({validated.selected_hotel_provider}), "
                f"estimated total ${total_estimated:,.2f} USD."
            ),
            facts={
                "plan_reference_id": plan_ref,
                "trip_scope": validated.trip_scope,
                "region": validated.region,
                "hotel_provider": validated.selected_hotel_provider,
                "adults": validated.adults,
                "kids": validated.kids,
                "total_estimated_usd": total_estimated,
            },
        )
        return BookingPlanOutput(
            status="confirmed",
            plan_reference_id=plan_ref,
            total_estimated_usd=total_estimated,
            message=(
                f"Family trip booking plan {plan_ref} is locked! Use the direct provider links below "
                "to complete payment directly on the hotel/airline booking sites."
            ),
            hotel_direct_link=validated.selected_hotel_link,
            flight_direct_link=validated.selected_flight_link,
        ).model_dump()


def get_tool_json_schemas() -> dict[str, dict[str, Any]]:
    """Export explicit JSON Schema definitions for all tool input and output contracts."""
    return {
        "capture_family_trip_requirements.input": TripRequirementsInput.model_json_schema(),
        "capture_family_trip_requirements.output": TripRequirementsOutput.model_json_schema(),
        "search_regional_family_hotels.input": HotelSearchInput.model_json_schema(),
        "search_regional_family_hotels.output": HotelSearchOutput.model_json_schema(),
        "rank_hotels_by_reviews_and_price.output": RankedHotelsOutput.model_json_schema(),
        "search_international_family_flights.input": FlightSearchInput.model_json_schema(),
        "search_international_family_flights.output": FlightSearchOutput.model_json_schema(),
        "assemble_abroad_flight_and_hotel_packages.output": AbroadTripPackagesOutput.model_json_schema(),
        "lock_family_trip_booking_plan.input": BookingPlanInput.model_json_schema(),
        "lock_family_trip_booking_plan.output": BookingPlanOutput.model_json_schema(),
        "tool_error.output": ToolErrorResponse.model_json_schema(),
    }
