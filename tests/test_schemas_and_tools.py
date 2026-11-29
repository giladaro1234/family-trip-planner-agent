"""Tests for Category 1 (Tool & Interface Design) and core Local/Abroad trip workflows."""

from __future__ import annotations

from urllib.parse import urlparse

import pytest
from pydantic import ValidationError

from family_trip_planner.schemas.models import ALLOWED_PROVIDER_DOMAINS, HotelSearchInput
from family_trip_planner.tools.trip_tools import (
    assemble_abroad_flight_and_hotel_packages,
    capture_family_trip_requirements,
    get_tool_json_schemas,
    rank_hotels_by_reviews_and_price,
    search_international_family_flights,
    search_regional_family_hotels,
)


def test_tool_json_schemas_enforce_additional_properties_false() -> None:
    """Every strict Pydantic input/output JSON schema forbids unexpected fields."""
    schemas = get_tool_json_schemas()
    assert len(schemas) >= 10
    for name, schema in schemas.items():
        assert schema.get("additionalProperties") is False, f"{name} must forbid extra properties"


def test_hotel_search_input_rejects_extra_fields() -> None:
    with pytest.raises(ValidationError):
        HotelSearchInput(
            region="Galilee",
            check_in_date="2027-07-10",
            check_out_date="2027-07-14",
            adults=2,
            kids=2,
            undeclared_field="should_fail",  # type: ignore[call-arg]
        )


def test_local_hotel_search_covers_all_sites_ranks_and_links() -> None:
    """Local search queries Booking.com, Agoda, Hotels.com, Expedia with verified direct links."""
    result = search_regional_family_hotels(
        region="Galilee",
        check_in_date="2027-07-10",
        check_out_date="2027-07-14",
        adults=2,
        kids=2,
        kids_ages=[6, 10],
        ranking_strategy="balanced_review_price",
    )
    assert result["status"] == "ok"
    assert result["nights"] == 4
    hotels = result["hotels"]
    assert len(hotels) >= 6

    providers_found = {h["provider_site"] for h in hotels}
    assert {"Booking.com", "Agoda", "Hotels.com", "Expedia"}.issubset(providers_found)

    # Verify monotonic composite review+price ranking
    scores = [h["composite_rank_score"] for h in hotels]
    assert scores == sorted(scores, reverse=True)

    # Every single hotel must have a verified https:// direct link
    for hotel in hotels:
        parsed = urlparse(hotel["direct_link"])
        assert parsed.scheme == "https"
        assert parsed.netloc in ALLOWED_PROVIDER_DOMAINS
        assert "2027-07-10" in hotel["direct_link"]


def test_reranking_by_lowest_price_and_highest_reviews() -> None:
    search_res = search_regional_family_hotels(
        region="Eilat",
        check_in_date="2027-08-10",
        check_out_date="2027-08-13",
        adults=2,
        kids=1,
    )
    hotels = search_res["hotels"]

    by_price = rank_hotels_by_reviews_and_price(hotels, ranking_strategy="lowest_price")
    assert by_price["status"] == "ok"
    totals = [h["total_stay_price_usd"] for h in by_price["hotels"]]
    assert totals == sorted(totals)

    by_reviews = rank_hotels_by_reviews_and_price(hotels, ranking_strategy="highest_reviews")
    assert by_reviews["status"] == "ok"
    reviews = [h["review_score"] for h in by_reviews["hotels"]]
    assert reviews == sorted(reviews, reverse=True)


def test_abroad_trip_adds_flights_and_assembles_combined_packages() -> None:
    """Abroad trip searches both hotels and round-trip flights with direct links and packages."""
    req = capture_family_trip_requirements(
        trip_scope="abroad",
        region="Rome, Italy",
        origin_city="Tel Aviv",
        check_in_date="2027-08-01",
        check_out_date="2027-08-06",
        adults=2,
        kids=2,
        kids_ages=[5, 9],
        max_budget_usd=4500.0,
    )
    assert req["status"] == "ok"
    assert req["requires_flight_search"] is True

    hotels_res = search_regional_family_hotels(
        region="Rome, Italy",
        check_in_date="2027-08-01",
        check_out_date="2027-08-06",
        adults=2,
        kids=2,
        kids_ages=[5, 9],
    )
    flights_res = search_international_family_flights(
        origin_city="Tel Aviv",
        destination_region="Rome, Italy",
        departure_date="2027-08-01",
        return_date="2027-08-06",
        adults=2,
        kids=2,
        kids_ages=[5, 9],
    )
    assert flights_res["status"] == "ok"
    assert flights_res["origin_iata"] == "TLV"
    assert flights_res["destination_iata"] == "FCO"
    for flight in flights_res["flights"]:
        parsed = urlparse(flight["direct_link"])
        assert parsed.scheme == "https"
        assert parsed.netloc in ALLOWED_PROVIDER_DOMAINS

    packages_res = assemble_abroad_flight_and_hotel_packages(
        region="Rome, Italy",
        origin_city="Tel Aviv",
        check_in_date="2027-08-01",
        check_out_date="2027-08-06",
        adults=2,
        kids=2,
        max_budget_usd=4500.0,
        hotels=hotels_res["hotels"],
        flights=flights_res["flights"],
    )
    assert packages_res["status"] == "ok"
    assert len(packages_res["packages"]) == 3
    for pkg in packages_res["packages"]:
        expected_total = round(
            pkg["hotel"]["total_stay_price_usd"]
            + pkg["flight"]["total_family_flight_price_usd"],
            2,
        )
        assert pkg["combined_family_total_usd"] == expected_total
        assert pkg["hotel"]["direct_link"].startswith("https://")
        assert pkg["flight"]["direct_link"].startswith("https://")


def test_guided_error_handling_returns_recovery_instructions() -> None:
    """Invalid inputs return structured ToolErrorResponse with actionable recovery steps."""
    err = capture_family_trip_requirements(
        trip_scope="abroad",
        region="Paris",
        check_in_date="2027-07-10",
        check_out_date="2027-07-08",  # Invalid: before check-in & missing origin_city
        adults=2,
        kids=1,
    )
    assert err["status"] == "error"
    assert err["error_code"] == "INVALID_TRIP_REQUIREMENTS"
    assert len(err["recovery_steps"]) >= 1
    assert err["suggested_next_action"]

    no_hotels = search_regional_family_hotels(
        region="Galilee",
        check_in_date="2027-07-10",
        check_out_date="2027-07-12",
        adults=2,
        kids=1,
        max_price_per_night_usd=10.0,
    )
    assert no_hotels["status"] == "error"
    assert no_hotels["error_code"] == "NO_HOTELS_MATCHED_FILTERS"
    assert len(no_hotels["recovery_steps"]) >= 1
