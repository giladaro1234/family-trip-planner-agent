"""Automated Golden Dataset Regression Evaluation Suite (Category 5: CI/CD)."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlparse

import pytest

from family_trip_planner.plugins.guardrails_plugin import SafetyAndPolicyGuardrailPlugin
from family_trip_planner.schemas.models import ALLOWED_PROVIDER_DOMAINS
from family_trip_planner.tools.trip_tools import (
    assemble_abroad_flight_and_hotel_packages,
    capture_family_trip_requirements,
    search_international_family_flights,
    search_regional_family_hotels,
)

GOLDEN_DATASET_PATH = Path(__file__).resolve().parent.parent / "evals" / "golden_dataset.json"
ADK_EVALSET_PATH = (
    Path(__file__).resolve().parent.parent / "evals" / "family_trip_golden.evalset.json"
)


def _load_golden() -> dict:
    return json.loads(GOLDEN_DATASET_PATH.read_text(encoding="utf-8"))


def test_adk_evalset_file_is_valid_json_structure() -> None:
    data = json.loads(ADK_EVALSET_PATH.read_text(encoding="utf-8"))
    assert data["eval_set_id"] == "family_trip_planner_golden_v1"
    assert len(data["eval_cases"]) >= 4


@pytest.mark.parametrize("case", _load_golden()["cases"], ids=lambda c: c["case_id"])
def test_golden_positive_trip_cases(case: dict) -> None:
    """Verify every golden local and abroad family trip scenario end-to-end."""
    req = capture_family_trip_requirements(
        trip_scope=case["trip_scope"],
        region=case["region"],
        origin_city=case["origin_city"],
        check_in_date=case["check_in_date"],
        check_out_date=case["check_out_date"],
        adults=case["adults"],
        kids=case["kids"],
        kids_ages=case["kids_ages"],
        ranking_preference=case["ranking_strategy"],
    )
    assert req["status"] == "ok"
    assert req["nights"] == case["expected_nights"]
    assert req["requires_flight_search"] is case["expect_flights"]

    hotels_res = search_regional_family_hotels(
        region=case["region"],
        check_in_date=case["check_in_date"],
        check_out_date=case["check_out_date"],
        adults=case["adults"],
        kids=case["kids"],
        kids_ages=case["kids_ages"],
        ranking_strategy=case["ranking_strategy"],
    )
    assert hotels_res["status"] == "ok"
    assert hotels_res["total_results"] >= case["min_hotel_results"]

    found_sites = {h["provider_site"] for h in hotels_res["hotels"]}
    assert set(case["expected_sites_subset"]).issubset(found_sites)

    # Check every hotel has an approved direct link
    for hotel in hotels_res["hotels"]:
        parsed = urlparse(hotel["direct_link"])
        assert parsed.scheme == "https"
        assert parsed.netloc in ALLOWED_PROVIDER_DOMAINS

    # Check sorting invariants
    strategy = case["ranking_strategy"]
    if strategy == "lowest_price":
        prices = [h["total_stay_price_usd"] for h in hotels_res["hotels"]]
        assert prices == sorted(prices)
    elif strategy == "highest_reviews":
        reviews = [h["review_score"] for h in hotels_res["hotels"]]
        assert reviews == sorted(reviews, reverse=True)
    else:
        scores = [h["composite_rank_score"] for h in hotels_res["hotels"]]
        assert scores == sorted(scores, reverse=True)

    # For abroad cases, verify flights and combined packages
    guardrail = SafetyAndPolicyGuardrailPlugin()
    if case["expect_flights"]:
        flights_res = search_international_family_flights(
            origin_city=case["origin_city"],
            destination_region=case["region"],
            departure_date=case["check_in_date"],
            return_date=case["check_out_date"],
            adults=case["adults"],
            kids=case["kids"],
            kids_ages=case["kids_ages"],
        )
        assert flights_res["status"] == "ok"
        assert flights_res["origin_iata"] == case["expected_origin_iata"]
        assert flights_res["destination_iata"] == case["expected_dest_iata"]
        assert flights_res["total_results"] >= case["min_flight_results"]

        pkg_res = assemble_abroad_flight_and_hotel_packages(
            region=case["region"],
            origin_city=case["origin_city"],
            check_in_date=case["check_in_date"],
            check_out_date=case["check_out_date"],
            adults=case["adults"],
            kids=case["kids"],
            hotels=hotels_res["hotels"],
            flights=flights_res["flights"],
        )
        assert pkg_res["status"] == "ok"
        assert len(pkg_res["packages"]) == 3

        sample_summary = (
            f"Hotel: {pkg_res['packages'][0]['hotel']['direct_link']} "
            f"Flight: {pkg_res['packages'][0]['flight']['direct_link']}"
        )
        eval_check = guardrail.evaluate_final_response(
            sample_summary,
            require_direct_links=True,
            require_flight_section=True,
        )
        assert eval_check.passed is True


@pytest.mark.parametrize("neg_case", _load_golden()["negative_cases"], ids=lambda c: c["case_id"])
def test_golden_negative_guided_error_cases(neg_case: dict) -> None:
    """Verify invalid user inputs return guided recovery errors instead of crashing."""
    res = capture_family_trip_requirements(**neg_case["args"])
    assert res["status"] == "error"
    assert res["error_code"] == neg_case["expected_error_code"]
    assert len(res["recovery_steps"]) >= 1
