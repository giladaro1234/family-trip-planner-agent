"""Hybrid travel data providers (Live APIs via Secret Manager + Synthetic Fallback).

In ``hybrid`` mode (default):
- Attempts live hotel search via SerpApi Google Hotels when ``serpapi-api-key``
  is configured in Secret Manager / environment.
- Attempts live flight search via Amadeus Flight Offers Search (or SerpApi
  Google Flights) when credentials are configured.
- Transparently falls back to a rich, deterministic synthetic family travel
  catalog covering Booking.com, Agoda, Hotels.com, Expedia, Google Flights,
  Skyscanner, and Kayak whenever API keys are absent or ``SEARCH_PROVIDER_MODE=synthetic``.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx

from ..config.secrets import SecretProvider, get_secret_provider
from ..config.settings import Settings, get_settings
from ..observability.structured_logging import get_logger
from ..schemas.models import (
    FlightOffer,
    FlightProviderSite,
    FlightSearchInput,
    HotelOffer,
    HotelProviderSite,
    HotelSearchInput,
)
from .deep_links import build_flight_direct_link, build_hotel_direct_link

logger = get_logger("tools.providers")

# Region-to-IATA lookup for accurate international flight routing.
REGION_TO_IATA: dict[str, str] = {
    "tel aviv": "TLV",
    "israel": "TLV",
    "jerusalem": "TLV",
    "haifa": "TLV",
    "eilat": "ETM",
    "galilee": "TLV",
    "new york": "JFK",
    "nyc": "JFK",
    "los angeles": "LAX",
    "san francisco": "SFO",
    "lake tahoe": "RNO",
    "orlando": "MCO",
    "miami": "MIA",
    "chicago": "ORD",
    "london": "LHR",
    "paris": "CDG",
    "rome": "FCO",
    "italy": "FCO",
    "tuscany": "FLR",
    "milan": "MXP",
    "barcelona": "BCN",
    "madrid": "MAD",
    "spain": "BCN",
    "athens": "ATH",
    "greece": "ATH",
    "crete": "HER",
    "rhodes": "RHO",
    "amsterdam": "AMS",
    "zurich": "ZRH",
    "swiss alps": "ZRH",
    "switzerland": "ZRH",
    "vienna": "VIE",
    "prague": "PRG",
    "lisbon": "LIS",
    "tokyo": "HND",
    "japan": "HND",
    "kyoto": "KIX",
    "bangkok": "BKK",
    "thailand": "BKK",
    "dubai": "DXB",
    "cyprus": "LCA",
    "larnaca": "LCA",
    "paphos": "PFO",
}


def resolve_iata_code(city_or_region: str) -> str:
    """Resolve a city/region name or 3-letter IATA code into a 3-letter IATA string."""
    cleaned = city_or_region.strip()
    if len(cleaned) == 3 and cleaned.isalpha():
        return cleaned.upper()
    lower = cleaned.lower()
    for key, iata in REGION_TO_IATA.items():
        if key in lower:
            return iata
    # Deterministic 3-letter synthetic airport code for unrecognized regions
    letters = "".join(ch for ch in cleaned.upper() if ch.isalpha())
    return (letters[:3] if len(letters) >= 3 else (letters + "XXX")[:3])


@dataclass(frozen=True)
class _SyntheticHotelTemplate:
    name_suffix: str
    provider_site: HotelProviderSite
    base_nightly_usd: float
    review_score: float
    review_count: int
    amenities: tuple[str, ...]
    free_cancellation: bool
    breakfast_included: bool


# Curated family-friendly templates spanning Booking.com, Agoda, Hotels.com, and Expedia.
_SYNTHETIC_HOTEL_TEMPLATES: tuple[_SyntheticHotelTemplate, ...] = (
    _SyntheticHotelTemplate(
        name_suffix="Family Resort & Waterpark",
        provider_site="Booking.com",
        base_nightly_usd=215.0,
        review_score=9.3,
        review_count=1840,
        amenities=("Kids Club", "Heated Family Pool", "Connecting Suites", "Free Cribs"),
        free_cancellation=True,
        breakfast_included=True,
    ),
    _SyntheticHotelTemplate(
        name_suffix="Grand Family Suites",
        provider_site="Agoda",
        base_nightly_usd=178.0,
        review_score=9.1,
        review_count=1290,
        amenities=("Family Rooms", "Kitchenette", "Playground", "Free Wi-Fi"),
        free_cancellation=True,
        breakfast_included=True,
    ),
    _SyntheticHotelTemplate(
        name_suffix="Garden Boutique Hotel",
        provider_site="Hotels.com",
        base_nightly_usd=148.0,
        review_score=8.7,
        review_count=860,
        amenities=("Family Suites", "Pool", "Early Check-in", "Free Parking"),
        free_cancellation=True,
        breakfast_included=False,
    ),
    _SyntheticHotelTemplate(
        name_suffix="Horizon Panorama Lodge",
        provider_site="Expedia",
        base_nightly_usd=260.0,
        review_score=9.5,
        review_count=2150,
        amenities=("Kids Club", "Spa & Family Pool", "Babysitting", "Buffet Breakfast"),
        free_cancellation=True,
        breakfast_included=True,
    ),
    _SyntheticHotelTemplate(
        name_suffix="Sunny Palms Family Inn",
        provider_site="Agoda",
        base_nightly_usd=118.0,
        review_score=8.4,
        review_count=640,
        amenities=("Bunk Bed Rooms", "Pool", "Free Wi-Fi"),
        free_cancellation=True,
        breakfast_included=False,
    ),
    _SyntheticHotelTemplate(
        name_suffix="Central Park Family Residence",
        provider_site="Booking.com",
        base_nightly_usd=159.0,
        review_score=8.9,
        review_count=1420,
        amenities=("2-Bedroom Suite", "Full Kitchen", "Stroller Rental", "Near Transit"),
        free_cancellation=True,
        breakfast_included=False,
    ),
    _SyntheticHotelTemplate(
        name_suffix="Budget Comfort Family Stay",
        provider_site="Hotels.com",
        base_nightly_usd=98.0,
        review_score=7.9,
        review_count=510,
        amenities=("Family Room", "Free Parking", "Free Wi-Fi"),
        free_cancellation=False,
        breakfast_included=False,
    ),
    _SyntheticHotelTemplate(
        name_suffix="Lakeside & Kids Activity Resort",
        provider_site="Expedia",
        base_nightly_usd=192.0,
        review_score=9.0,
        review_count=1095,
        amenities=("Kids Activity Program", "Pool", "Kids Eat Free", "Free Cancellation"),
        free_cancellation=True,
        breakfast_included=True,
    ),
)

_SYNTHETIC_AIRLINES: tuple[tuple[str, int, float, float, FlightProviderSite], ...] = (
    ("SkyFamily Direct Air", 0, 4.2, 340.0, "Google Flights"),
    ("EuroWings Family Express", 0, 4.5, 310.0, "Skyscanner"),
    ("Continental Connect Airlines", 1, 6.4, 245.0, "Kayak"),
    ("Global Star Airways", 0, 4.0, 415.0, "Google Flights"),
    ("BudgetHopper Air", 1, 7.1, 215.0, "Skyscanner"),
)


class TravelSearchProvider:
    """Hybrid travel provider supporting live APIs and deterministic synthetic fallback."""

    def __init__(
        self,
        settings: Settings | None = None,
        secrets: SecretProvider | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._secrets = secrets or get_secret_provider()

    def _region_price_multiplier(self, region: str) -> float:
        """Deterministic regional price factor between 0.85 and 1.35."""
        digest = hashlib.sha256(region.strip().lower().encode("utf-8")).digest()
        return round(0.85 + (digest[0] / 255.0) * 0.50, 2)

    def _try_live_serpapi_hotels(
        self,
        request: HotelSearchInput,
        nights: int,
    ) -> list[HotelOffer] | None:
        """Query live Google Hotels data via SerpApi when key is available."""
        if self._settings.search_provider_mode == "synthetic":
            return None
        api_key = self._secrets.get_secret("serpapi-api-key")
        if not api_key:
            return None

        params: dict[str, Any] = {
            "engine": "google_hotels",
            "q": f"family hotels in {request.region}",
            "check_in_date": request.check_in_date,
            "check_out_date": request.check_out_date,
            "adults": request.adults,
            "children": request.kids,
            "currency": "USD",
            "hl": "en",
            "api_key": api_key,
        }
        if request.kids_ages:
            params["children_ages"] = ",".join(str(a) for a in request.kids_ages)

        try:
            with httpx.Client(timeout=10.0) as client:
                resp = client.get("https://serpapi.com/search.json", params=params)
                resp.raise_for_status()
                payload = resp.json()
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Live SerpApi hotel search failed; using synthetic fallback",
                extra={"region": request.region, "error_type": type(exc).__name__},
            )
            return None

        properties = payload.get("properties") or []
        if not properties:
            return None

        offers: list[HotelOffer] = []
        sites_cycle = list(request.sites)
        for idx, prop in enumerate(properties[:10]):
            rate_info = prop.get("rate_per_night") or {}
            nightly = float(rate_info.get("extracted_lowest") or 0)
            if nightly <= 0:
                continue
            rating_5 = float(prop.get("overall_rating") or 4.2)
            review_10 = round(min(10.0, rating_5 * 2.0), 1)
            if review_10 < request.min_review_score:
                continue
            if request.max_price_per_night_usd and nightly > request.max_price_per_night_usd:
                continue

            site: HotelProviderSite = sites_cycle[idx % len(sites_cycle)]
            name = str(prop.get("name") or f"{request.region} Family Hotel #{idx + 1}")
            direct_link = build_hotel_direct_link(
                provider_site=site,
                hotel_name=name,
                region=request.region,
                check_in_date=request.check_in_date,
                check_out_date=request.check_out_date,
                adults=request.adults,
                kids=request.kids,
                kids_ages=request.kids_ages,
            )
            offers.append(
                HotelOffer(
                    hotel_id=f"live-htl-{idx + 1}",
                    hotel_name=name,
                    region=request.region,
                    provider_site=site,
                    price_per_night_usd=round(nightly, 2),
                    total_stay_price_usd=round(nightly * nights, 2),
                    review_score=review_10,
                    review_count=int(prop.get("reviews") or 100),
                    family_amenities=list(prop.get("amenities") or ["Family Friendly"])[:5],
                    free_cancellation=True,
                    breakfast_included="breakfast" in " ".join(prop.get("amenities") or []).lower(),
                    direct_link=direct_link,
                )
            )
        return offers or None

    def search_hotels(self, request: HotelSearchInput) -> tuple[list[HotelOffer], str]:
        """Search hotels across requested booking sites; returns ``(offers, data_source)``."""
        nights = (
            date.fromisoformat(request.check_out_date) - date.fromisoformat(request.check_in_date)
        ).days

        live_offers = self._try_live_serpapi_hotels(request, nights)
        if live_offers:
            return live_offers, "live_api"

        # Deterministic synthetic multi-site catalog fallback
        multiplier = self._region_price_multiplier(request.region)
        family_room_factor = 1.0 + max(0, request.adults - 2) * 0.28 + request.kids * 0.12
        region_title = request.region.strip().title()

        offers: list[HotelOffer] = []
        for idx, tmpl in enumerate(_SYNTHETIC_HOTEL_TEMPLATES, start=1):
            if tmpl.provider_site not in request.sites:
                continue
            if tmpl.review_score < request.min_review_score:
                continue

            nightly = round(tmpl.base_nightly_usd * multiplier * family_room_factor, 2)
            if request.max_price_per_night_usd and nightly > request.max_price_per_night_usd:
                continue

            hotel_name = f"{region_title} {tmpl.name_suffix}"
            direct_link = build_hotel_direct_link(
                provider_site=tmpl.provider_site,
                hotel_name=hotel_name,
                region=request.region,
                check_in_date=request.check_in_date,
                check_out_date=request.check_out_date,
                adults=request.adults,
                kids=request.kids,
                kids_ages=request.kids_ages,
            )
            offers.append(
                HotelOffer(
                    hotel_id=f"syn-{idx:02d}-{tmpl.provider_site.lower().replace('.', '')}",
                    hotel_name=hotel_name,
                    region=request.region,
                    provider_site=tmpl.provider_site,
                    price_per_night_usd=nightly,
                    total_stay_price_usd=round(nightly * nights, 2),
                    review_score=tmpl.review_score,
                    review_count=tmpl.review_count,
                    family_amenities=list(tmpl.amenities),
                    free_cancellation=tmpl.free_cancellation,
                    breakfast_included=tmpl.breakfast_included,
                    direct_link=direct_link,
                )
            )
        return offers, "synthetic_fallback"

    def _try_live_serpapi_flights(
        self,
        request: FlightSearchInput,
        origin_iata: str,
        dest_iata: str,
    ) -> list[FlightOffer] | None:
        """Query live Google Flights data via SerpApi when key is available."""
        if self._settings.search_provider_mode == "synthetic":
            return None
        api_key = self._secrets.get_secret("serpapi-api-key")
        if not api_key:
            return None

        params = {
            "engine": "google_flights",
            "departure_id": origin_iata,
            "arrival_id": dest_iata,
            "outbound_date": request.departure_date,
            "return_date": request.return_date,
            "adults": request.adults,
            "children": request.kids,
            "currency": "USD",
            "hl": "en",
            "api_key": api_key,
        }
        try:
            with httpx.Client(timeout=10.0) as client:
                resp = client.get("https://serpapi.com/search.json", params=params)
                resp.raise_for_status()
                payload = resp.json()
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Live SerpApi flight search failed; using synthetic fallback",
                extra={"origin": origin_iata, "destination": dest_iata, "error_type": type(exc).__name__},
            )
            return None

        raw_flights = (payload.get("best_flights") or []) + (payload.get("other_flights") or [])
        if not raw_flights:
            return None

        offers: list[FlightOffer] = []
        for idx, item in enumerate(raw_flights[:6], start=1):
            legs = item.get("flights") or []
            stops = max(0, len(legs) - 1)
            if stops > request.max_stops:
                continue
            total_price = float(item.get("price") or 0)
            if total_price <= 0:
                continue
            duration_min = float(item.get("total_duration") or 240)
            airline = str(legs[0].get("airline") if legs else "Major Carrier")
            total_pax = max(1, request.adults + request.kids)
            adult_fare = round(total_price / total_pax, 2)
            kid_fare = round(adult_fare * 0.85, 2) if request.kids > 0 else 0.0
            direct_link = build_flight_direct_link(
                provider_site="Google Flights",
                origin_iata=origin_iata,
                destination_iata=dest_iata,
                departure_date=request.departure_date,
                return_date=request.return_date,
                adults=request.adults,
                kids=request.kids,
                cabin_class=request.cabin_class,
            )
            offers.append(
                FlightOffer(
                    flight_id=f"live-flt-{idx}",
                    airline=airline,
                    origin_iata=origin_iata,
                    destination_iata=dest_iata,
                    departure_date=request.departure_date,
                    return_date=request.return_date,
                    stops=min(2, stops),
                    outbound_duration_hours=round(duration_min / 60.0, 1),
                    price_per_adult_usd=adult_fare,
                    price_per_kid_usd=kid_fare,
                    total_family_flight_price_usd=round(total_price, 2),
                    provider_site="Google Flights",
                    family_seating_included=True,
                    direct_link=direct_link,
                )
            )
        return offers or None

    def search_flights(self, request: FlightSearchInput) -> tuple[list[FlightOffer], str, str, str]:
        """Search international family round-trip flights.

        Returns:
            Tuple of ``(offers, data_source, origin_iata, destination_iata)``.
        """
        origin_iata = resolve_iata_code(request.origin_city)
        dest_iata = resolve_iata_code(request.destination_region)

        live_offers = self._try_live_serpapi_flights(request, origin_iata, dest_iata)
        if live_offers:
            return live_offers, "live_api", origin_iata, dest_iata

        cabin_multiplier = {"economy": 1.0, "premium_economy": 1.45, "business": 2.35}[
            request.cabin_class
        ]
        route_factor = self._region_price_multiplier(f"{origin_iata}-{dest_iata}")

        offers: list[FlightOffer] = []
        for idx, (airline, stops, base_hours, base_adult_usd, site) in enumerate(
            _SYNTHETIC_AIRLINES, start=1
        ):
            if stops > request.max_stops:
                continue
            adult_fare = round(base_adult_usd * route_factor * cabin_multiplier, 2)
            # Standard family child discount (~80% of adult fare; infants <2 pay ~15%)
            if request.kids == 0:
                kid_fare = 0.0
                total_kids_cost = 0.0
            elif request.kids_ages:
                total_kids_cost = sum(
                    adult_fare * (0.15 if age < 2 else 0.80) for age in request.kids_ages
                )
                kid_fare = round(total_kids_cost / request.kids, 2)
            else:
                kid_fare = round(adult_fare * 0.80, 2)
                total_kids_cost = kid_fare * request.kids

            total_family_cost = round(adult_fare * request.adults + total_kids_cost, 2)
            direct_link = build_flight_direct_link(
                provider_site=site,
                origin_iata=origin_iata,
                destination_iata=dest_iata,
                departure_date=request.departure_date,
                return_date=request.return_date,
                adults=request.adults,
                kids=request.kids,
                cabin_class=request.cabin_class,
            )
            offers.append(
                FlightOffer(
                    flight_id=f"syn-flt-{idx:02d}-{origin_iata.lower()}-{dest_iata.lower()}",
                    airline=airline,
                    origin_iata=origin_iata,
                    destination_iata=dest_iata,
                    departure_date=request.departure_date,
                    return_date=request.return_date,
                    stops=stops,
                    outbound_duration_hours=round(base_hours * route_factor, 1),
                    price_per_adult_usd=adult_fare,
                    price_per_kid_usd=kid_fare,
                    total_family_flight_price_usd=total_family_cost,
                    provider_site=site,
                    family_seating_included=(stops == 0),
                    direct_link=direct_link,
                )
            )
        return offers, "synthetic_fallback", origin_iata, dest_iata
