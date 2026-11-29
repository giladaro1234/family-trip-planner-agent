"""Strict input and output JSON schemas for all Family Trip Planner tools.

Every schema enforces ``extra="forbid"`` and rich field constraints so LLM tool
calls are deterministically validated before execution, and every output carries
explicit, machine-verifiable fields (including mandatory direct ``https://``
links for every hotel and flight offer).
"""

from __future__ import annotations

from datetime import date
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

TripScope = Literal["local", "abroad"]
RankingStrategy = Literal["balanced_review_price", "highest_reviews", "lowest_price"]
HotelProviderSite = Literal["Booking.com", "Agoda", "Hotels.com", "Expedia"]
FlightProviderSite = Literal["Google Flights", "Skyscanner", "Kayak"]

ALLOWED_PROVIDER_DOMAINS: frozenset[str] = frozenset(
    {
        "www.booking.com",
        "booking.com",
        "www.agoda.com",
        "agoda.com",
        "www.hotels.com",
        "hotels.com",
        "www.expedia.com",
        "expedia.com",
        "www.google.com",
        "www.skyscanner.com",
        "www.kayak.com",
    }
)


def _validate_https_provider_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError(f"Direct link must be a valid https:// URL, got '{url}'.")
    if parsed.netloc.lower() not in ALLOWED_PROVIDER_DOMAINS:
        raise ValueError(
            f"Direct link domain '{parsed.netloc}' is not in the approved travel provider allowlist."
        )
    return url


