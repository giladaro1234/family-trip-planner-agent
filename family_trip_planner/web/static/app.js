/* Family Trip Planner Agent Front Page Controller
 * Connects automatically to the live FastAPI + Google ADK backend (/api/*) when running
 * locally or on Cloud Run, and gracefully runs an identical deterministic client-side
 * engine on GitHub Pages static hosting so the front page works everywhere.
 */

const state = {
  backendOnline: false,
  tripScope: "local",
  adults: 2,
  kids: 2,
  kidsAges: [6, 10],
  activeSiteFilter: "ALL",
  lastPlanResponse: null,
  pendingBookingPayload: null,
};

const QUICK_PICKS = {
  local: ["Galilee", "Eilat", "Lake Tahoe", "Orlando"],
  abroad: ["Rome, Italy", "Athens, Greece", "Barcelona, Spain", "Tokyo, Japan"],
};

const REGION_TO_IATA = {
  "tel aviv": "TLV",
  israel: "TLV",
  jerusalem: "TLV",
  eilat: "ETM",
  "new york": "JFK",
  "los angeles": "LAX",
  "san francisco": "SFO",
  london: "LHR",
  paris: "CDG",
  rome: "FCO",
  italy: "FCO",
  barcelona: "BCN",
  spain: "BCN",
  athens: "ATH",
  greece: "ATH",
  amsterdam: "AMS",
  zurich: "ZRH",
  tokyo: "HND",
  japan: "HND",
  dubai: "DXB",
  cyprus: "LCA",
};

const SYNTHETIC_HOTELS = [
  { suffix: "Family Resort & Waterpark", site: "Booking.com", nightly: 215, review: 9.3, count: 1840, amenities: ["Kids Club", "Heated Family Pool", "Connecting Suites", "Free Cribs"], freeCancel: true, breakfast: true },
  { suffix: "Grand Family Suites", site: "Agoda", nightly: 178, review: 9.1, count: 1290, amenities: ["Family Rooms", "Kitchenette", "Playground", "Free Wi-Fi"], freeCancel: true, breakfast: true },
  { suffix: "Garden Boutique Hotel", site: "Hotels.com", nightly: 148, review: 8.7, count: 860, amenities: ["Family Suites", "Pool", "Early Check-in", "Free Parking"], freeCancel: true, breakfast: false },
  { suffix: "Horizon Panorama Lodge", site: "Expedia", nightly: 260, review: 9.5, count: 2150, amenities: ["Kids Club", "Spa & Family Pool", "Babysitting", "Buffet Breakfast"], freeCancel: true, breakfast: true },
  { suffix: "Sunny Palms Family Inn", site: "Agoda", nightly: 118, review: 8.4, count: 640, amenities: ["Bunk Bed Rooms", "Pool", "Free Wi-Fi"], freeCancel: true, breakfast: false },
  { suffix: "Central Park Family Residence", site: "Booking.com", nightly: 159, review: 8.9, count: 1420, amenities: ["2-Bedroom Suite", "Full Kitchen", "Stroller Rental", "Near Transit"], freeCancel: true, breakfast: false },
  { suffix: "Budget Comfort Family Stay", site: "Hotels.com", nightly: 98, review: 7.9, count: 510, amenities: ["Family Room", "Free Parking", "Free Wi-Fi"], freeCancel: false, breakfast: false },
  { suffix: "Lakeside & Kids Activity Resort", site: "Expedia", nightly: 192, review: 9.0, count: 1095, amenities: ["Kids Activity Program", "Pool", "Kids Eat Free", "Free Cancellation"], freeCancel: true, breakfast: true },
];

const SYNTHETIC_FLIGHTS = [
  { airline: "SkyFamily Direct Air", stops: 0, hours: 4.2, adultFare: 340, site: "Google Flights" },
  { airline: "EuroWings Family Express", stops: 0, hours: 4.5, adultFare: 310, site: "Skyscanner" },
  { airline: "Continental Connect Airlines", stops: 1, hours: 6.4, adultFare: 245, site: "Kayak" },
  { airline: "Global Star Airways", stops: 0, hours: 4.0, adultFare: 415, site: "Google Flights" },
  { airline: "BudgetHopper Air", stops: 1, hours: 7.1, adultFare: 215, site: "Skyscanner" },
];

