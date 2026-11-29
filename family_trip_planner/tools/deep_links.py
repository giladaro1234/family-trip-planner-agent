"""Direct booking and search link builders for major hotel and flight sites.

Every generated link is an approved ``https://`` deep link pre-populated with
the family's destination, dates, adults count, children count, and optional
child ages so parents can click straight into live availability and checkout.
"""

from __future__ import annotations

from urllib.parse import quote, urlencode

from ..schemas.models import FlightProviderSite, HotelProviderSite


def build_hotel_direct_link(
    *,
    provider_site: HotelProviderSite,
    hotel_name: str,
    region: str,
    check_in_date: str,
    check_out_date: str,
    adults: int,
    kids: int,
    kids_ages: list[int] | None = None,
) -> str:
    """Build a direct parameterized search/property URL for a hotel provider."""
    ages = kids_ages if kids_ages and len(kids_ages) == kids else [8] * kids
    query_text = f"{hotel_name} {region}".strip()

    if provider_site == "Booking.com":
        params: list[tuple[str, str]] = [
            ("ss", query_text),
            ("checkin", check_in_date),
            ("checkout", check_out_date),
            ("group_adults", str(adults)),
            ("group_children", str(kids)),
            ("no_rooms", str(max(1, (adults + kids + 3) // 4))),
        ]
        for age in ages:
            params.append(("age", str(age)))
        return f"https://www.booking.com/searchresults.html?{urlencode(params)}"

    if provider_site == "Agoda":
        params_dict = {
            "textToSearch": query_text,
            "checkIn": check_in_date,
            "checkOut": check_out_date,
            "adults": str(adults),
            "children": str(kids),
            "rooms": str(max(1, (adults + kids + 3) // 4)),
        }
        if ages:
            params_dict["childages"] = ",".join(str(a) for a in ages)
        return f"https://www.agoda.com/search?{urlencode(params_dict)}"

    if provider_site == "Hotels.com":
        params_dict = {
            "destination": query_text,
            "startDate": check_in_date,
            "endDate": check_out_date,
            "adults": str(adults),
        }
        if ages:
            params_dict["children"] = ",".join(f"1_{a}" for a in ages)
        return f"https://www.hotels.com/Hotel-Search?{urlencode(params_dict)}"

    # Expedia
    params_dict = {
        "destination": query_text,
        "startDate": check_in_date,
        "endDate": check_out_date,
        "adults": str(adults),
    }
    if ages:
        params_dict["children"] = ",".join(f"1_{a}" for a in ages)
    return f"https://www.expedia.com/Hotel-Search?{urlencode(params_dict)}"


def build_flight_direct_link(
    *,
    provider_site: FlightProviderSite,
    origin_iata: str,
    destination_iata: str,
    departure_date: str,
    return_date: str,
    adults: int,
    kids: int,
    cabin_class: str = "economy",
) -> str:
    """Build a direct parameterized round-trip family flight link."""
    orig = origin_iata.upper()
    dest = destination_iata.upper()

    if provider_site == "Google Flights":
        query = (
            f"Flights from {orig} to {dest} on {departure_date} "
            f"returning {return_date} for {adults} adults {kids} children {cabin_class}"
        )
        return f"https://www.google.com/travel/flights?{urlencode({'q': query})}"

    if provider_site == "Skyscanner":
        dep_compact = departure_date.replace("-", "")[2:]
        ret_compact = return_date.replace("-", "")[2:]
        params = {
            "adults": str(adults),
            "children": str(kids),
            "cabinclass": cabin_class,
        }
        return (
            f"https://www.skyscanner.com/transport/flights/"
            f"{quote(orig.lower())}/{quote(dest.lower())}/{dep_compact}/{ret_compact}/"
            f"?{urlencode(params)}"
        )

    # Kayak
    pax_segment = f"{adults}adults"
    if kids > 0:
        pax_segment = f"{pax_segment}/children-" + "-".join(["8"] * kids)
    return (
        f"https://www.kayak.com/flights/{quote(orig)}-{quote(dest)}/"
        f"{departure_date}/{return_date}/{pax_segment}?sort=bestflight_a"
    )