class StrictModel(BaseModel):
    """Base schema forbidding undeclared fields."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ToolErrorResponse(StrictModel):
    """Structured error payload returned to the LLM with actionable recovery steps."""

    status: Literal["error"] = "error"
    error_code: str = Field(..., description="Machine-readable error code.")
    message: str = Field(..., description="Human-readable description of what went wrong.")
    recovery_steps: list[str] = Field(
        ...,
        min_length=1,
        description="Concrete step-by-step recovery guidance for the agent to self-correct.",
    )
    suggested_next_action: str = Field(
        ...,
        description="Single recommended next action or clarifying question to ask the family.",
    )


class FamilyProfile(StrictModel):
    """Validated composition of the traveling family."""

    adults: int = Field(..., ge=1, le=12, description="Number of adult travelers (age 18+).")
    kids: int = Field(default=0, ge=0, le=10, description="Number of children traveling (age 0-17).")
    kids_ages: list[int] = Field(
        default_factory=list,
        description="Optional list of ages for each child (0-17) for accurate family room and flight fare rules.",
    )

    @model_validator(mode="after")
    def _validate_kids_ages(self) -> FamilyProfile:
        if self.kids_ages:
            if len(self.kids_ages) != self.kids:
                raise ValueError(
                    f"Length of kids_ages ({len(self.kids_ages)}) must match kids count ({self.kids})."
                )
            if any(age < 0 or age > 17 for age in self.kids_ages):
                raise ValueError("Every age in kids_ages must be between 0 and 17.")
        return self

    @property
    def total_travelers(self) -> int:
        return self.adults + self.kids


class TripRequirementsInput(StrictModel):
    """Validated family trip requirements captured during intake."""

    trip_scope: TripScope = Field(
        ...,
        description="Whether the family trip is 'local' (domestic) or 'abroad' (international).",
    )
    region: str = Field(
        ...,
        min_length=2,
        max_length=120,
        description="Target destination region or city (e.g., 'Galilee', 'Eilat', 'Lake Tahoe', 'Rome, Italy', 'Tokyo, Japan').",
    )
    check_in_date: str = Field(
        ...,
        pattern=r"^\d{4}-\d{2}-\d{2}$",
        description="Trip start / hotel check-in date in ISO format YYYY-MM-DD.",
    )
    check_out_date: str = Field(
        ...,
        pattern=r"^\d{4}-\d{2}-\d{2}$",
        description="Trip end / hotel check-out date in ISO format YYYY-MM-DD.",
    )
    adults: int = Field(..., ge=1, le=12, description="Number of adult travelers.")
    kids: int = Field(default=0, ge=0, le=10, description="Number of child travelers.")
    kids_ages: list[int] = Field(default_factory=list, description="Optional ages of children (0-17).")
    origin_city: str | None = Field(
        default=None,
        max_length=120,
        description="Departure city or IATA airport code (REQUIRED when trip_scope='abroad', e.g. 'TLV' or 'Tel Aviv' or 'JFK').",
    )
    max_budget_usd: float | None = Field(
        default=None,
        gt=0,
        description="Optional maximum total trip budget in USD.",
    )
    ranking_preference: RankingStrategy = Field(
        default="balanced_review_price",
        description="Preferred ordering: 'balanced_review_price', 'highest_reviews', or 'lowest_price'.",
    )

    @model_validator(mode="after")
    def _validate_dates_and_abroad_origin(self) -> TripRequirementsInput:
        start = date.fromisoformat(self.check_in_date)
        end = date.fromisoformat(self.check_out_date)
        if end <= start:
            raise ValueError(
                f"check_out_date ({self.check_out_date}) must be strictly after check_in_date ({self.check_in_date})."
            )
        nights = (end - start).days
        if nights > 60:
            raise ValueError(f"Trip duration ({nights} nights) exceeds the 60-night limit.")
        # Validate kids ages via FamilyProfile
        FamilyProfile(adults=self.adults, kids=self.kids, kids_ages=self.kids_ages)
        if self.trip_scope == "abroad" and not self.origin_city:
            raise ValueError("origin_city is required when trip_scope is 'abroad' so flights can be searched.")
        return self

    @property
    def nights(self) -> int:
        return (date.fromisoformat(self.check_out_date) - date.fromisoformat(self.check_in_date)).days


class TripRequirementsOutput(StrictModel):
    """Structured confirmation of validated trip requirements saved to session state."""

    status: Literal["ok"] = "ok"
    trip_scope: TripScope
    region: str
    origin_city: str | None = None
    check_in_date: str
    check_out_date: str
    nights: int = Field(..., ge=1)
    adults: int
    kids: int
    kids_ages: list[int] = Field(default_factory=list)
    total_travelers: int
    max_budget_usd: float | None = None
    ranking_preference: RankingStrategy
    requires_flight_search: bool


class HotelSearchInput(StrictModel):
    """Strict input schema for multi-site regional hotel search."""

    region: str = Field(..., min_length=2, max_length=120, description="Region or city to search for family hotels.")
    check_in_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$", description="Check-in date YYYY-MM-DD.")
    check_out_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$", description="Check-out date YYYY-MM-DD.")
    adults: int = Field(..., ge=1, le=12, description="Number of adults.")
    kids: int = Field(default=0, ge=0, le=10, description="Number of kids.")
    kids_ages: list[int] = Field(default_factory=list, description="Optional ages of kids (0-17).")
    sites: list[HotelProviderSite] = Field(
        default_factory=lambda: ["Booking.com", "Agoda", "Hotels.com", "Expedia"],
        min_length=1,
        description="Hotel booking websites to query across the region.",
    )
    max_price_per_night_usd: float | None = Field(default=None, gt=0, description="Optional max nightly price cap.")
    min_review_score: float = Field(default=7.0, ge=0.0, le=10.0, description="Minimum guest review score (0-10).")
    ranking_strategy: RankingStrategy = Field(
        default="balanced_review_price",
        description="How to sort results: 'balanced_review_price', 'highest_reviews', or 'lowest_price'.",
    )

    @model_validator(mode="after")
    def _validate_range(self) -> HotelSearchInput:
        start = date.fromisoformat(self.check_in_date)
        end = date.fromisoformat(self.check_out_date)
        if end <= start:
            raise ValueError("check_out_date must be after check_in_date.")
        FamilyProfile(adults=self.adults, kids=self.kids, kids_ages=self.kids_ages)
        return self


class HotelOffer(StrictModel):
    """A single family hotel result from a specific booking provider with a direct link."""

    hotel_id: str = Field(..., min_length=2)
    hotel_name: str = Field(..., min_length=2)
    region: str
    provider_site: HotelProviderSite
    price_per_night_usd: float = Field(..., gt=0)
    total_stay_price_usd: float = Field(..., gt=0)
    review_score: float = Field(..., ge=0.0, le=10.0, description="Guest rating on a 0-10 scale.")
    review_count: int = Field(..., ge=0)
    family_amenities: list[str] = Field(default_factory=list)
    free_cancellation: bool = True
    breakfast_included: bool = False
    composite_rank_score: float = Field(
        default=0.0,
        ge=0.0,
        le=100.0,
        description="Normalized 0-100 composite score combining review rating, review volume, and price value.",
    )
    direct_link: str = Field(..., description="Verified direct https:// link to this hotel search/listing.")

    @field_validator("direct_link")
    @classmethod
    def _check_direct_link(cls, value: str) -> str:
        return _validate_https_provider_url(value)


class HotelSearchOutput(StrictModel):
    """Structured output returned by regional multi-site hotel search."""

    status: Literal["ok"] = "ok"
    data_source: Literal["live_api", "synthetic_fallback"]
    region: str
    check_in_date: str
    check_out_date: str
    nights: int = Field(..., ge=1)
    adults: int
    kids: int
    sites_searched: list[str]
    ranking_strategy: RankingStrategy
    total_results: int = Field(..., ge=0)
    hotels: list[HotelOffer]


class RankedHotelsOutput(StrictModel):
    """Structured output returned by the dedicated review-and-price ranking tool."""

    status: Literal["ok"] = "ok"
    ranking_strategy: RankingStrategy
    total_ranked: int = Field(..., ge=0)
    hotels: list[HotelOffer]


class FlightSearchInput(StrictModel):
    """Strict input schema for international round-trip family flight search."""

    origin_city: str = Field(..., min_length=2, max_length=120, description="Origin city or 3-letter IATA airport code.")
    destination_region: str = Field(..., min_length=2, max_length=120, description="Destination city, region, or IATA code.")
    departure_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$", description="Outbound flight date YYYY-MM-DD.")
    return_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$", description="Return flight date YYYY-MM-DD.")
    adults: int = Field(..., ge=1, le=12, description="Number of adult passengers.")
    kids: int = Field(default=0, ge=0, le=10, description="Number of child passengers.")
    kids_ages: list[int] = Field(default_factory=list, description="Optional child ages (0-17).")
    max_stops: int = Field(default=1, ge=0, le=2, description="Maximum layovers per direction (0=nonstop).")
    cabin_class: Literal["economy", "premium_economy", "business"] = Field(default="economy")

    @model_validator(mode="after")
    def _validate_flight_dates(self) -> FlightSearchInput:
        dep = date.fromisoformat(self.departure_date)
        ret = date.fromisoformat(self.return_date)
        if ret <= dep:
            raise ValueError("return_date must be after departure_date.")
        FamilyProfile(adults=self.adults, kids=self.kids, kids_ages=self.kids_ages)
        return self


class FlightOffer(StrictModel):
    """A single round-trip family flight option with a direct booking/search link."""

    flight_id: str = Field(..., min_length=2)
    airline: str
    origin_iata: str = Field(..., min_length=3, max_length=3)
    destination_iata: str = Field(..., min_length=3, max_length=3)
    departure_date: str
    return_date: str
    stops: int = Field(..., ge=0, le=2)
    outbound_duration_hours: float = Field(..., gt=0)
    price_per_adult_usd: float = Field(..., gt=0)
    price_per_kid_usd: float = Field(..., ge=0)
    total_family_flight_price_usd: float = Field(..., gt=0)
    provider_site: FlightProviderSite
    family_seating_included: bool = True
    direct_link: str = Field(..., description="Verified direct https:// link to view/book this flight.")

    @field_validator("direct_link")
    @classmethod
    def _check_direct_link(cls, value: str) -> str:
        return _validate_https_provider_url(value)


class FlightSearchOutput(StrictModel):
    """Structured output returned by international family flight search."""

    status: Literal["ok"] = "ok"
    data_source: Literal["live_api", "synthetic_fallback"]
    origin_iata: str
    destination_iata: str
    departure_date: str
    return_date: str
    adults: int
    kids: int
    total_results: int
    flights: list[FlightOffer]


class AbroadTripPackage(StrictModel):
    """Combined abroad family trip package pairing a ranked hotel and round-trip flight."""

    package_rank: int = Field(..., ge=1)
    tier_label: Literal["Best Overall Value", "Top-Rated Family Stay", "Most Budget-Friendly"]
    hotel: HotelOffer
    flight: FlightOffer
    combined_family_total_usd: float = Field(..., gt=0)
    within_budget: bool | None = None


class AbroadTripPackagesOutput(StrictModel):
    """Structured abroad trip comparison combining ranked hotels and flights."""

    status: Literal["ok"] = "ok"
    region: str
    origin_city: str
    check_in_date: str
    check_out_date: str
    adults: int
    kids: int
    packages: list[AbroadTripPackage]


class BookingPlanInput(StrictModel):
    """Strict input for the high-stakes HITL-gated trip booking plan lock."""

    trip_scope: TripScope
    region: str = Field(..., min_length=2)
    check_in_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    check_out_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    adults: int = Field(..., ge=1, le=12)
    kids: int = Field(default=0, ge=0, le=10)
    selected_hotel_name: str = Field(..., min_length=2)
    selected_hotel_provider: HotelProviderSite
    selected_hotel_link: str
    hotel_total_usd: float = Field(..., gt=0)
    selected_flight_airline: str | None = None
    selected_flight_link: str | None = None
    flight_total_usd: float = Field(default=0.0, ge=0.0)

    @field_validator("selected_hotel_link")
    @classmethod
    def _check_hotel_link(cls, value: str) -> str:
        return _validate_https_provider_url(value)

    @field_validator("selected_flight_link")
    @classmethod
    def _check_flight_link(cls, value: str | None) -> str | None:
        if value is not None:
            return _validate_https_provider_url(value)
        return value


class BookingPlanOutput(StrictModel):
    """Result of the HITL-gated family trip booking plan lock."""

    status: Literal["confirmed", "pending_human_confirmation", "cancelled_by_human"]
    plan_reference_id: str | None = None
    total_estimated_usd: float
    message: str
    hotel_direct_link: str
    flight_direct_link: str | None = None
