"""Multi-criteria ranking engine for family hotels, flights, and abroad packages.

Arranges hotels according to guest reviews AND price using a transparent,
deterministic composite score so families can immediately compare the highest-
value stays across Booking.com, Agoda, Hotels.com, and Expedia.
"""

from __future__ import annotations

import math

from ..schemas.models import (
    AbroadTripPackage,
    FlightOffer,
    HotelOffer,
    RankingStrategy,
)


def score_and_rank_hotels(
    hotels: list[HotelOffer],
    strategy: RankingStrategy = "balanced_review_price",
) -> list[HotelOffer]:
    """Compute composite review-and-price scores and sort hotel offers.

    Scoring model (``balanced_review_price``):
    - 55% Guest review quality (0-10 rating normalized to 0-100)
    - 35% Relative price value (lower total stay price scores higher within peer set)
    - 10% Review confidence & family amenities bonus (log review count + breakfast/cancellation)
    """
    if not hotels:
        return []

    prices = [h.total_stay_price_usd for h in hotels]
    min_price = min(prices)
    max_price = max(prices)
    price_span = max(max_price - min_price, 1.0)

    scored: list[HotelOffer] = []
    for hotel in hotels:
        review_component = (hotel.review_score / 10.0) * 100.0
        if max_price == min_price:
            price_value_component = 100.0
        else:
            price_value_component = ((max_price - hotel.total_stay_price_usd) / price_span) * 100.0

        confidence = min(1.0, math.log10(max(hotel.review_count, 1) + 1) / 3.5)
        amenity_bonus = (0.5 if hotel.free_cancellation else 0.0) + (
            0.5 if hotel.breakfast_included else 0.0
        )
        family_bonus_component = (0.6 * confidence + 0.4 * amenity_bonus) * 100.0

        composite = round(
            0.55 * review_component + 0.35 * price_value_component + 0.10 * family_bonus_component,
            2,
        )
        scored.append(hotel.model_copy(update={"composite_rank_score": min(100.0, max(0.0, composite))}))

    if strategy == "highest_reviews":
        scored.sort(key=lambda h: (-h.review_score, h.total_stay_price_usd, -h.review_count))
    elif strategy == "lowest_price":
        scored.sort(key=lambda h: (h.total_stay_price_usd, -h.review_score, -h.composite_rank_score))
    else:
        scored.sort(key=lambda h: (-h.composite_rank_score, -h.review_score, h.total_stay_price_usd))

    return scored


def rank_flights(flights: list[FlightOffer]) -> list[FlightOffer]:
    """Rank international family flights by total cost, fewest stops, and duration."""
    return sorted(
        flights,
        key=lambda f: (
            f.total_family_flight_price_usd,
            f.stops,
            f.outbound_duration_hours,
        ),
    )


def build_abroad_trip_packages(
    *,
    ranked_hotels: list[HotelOffer],
    ranked_flights: list[FlightOffer],
    max_budget_usd: float | None = None,
) -> list[AbroadTripPackage]:
    """Combine ranked hotels and round-trip flights into 3 curated family packages."""
    if not ranked_hotels or not ranked_flights:
        return []

    best_value_hotel = ranked_hotels[0]
    top_rated_hotel = max(ranked_hotels, key=lambda h: (h.review_score, -h.total_stay_price_usd))
    budget_hotel = min(ranked_hotels, key=lambda h: (h.total_stay_price_usd, -h.review_score))

    best_flight = ranked_flights[0]
    nonstop_or_fast_flight = min(
        ranked_flights,
        key=lambda f: (f.stops, f.outbound_duration_hours, f.total_family_flight_price_usd),
    )
    cheapest_flight = min(
        ranked_flights,
        key=lambda f: (f.total_family_flight_price_usd, f.stops),
    )

    candidate_specs = [
        ("Best Overall Value", best_value_hotel, best_flight),
        ("Top-Rated Family Stay", top_rated_hotel, nonstop_or_fast_flight),
        ("Most Budget-Friendly", budget_hotel, cheapest_flight),
    ]

    packages: list[AbroadTripPackage] = []
    for idx, (label, hotel, flight) in enumerate(candidate_specs, start=1):
        combined_total = round(hotel.total_stay_price_usd + flight.total_family_flight_price_usd, 2)
        within_budget = None if max_budget_usd is None else (combined_total <= max_budget_usd)
        packages.append(
            AbroadTripPackage(
                package_rank=idx,
                tier_label=label,  # type: ignore[arg-type]
                hotel=hotel,
                flight=flight,
                combined_family_total_usd=combined_total,
                within_budget=within_budget,
            )
        )
    return packages