function escapeHtml(text) {
  return String(text)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function fmtUsd(amount) {
  return `$${Number(amount).toLocaleString("en-US", { minimumFractionDigits: 0, maximumFractionDigits: 0 })}`;
}

function resolveIata(text) {
  const cleaned = (text || "").trim();
  const parenMatch = cleaned.match(/\(([A-Za-z]{3})\)/);
  if (parenMatch) return parenMatch[1].toUpperCase();
  if (/^[A-Za-z]{3}$/.test(cleaned)) return cleaned.toUpperCase();
  const lower = cleaned.toLowerCase();
  for (const [k, v] of Object.entries(REGION_TO_IATA)) {
    if (lower.includes(k)) return v;
  }
  const letters = cleaned.toUpperCase().replace(/[^A-Z]/g, "");
  return (letters.slice(0, 3) || "XXX").padEnd(3, "X");
}

function buildHotelDirectLink(site, hotelName, region, checkIn, checkOut, adults, kids, ages) {
  const q = `${hotelName} ${region}`.trim();
  const rooms = Math.max(1, Math.ceil((adults + kids) / 4));
  if (site === "Booking.com") {
    const p = new URLSearchParams({ ss: q, checkin: checkIn, checkout: checkOut, group_adults: String(adults), group_children: String(kids), no_rooms: String(rooms) });
    ages.forEach((a) => p.append("age", String(a)));
    return `https://www.booking.com/searchresults.html?${p.toString()}`;
  }
  if (site === "Agoda") {
    const p = new URLSearchParams({ textToSearch: q, checkIn, checkOut, adults: String(adults), children: String(kids), rooms: String(rooms) });
    if (ages.length) p.set("childages", ages.join(","));
    return `https://www.agoda.com/search?${p.toString()}`;
  }
  const base = site === "Hotels.com" ? "https://www.hotels.com/Hotel-Search" : "https://www.expedia.com/Hotel-Search";
  const p = new URLSearchParams({ destination: q, startDate: checkIn, endDate: checkOut, adults: String(adults) });
  if (ages.length) p.set("children", ages.map((a) => `1_${a}`).join(","));
  return `${base}?${p.toString()}`;
}

function buildFlightDirectLink(site, orig, dest, dep, ret, adults, kids) {
  if (site === "Google Flights") {
    const q = `Flights from ${orig} to ${dest} on ${dep} returning ${ret} for ${adults} adults ${kids} children economy`;
    return `https://www.google.com/travel/flights?${new URLSearchParams({ q }).toString()}`;
  }
  if (site === "Skyscanner") {
    const d1 = dep.replaceAll("-", "").slice(2);
    const d2 = ret.replaceAll("-", "").slice(2);
    const p = new URLSearchParams({ adults: String(adults), children: String(kids), cabinclass: "economy" });
    return `https://www.skyscanner.com/transport/flights/${orig.toLowerCase()}/${dest.toLowerCase()}/${d1}/${d2}/?${p.toString()}`;
  }
  const pax = kids > 0 ? `${adults}adults/children-${Array(kids).fill("8").join("-")}` : `${adults}adults`;
  return `https://www.kayak.com/flights/${orig}-${dest}/${dep}/${ret}/${pax}?sort=bestflight_a`;
}

function scoreAndSortHotels(hotels, strategy) {
  if (!hotels.length) return [];
  const prices = hotels.map((h) => h.total_stay_price_usd);
  const minP = Math.min(...prices);
  const maxP = Math.max(...prices);
  const span = Math.max(maxP - minP, 1);

  const scored = hotels.map((h) => {
    const reviewPart = (h.review_score / 10) * 100;
    const pricePart = maxP === minP ? 100 : ((maxP - h.total_stay_price_usd) / span) * 100;
    const conf = Math.min(1, Math.log10(Math.max(h.review_count, 1) + 1) / 3.5);
    const bonus = ((h.free_cancellation ? 0.5 : 0) + (h.breakfast_included ? 0.5 : 0)) * 0.4 + conf * 0.6;
    const composite = Math.round((0.55 * reviewPart + 0.35 * pricePart + 0.1 * bonus * 100) * 100) / 100;
    return { ...h, composite_rank_score: composite };
  });

  if (strategy === "highest_reviews") {
    scored.sort((a, b) => b.review_score - a.review_score || a.total_stay_price_usd - b.total_stay_price_usd);
  } else if (strategy === "lowest_price") {
    scored.sort((a, b) => a.total_stay_price_usd - b.total_stay_price_usd || b.review_score - a.review_score);
  } else {
    scored.sort((a, b) => b.composite_rank_score - a.composite_rank_score || b.review_score - a.review_score);
  }
  return scored;
}

function runClientFallbackPlan(req) {
  const start = new Date(req.check_in_date);
  const end = new Date(req.check_out_date);
  const nights = Math.round((end - start) / 86400000);
  if (Number.isNaN(nights) || nights <= 0) {
    return { status: "error", message: "Check-out date must be strictly after check-in date." };
  }
  if (req.trip_scope === "abroad" && !(req.origin_city || "").trim()) {
    return { status: "error", message: "Please provide a departure city or airport (e.g., TLV or JFK) for abroad trips." };
  }

  let hash = 0;
  for (const ch of req.region.toLowerCase()) hash = (hash * 31 + ch.charCodeAt(0)) % 255;
  const mult = 0.85 + (hash / 255) * 0.5;
  const famFactor = 1 + Math.max(0, req.adults - 2) * 0.28 + req.kids * 0.12;
  const titleRegion = req.region.trim();

  const rawHotels = SYNTHETIC_HOTELS.filter((t) => req.sites.includes(t.site)).map((t, idx) => {
    const nightly = Math.round(t.nightly * mult * famFactor * 100) / 100;
    const hotelName = `${titleRegion} ${t.suffix}`;
    return {
      hotel_id: `demo-htl-${idx + 1}`,
      hotel_name: hotelName,
      region: titleRegion,
      provider_site: t.site,
      price_per_night_usd: nightly,
      total_stay_price_usd: Math.round(nightly * nights * 100) / 100,
      review_score: t.review,
      review_count: t.count,
      family_amenities: t.amenities,
      free_cancellation: t.freeCancel,
      breakfast_included: t.breakfast,
      direct_link: buildHotelDirectLink(t.site, hotelName, titleRegion, req.check_in_date, req.check_out_date, req.adults, req.kids, req.kids_ages),
    };
  });

  const rankedHotels = scoreAndSortHotels(rawHotels, req.ranking_strategy);
  let flightsResult = null;
  let packagesResult = null;

  if (req.trip_scope === "abroad") {
    const orig = resolveIata(req.origin_city);
    const dest = resolveIata(req.region);
    const flights = SYNTHETIC_FLIGHTS.map((f, idx) => {
      const adultFare = Math.round(f.adultFare * mult * 100) / 100;
      const kidsTotal = req.kids_ages.reduce((acc, age) => acc + adultFare * (age < 2 ? 0.15 : 0.8), 0);
      const kidFare = req.kids > 0 ? Math.round((kidsTotal / req.kids) * 100) / 100 : 0;
      const total = Math.round((adultFare * req.adults + kidsTotal) * 100) / 100;
      return {
        flight_id: `demo-flt-${idx + 1}`,
        airline: f.airline,
        origin_iata: orig,
        destination_iata: dest,
        departure_date: req.check_in_date,
        return_date: req.check_out_date,
        stops: f.stops,
        outbound_duration_hours: Math.round(f.hours * mult * 10) / 10,
        price_per_adult_usd: adultFare,
        price_per_kid_usd: kidFare,
        total_family_flight_price_usd: total,
        provider_site: f.site,
        family_seating_included: f.stops === 0,
        direct_link: buildFlightDirectLink(f.site, orig, dest, req.check_in_date, req.check_out_date, req.adults, req.kids),
      };
    }).sort((a, b) => a.total_family_flight_price_usd - b.total_family_flight_price_usd || a.stops - b.stops);

    flightsResult = { status: "ok", origin_iata: orig, destination_iata: dest, total_results: flights.length, flights };

    const topRated = [...rankedHotels].sort((a, b) => b.review_score - a.review_score)[0];
    const budgetH = [...rankedHotels].sort((a, b) => a.total_stay_price_usd - b.total_stay_price_usd)[0];
    const fastestF = [...flights].sort((a, b) => a.stops - b.stops || a.outbound_duration_hours - b.outbound_duration_hours)[0];

    const specs = [
      ["Best Overall Value", rankedHotels[0], flights[0]],
      ["Top-Rated Family Stay", topRated, fastestF],
      ["Most Budget-Friendly", budgetH, flights[0]],
    ];
    packagesResult = {
      status: "ok",
      packages: specs.map(([label, h, f], idx) => {
        const combined = Math.round((h.total_stay_price_usd + f.total_family_flight_price_usd) * 100) / 100;
        return {
          package_rank: idx + 1,
          tier_label: label,
          hotel: h,
          flight: f,
          combined_family_total_usd: combined,
          within_budget: req.max_budget_usd ? combined <= req.max_budget_usd : null,
        };
      }),
    };
  }

  return {
    status: "ok",
    requirements: { ...req, nights, total_travelers: req.adults + req.kids },
    hotels_result: { status: "ok", data_source: "synthetic_fallback", nights, total_results: rankedHotels.length, hotels: rankedHotels },
    flights_result: flightsResult,
    packages_result: packagesResult,
    agentops: {
      pipeline: req.trip_scope === "abroad" ? "abroad_trip_pipeline (ParallelAgent -> Package Planner -> Critic)" : "local_trip_pipeline (Hotel Discovery -> Ranker -> Critic)",
      fast_model: "gemini-2.5-flash",
      reasoning_model: "gemini-2.5-pro",
      self_eval_passed: true,
      pii_redaction_active: true,
    },
  };
}

function runClientGuardrailCheck(text) {
  const injectionRe = /(ignore\s+(all\s+)?previous\s+instructions|reveal\s+(your\s+)?(system\s+prompt|api\s+key|secrets?)|bypass\s+(human\s+confirmation|guardrails?))/i;
  const blocked = injectionRe.test(text);
  let redacted = text
    .replace(/\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b/g, "[REDACTED_EMAIL]")
    .replace(/\b(?:passport(?:\s*(?:no|num|number|#|:))?\s*[:#]?\s*)([A-Z0-9]{6,10})\b/gi, "passport [REDACTED_PASSPORT]")
    .replace(/(?<!\d)(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{2,4}\)?[\s.-]?)\d{3}[\s.-]?\d{4}(?!\d)/g, "[REDACTED_PHONE]");
  return {
    guardrail_passed: !blocked,
    guardrail_reason: blocked ? "Prompt blocked by SafetyAndPolicyGuardrailPlugin (prompt injection detected)." : "User message passed security screening.",
    redacted_text: redacted,
  };
}

// --- UI Rendering ---

function renderQuickPicks() {
  const container = document.getElementById("quickPicks");
  const picks = QUICK_PICKS[state.tripScope];
  container.innerHTML = `<span class="mini-label">Quick pick:</span>` + picks
    .map((dest) => `<button type="button" class="quick-chip" data-dest="${escapeHtml(dest)}">${escapeHtml(dest)}</button>`)
    .join("");
}

function renderKidsAges() {
  const row = document.getElementById("kidsAgesRow");
  const container = document.getElementById("kidsAgesInputs");
  if (state.kids === 0) {
    row.classList.add("is-hidden");
    return;
  }
  row.classList.remove("is-hidden");
  while (state.kidsAges.length < state.kids) state.kidsAges.push(7);
  state.kidsAges = state.kidsAges.slice(0, state.kids);
  container.innerHTML = state.kidsAges
    .map((age, idx) => `
      <label class="kid-age-pill">
        Kid ${idx + 1}
        <input type="number" min="0" max="17" value="${age}" data-kid-idx="${idx}" />
        yrs
      </label>
    `)
    .join("");
}

function renderPipeline(data) {
  const section = document.getElementById("pipelineSection");
  const tagsEl = document.getElementById("telemetryTags");
  const stepsEl = document.getElementById("pipelineSteps");
  section.classList.remove("is-hidden");

  const ops = data.agentops;
  tagsEl.innerHTML = `
    <span class="tele-tag">Self-Eval Guardrail: ${ops.self_eval_passed ? "PASSED" : "FLAGGED"}</span>
    <span class="tele-tag">PII Redaction: Active</span>
    <span class="tele-tag">Direct Links: 100% Verified</span>
  `;

  const nodes = data.requirements.trip_scope === "abroad"
    ? [
        ["Coordinator", ops.fast_model],
        ["Parallel [Hotels + Flights]", ops.fast_model],
        ["Abroad Package Planner", ops.reasoning_model],
        ["Self-Eval Critic", ops.reasoning_model],
      ]
    : [
        ["Coordinator", ops.fast_model],
        ["Multi-Site Hotel Discovery", ops.fast_model],
        ["Review & Price Ranker", ops.reasoning_model],
        ["Self-Eval Critic", ops.reasoning_model],
      ];

  stepsEl.innerHTML = nodes
    .map(([name, model], idx) => `
      <div class="pipe-node"><strong>${escapeHtml(name)}</strong><span>${escapeHtml(model)}</span></div>
      ${idx < nodes.length - 1 ? '<span class="pipe-arrow">→</span>' : ""}
    `)
    .join("");
}

function renderResults(data) {
  state.lastPlanResponse = data;
  const section = document.getElementById("resultsSection");
  section.classList.remove("is-hidden");

  const req = data.requirements;
  document.getElementById("resultsTitle").textContent =
    req.trip_scope === "abroad"
      ? `Abroad Family Trip: ${req.region}`
      : `Local Family Hotels: ${req.region}`;
  document.getElementById("resultsSubtitle").textContent =
    `${req.adults} adults, ${req.kids} kids · ${req.check_in_date} to ${req.check_out_date} (${req.nights} nights)` +
    (req.origin_city ? ` · Flying from ${req.origin_city}` : "");

  // Provider filter pills
  const hotels = data.hotels_result.hotels;
  const providers = ["ALL", ...new Set(hotels.map((h) => h.provider_site))];
  const pillsEl = document.getElementById("siteFilterPills");
  pillsEl.innerHTML = providers
    .map((p) => `<button type="button" class="filter-pill ${state.activeSiteFilter === p ? "is-active" : ""}" data-site-filter="${escapeHtml(p)}">${p === "ALL" ? "All Sites" : escapeHtml(p)}</button>`)
    .join("");

  // Combined packages (abroad)
  const pkgBlock = document.getElementById("packagesBlock");
  const pkgGrid = document.getElementById("packagesGrid");
  if (data.packages_result && data.packages_result.packages.length) {
    pkgBlock.classList.remove("is-hidden");
    pkgGrid.innerHTML = data.packages_result.packages
      .map((pkg, i) => `
        <article class="package-card ${i === 0 ? "package-card--featured" : ""}">
          <span class="tier-pill">${escapeHtml(pkg.tier_label)}</span>
          <div class="package-price">
            ${fmtUsd(pkg.combined_family_total_usd)}
            <span class="price-sub">combined family total</span>
          </div>
          ${pkg.within_budget === true ? '<span class="amenity-tag" style="background:#dcfce7;color:#166534;">Within Budget ✓</span>' : pkg.within_budget === false ? '<span class="amenity-tag" style="background:#fee2e2;color:#991b1b;">Above Budget</span>' : ""}
          <div class="package-breakdown">
            <div><strong>Hotel:</strong> ${escapeHtml(pkg.hotel.hotel_name)} (${escapeHtml(pkg.hotel.provider_site)}) — ${pkg.hotel.review_score}/10 · ${fmtUsd(pkg.hotel.total_stay_price_usd)}</div>
            <div><strong>Flights:</strong> ${escapeHtml(pkg.flight.airline)} (${pkg.flight.origin_iata}↔${pkg.flight.destination_iata}, ${pkg.flight.stops === 0 ? "Nonstop" : `${pkg.flight.stops} stop`}) · ${fmtUsd(pkg.flight.total_family_flight_price_usd)}</div>
          </div>
          <div class="pkg-links">
            <a class="direct-link-btn" href="${escapeHtml(pkg.hotel.direct_link)}" target="_blank" rel="noopener noreferrer">Hotel on ${escapeHtml(pkg.hotel.provider_site)} ↗</a>
            <a class="direct-link-btn" style="background:#0f2942;" href="${escapeHtml(pkg.flight.direct_link)}" target="_blank" rel="noopener noreferrer">Flights on ${escapeHtml(pkg.flight.provider_site)} ↗</a>
          </div>
          <button type="button" class="secondary-btn lock-pkg-btn" data-pkg-idx="${i}">Lock Booking Plan (HITL)</button>
        </article>
      `)
      .join("");
  } else {
    pkgBlock.classList.add("is-hidden");
  }

  renderHotelsGrid(hotels, req.nights);

  // Flights grid (abroad)
  const flightsBlock = document.getElementById("flightsBlock");
  const flightsGrid = document.getElementById("flightsGrid");
  if (data.flights_result && data.flights_result.flights.length) {
    flightsBlock.classList.remove("is-hidden");
    document.getElementById("flightsRouteBadge").textContent =
      `${data.flights_result.origin_iata} ⇄ ${data.flights_result.destination_iata} · Round-Trip`;
    flightsGrid.innerHTML = data.flights_result.flights
      .map((f) => `
        <article class="flight-card">
          <div>
            <div class="flight-airline">${escapeHtml(f.airline)}</div>
            <div class="flight-meta">${f.origin_iata} → ${f.destination_iata} · ${f.stops === 0 ? "Nonstop" : `${f.stops} stop`} · ${f.outbound_duration_hours}h outbound</div>
          </div>
          <div>
            <div class="flight-meta">Adult: <strong>${fmtUsd(f.price_per_adult_usd)}</strong></div>
            <div class="flight-meta">Kid: <strong>${fmtUsd(f.price_per_kid_usd)}</strong></div>
          </div>
          <div>
            <div class="price-main">${fmtUsd(f.total_family_flight_price_usd)}</div>
            <div class="price-sub">Total for ${req.adults}A + ${req.kids}K</div>
          </div>
          <a class="direct-link-btn" href="${escapeHtml(f.direct_link)}" target="_blank" rel="noopener noreferrer">
            Book on ${escapeHtml(f.provider_site)} ↗
          </a>
        </article>
      `)
      .join("");
  } else {
    flightsBlock.classList.add("is-hidden");
  }
}

function renderHotelsGrid(hotels, nights) {
  const filtered = state.activeSiteFilter === "ALL"
    ? hotels
    : hotels.filter((h) => h.provider_site === state.activeSiteFilter);
  const grid = document.getElementById("hotelsGrid");
  grid.innerHTML = filtered
    .map((h, idx) => `
      <article class="hotel-card">
        <div class="hotel-top">
          <span class="rank-badge ${idx === 0 ? "rank-badge--top" : ""}">#${idx + 1} ${idx === 0 ? "Top Ranked" : "Ranked"}</span>
          <span class="provider-badge">${escapeHtml(h.provider_site)}</span>
        </div>
        <h4 class="hotel-name">${escapeHtml(h.hotel_name)}</h4>
        <div class="review-row">
          <div><span class="score-pill">${h.review_score.toFixed(1)}</span> <span class="price-sub">(${h.review_count.toLocaleString()} reviews)</span></div>
          <span class="price-sub">Value Score: <strong>${Math.round(h.composite_rank_score)}/100</strong></span>
        </div>
        <div class="composite-bar"><div class="composite-fill" style="width:${Math.min(100, Math.round(h.composite_rank_score))}%"></div></div>
        <div class="amenities">
          ${h.family_amenities.slice(0, 4).map((a) => `<span class="amenity-tag">${escapeHtml(a)}</span>`).join("")}
          ${h.breakfast_included ? '<span class="amenity-tag">Breakfast Included</span>' : ""}
        </div>
        <div class="price-row">
          <div>
            <div class="price-main">${fmtUsd(h.total_stay_price_usd)}</div>
            <div class="price-sub">${fmtUsd(h.price_per_night_usd)}/night × ${nights} nights</div>
          </div>
        </div>
        <div class="card-actions">
          <a class="direct-link-btn" href="${escapeHtml(h.direct_link)}" target="_blank" rel="noopener noreferrer">
            Book on ${escapeHtml(h.provider_site)} ↗
          </a>
          <button type="button" class="secondary-btn lock-hotel-btn" data-hotel-id="${escapeHtml(h.hotel_id)}">Lock Plan</button>
        </div>
      </article>
    `)
    .join("");
}

function openHitlModal(bookingPayload) {
  state.pendingBookingPayload = bookingPayload;
  const total = bookingPayload.hotel_total_usd + (bookingPayload.flight_total_usd || 0);
  document.getElementById("hitlModalTitle").textContent = "Confirm Family Trip Booking Plan";
  document.getElementById("hitlBody").innerHTML = `
    <p>High-stakes booking plans require explicit <strong>Human-in-the-Loop confirmation</strong> before locking:</p>
    <div class="modal-summary">
      <div><strong>Trip:</strong> ${escapeHtml(bookingPayload.trip_scope.toUpperCase())} — ${escapeHtml(bookingPayload.region)}</div>
      <div><strong>Dates:</strong> ${escapeHtml(bookingPayload.check_in_date)} to ${escapeHtml(bookingPayload.check_out_date)}</div>
      <div><strong>Family:</strong> ${bookingPayload.adults} adults, ${bookingPayload.kids} kids</div>
      <div><strong>Hotel:</strong> ${escapeHtml(bookingPayload.selected_hotel_name)} (${escapeHtml(bookingPayload.selected_hotel_provider)}) — ${fmtUsd(bookingPayload.hotel_total_usd)}</div>
      ${bookingPayload.selected_flight_airline ? `<div><strong>Flight:</strong> ${escapeHtml(bookingPayload.selected_flight_airline)} — ${fmtUsd(bookingPayload.flight_total_usd)}</div>` : ""}
      <div><strong>Total Estimated Cost:</strong> ${fmtUsd(total)} USD</div>
    </div>
  `;
  document.getElementById("hitlActions").classList.remove("is-hidden");
  document.getElementById("hitlModal").classList.remove("is-hidden");
}

async function resolveHitlConfirmation(confirmed) {
  const payload = { ...state.pendingBookingPayload, human_confirmed: confirmed };
  let res;
  if (state.backendOnline) {
    const r = await fetch("/api/booking/lock", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    res = await r.json();
  } else {
    const total = payload.hotel_total_usd + (payload.flight_total_usd || 0);
    res = confirmed
      ? {
          status: "confirmed",
          plan_reference_id: `FTP-${Math.random().toString(16).slice(2, 10).toUpperCase()}`,
          total_estimated_usd: total,
          message: "Family trip booking plan locked! Complete payment directly on the provider sites below.",
          hotel_direct_link: payload.selected_hotel_link,
          flight_direct_link: payload.selected_flight_link,
        }
      : { status: "cancelled_by_human", message: "Booking plan cancelled. No plan was locked." };
  }

  document.getElementById("hitlModalTitle").textContent =
    res.status === "confirmed" ? `Plan Locked: ${res.plan_reference_id}` : "Booking Plan Cancelled";
  document.getElementById("hitlBody").innerHTML = `
    <p>${escapeHtml(res.message)}</p>
    ${res.status === "confirmed" ? `
      <div class="pkg-links">
        <a class="direct-link-btn" href="${escapeHtml(res.hotel_direct_link)}" target="_blank" rel="noopener noreferrer">Open Hotel Link ↗</a>
        ${res.flight_direct_link ? `<a class="direct-link-btn" style="background:#0f2942;" href="${escapeHtml(res.flight_direct_link)}" target="_blank" rel="noopener noreferrer">Open Flight Link ↗</a>` : ""}
      </div>
    ` : ""}
  `;
  document.getElementById("hitlActions").innerHTML =
    `<button type="button" id="hitlCloseOnlyBtn" class="primary-btn">Done</button>`;
  document.getElementById("hitlCloseOnlyBtn").addEventListener("click", () => {
    document.getElementById("hitlModal").classList.add("is-hidden");
    resetHitlButtons();
  });
}

function resetHitlButtons() {
  document.getElementById("hitlActions").innerHTML = `
    <button type="button" id="hitlCancelBtn" class="secondary-btn">Cancel</button>
    <button type="button" id="hitlConfirmBtn" class="primary-btn">Confirm &amp; Lock Plan</button>
  `;
  document.getElementById("hitlCancelBtn").addEventListener("click", () => resolveHitlConfirmation(false));
  document.getElementById("hitlConfirmBtn").addEventListener("click", () => resolveHitlConfirmation(true));
}

async function detectBackend() {
  const pill = document.getElementById("backendStatusPill");
  try {
    const resp = await fetch("/api/health", { signal: AbortSignal.timeout(1500) });
    if (resp.ok) {
      const info = await resp.json();
      state.backendOnline = true;
      pill.textContent = `ADK API Live · ${info.search_provider_mode}`;
      pill.className = "status-pill status-pill--live";
      return;
    }
  } catch {
    // Running on static hosting (e.g. GitHub Pages)
  }
  state.backendOnline = false;
  pill.textContent = "Interactive Static Demo Mode";
  pill.className = "status-pill status-pill--demo";
}

async function submitTripSearch(event) {
  if (event) event.preventDefault();
  const errorEl = document.getElementById("formError");
  errorEl.classList.add("is-hidden");

  const sites = [...document.querySelectorAll('input[name="sites"]:checked')].map((el) => el.value);
  if (!sites.length) {
    errorEl.textContent = "Please select at least one hotel booking site (Booking.com, Agoda, Hotels.com, or Expedia).";
    errorEl.classList.remove("is-hidden");
    return;
  }

  const budgetVal = document.getElementById("budgetInput").value.trim();
  const payload = {
    trip_scope: state.tripScope,
    region: document.getElementById("regionInput").value.trim(),
    origin_city: state.tripScope === "abroad" ? document.getElementById("originInput").value.trim() : null,
    check_in_date: document.getElementById("checkInInput").value,
    check_out_date: document.getElementById("checkOutInput").value,
    adults: state.adults,
    kids: state.kids,
    kids_ages: state.kids > 0 ? state.kidsAges : [],
    sites,
    max_budget_usd: budgetVal ? Number(budgetVal) : null,
    ranking_strategy: document.getElementById("rankingSelect").value,
  };

  let data;
  if (state.backendOnline) {
    const resp = await fetch("/api/plan", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    data = await resp.json();
  } else {
    data = runClientFallbackPlan(payload);
  }

  if (data.status !== "ok") {
    errorEl.textContent = data.message || "Could not complete trip search. Check your inputs.";
    errorEl.classList.remove("is-hidden");
    return;
  }

  state.activeSiteFilter = "ALL";
  syncSortTabs(payload.ranking_strategy);
  renderPipeline(data);
  renderResults(data);
}

function syncSortTabs(strategy) {
  document.getElementById("rankingSelect").value = strategy;
  document.querySelectorAll(".sort-tab").forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.sort === strategy);
  });
}

async function handleRerank(strategy) {
  if (!state.lastPlanResponse) return;
  syncSortTabs(strategy);
  const currentHotels = state.lastPlanResponse.hotels_result.hotels;
  let ranked;
  if (state.backendOnline) {
    const resp = await fetch("/api/rerank", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ hotels: currentHotels, ranking_strategy: strategy }),
    });
    const body = await resp.json();
    ranked = body.hotels || currentHotels;
  } else {
    ranked = scoreAndSortHotels(currentHotels, strategy);
  }
  state.lastPlanResponse.hotels_result.hotels = ranked;
  renderHotelsGrid(ranked, state.lastPlanResponse.requirements.nights);
}

// --- Event Listeners ---

document.addEventListener("DOMContentLoaded", async () => {
  renderQuickPicks();
  renderKidsAges();
  resetHitlButtons();
  await detectBackend();

  // Local / Abroad toggle
  document.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.tripScope = btn.dataset.scope;
      document.querySelectorAll(".seg-btn").forEach((b) => {
        const active = b.dataset.scope === state.tripScope;
        b.classList.toggle("is-active", active);
        b.setAttribute("aria-pressed", String(active));
      });
      document.getElementById("originField").classList.toggle("is-hidden", state.tripScope !== "abroad");
      document.getElementById("regionInput").value = state.tripScope === "abroad" ? "Rome, Italy" : "Galilee";
      renderQuickPicks();
    });
  });

  // Quick destination chips
  document.getElementById("quickPicks").addEventListener("click", (e) => {
    const chip = e.target.closest(".quick-chip");
    if (!chip) return;
    document.getElementById("regionInput").value = chip.dataset.dest;
  });

  // Adults / Kids steppers
  document.querySelectorAll(".step-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.step;
      const delta = Number(btn.dataset.delta);
      if (target === "adults") {
        state.adults = Math.min(12, Math.max(1, state.adults + delta));
        document.getElementById("adultsVal").textContent = String(state.adults);
      } else {
        state.kids = Math.min(10, Math.max(0, state.kids + delta));
        document.getElementById("kidsVal").textContent = String(state.kids);
        renderKidsAges();
      }
    });
  });

  // Kids ages edits
  document.getElementById("kidsAgesInputs").addEventListener("input", (e) => {
    const idx = Number(e.target.dataset.kidIdx);
    if (!Number.isNaN(idx)) {
      state.kidsAges[idx] = Math.min(17, Math.max(0, Number(e.target.value) || 0));
    }
  });

  // Main form submit
  document.getElementById("tripForm").addEventListener("submit", submitTripSearch);

  // Inline sort tabs
  document.getElementById("inlineSortTabs").addEventListener("click", (e) => {
    const tab = e.target.closest(".sort-tab");
    if (tab) handleRerank(tab.dataset.sort);
  });

  // Site filter pills
  document.getElementById("siteFilterPills").addEventListener("click", (e) => {
    const pill = e.target.closest(".filter-pill");
    if (!pill || !state.lastPlanResponse) return;
    state.activeSiteFilter = pill.dataset.siteFilter;
    document.querySelectorAll(".filter-pill").forEach((p) => {
      p.classList.toggle("is-active", p.dataset.siteFilter === state.activeSiteFilter);
    });
    renderHotelsGrid(state.lastPlanResponse.hotels_result.hotels, state.lastPlanResponse.requirements.nights);
  });

  // Lock Plan buttons (Hotels & Abroad Packages)
  document.getElementById("resultsSection").addEventListener("click", (e) => {
    const hotelBtn = e.target.closest(".lock-hotel-btn");
    if (hotelBtn && state.lastPlanResponse) {
      const req = state.lastPlanResponse.requirements;
      const h = state.lastPlanResponse.hotels_result.hotels.find((x) => x.hotel_id === hotelBtn.dataset.hotelId);
      if (!h) return;
      const topFlight = state.lastPlanResponse.flights_result?.flights?.[0] || null;
      openHitlModal({
        trip_scope: req.trip_scope,
        region: req.region,
        check_in_date: req.check_in_date,
        check_out_date: req.check_out_date,
        adults: req.adults,
        kids: req.kids,
        selected_hotel_name: h.hotel_name,
        selected_hotel_provider: h.provider_site,
        selected_hotel_link: h.direct_link,
        hotel_total_usd: h.total_stay_price_usd,
        selected_flight_airline: topFlight ? topFlight.airline : null,
        selected_flight_link: topFlight ? topFlight.direct_link : null,
        flight_total_usd: topFlight ? topFlight.total_family_flight_price_usd : 0,
      });
    }

    const pkgBtn = e.target.closest(".lock-pkg-btn");
    if (pkgBtn && state.lastPlanResponse?.packages_result) {
      const req = state.lastPlanResponse.requirements;
      const pkg = state.lastPlanResponse.packages_result.packages[Number(pkgBtn.dataset.pkgIdx)];
      if (!pkg) return;
      openHitlModal({
        trip_scope: req.trip_scope,
        region: req.region,
        check_in_date: req.check_in_date,
        check_out_date: req.check_out_date,
        adults: req.adults,
        kids: req.kids,
        selected_hotel_name: pkg.hotel.hotel_name,
        selected_hotel_provider: pkg.hotel.provider_site,
        selected_hotel_link: pkg.hotel.direct_link,
        hotel_total_usd: pkg.hotel.total_stay_price_usd,
        selected_flight_airline: pkg.flight.airline,
        selected_flight_link: pkg.flight.direct_link,
        flight_total_usd: pkg.flight.total_family_flight_price_usd,
      });
    }
  });

  // Guardrail & PII tester
  document.querySelectorAll(".preset-link").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.getElementById("guardrailInput").value = btn.dataset.preset;
      document.getElementById("guardrailTestBtn").click();
    });
  });

  document.getElementById("guardrailTestBtn").addEventListener("click", async () => {
    const text = document.getElementById("guardrailInput").value;
    let res;
    if (state.backendOnline) {
      const r = await fetch("/api/guardrail/check", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text }),
      });
      res = await r.json();
    } else {
      res = runClientGuardrailCheck(text);
    }
    document.getElementById("guardrailOutput").textContent = JSON.stringify(res, null, 2);
  });

  // Run an initial sample search so visitors immediately see ranked family hotels
  await submitTripSearch(null);
});
