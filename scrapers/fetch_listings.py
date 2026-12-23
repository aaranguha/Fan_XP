"""
fetch_listings.py

1. Use Ticketmaster Discovery API to find the next home game for a given team.
2. Open the TM event page in headless Chrome (Playwright) to establish a session.
3. Intercept two XHR calls:
     - services.ticketmaster.com/facets?by=section+seating... → ALL available seats (primary + resale)
     - offeradapter.ticketmaster.com/facets?by=offers&show=totalpricerange → offer → price map
4. Join offer IDs with prices.
5. Append results to data/<team>/listings.csv with a scraped_at timestamp and snapshot label.

Usage:
    python fetch_listings.py <team_slug> pre_game    ← run ~1hr before tip-off
    python fetch_listings.py <team_slug> halftime    ← run ~2min before halftime

    e.g.  python fetch_listings.py warriors pre_game
          python fetch_listings.py lakers halftime

Then run compare_snapshots.py to identify confirmed no-show seats.

Setup:
    pip install -r requirements.txt
    playwright install chromium
    Add TICKETMASTER_API_KEY to .env
"""

import paths

import base64
import json
import os
import csv
import fcntl
import random
import shutil
import sys
import time
import requests
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse
from collections import Counter
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError
from playwright_stealth import Stealth
from teams import get_team, game_dir, pre_game_csv, halftime_csv, data_dir

load_dotenv()

# ── Config ────────────────────────────────────────────────────────────────────

TM_API_KEY          = os.getenv("TICKETMASTER_API_KEY", "")
WAIT_MS             = 30000   # ms to wait after page load for all XHR calls to fire
CHROME_PROFILE_BASE = os.path.expanduser("~/.tm_chrome_profile")


# ── Seat-level place decoding ──────────────────────────────────────────────────

def _expand_places(s, pos, prefix, results):
    """Recursive helper: expand TM's compressed trie-style place strings."""
    i = pos
    while i < len(s) and s[i] not in ('[', ',', ']'):
        prefix += s[i]
        i += 1
    if i >= len(s) or s[i] in (',', ']'):
        if prefix:
            results.append(prefix)
        return i
    # s[i] == '['
    i += 1
    while i < len(s) and s[i] != ']':
        if s[i] == ',':
            i += 1
            continue
        i = _expand_places(s, i, prefix, results)
    if i < len(s) and s[i] == ']':
        i += 1
    return i


def expand_place_string(compressed):
    """Expand a compressed place string into a list of individual place strings."""
    results = []
    _expand_places(compressed, 0, '', results)
    return results


def decode_place(place_str):
    """
    Decode a single TM place string (base32 → 'section:row:seat').
    Returns (section, row, seat) or (None, None, None) on failure.
    """
    padding = (8 - len(place_str) % 8) % 8
    padded = place_str + '=' * padding
    try:
        raw = base64.b32decode(padded).decode('ascii', errors='replace')
        parts = raw.split(':')
        if len(parts) >= 3:
            return parts[0].strip(), parts[1].strip(), parts[2].strip()
    except Exception:
        pass
    return None, None, None


def _expand_seat_range(seat_from, seat_to):
    """Expand a 'seatFrom'..'seatTo' range into individual seat number strings.
    Falls back to just [seat_from] if either bound isn't a plain integer
    (e.g. general-admission or lettered seat labels)."""
    try:
        a, b = int(seat_from), int(seat_to)
        lo, hi = (a, b) if a <= b else (b, a)
        return [str(s) for s in range(lo, hi + 1)]
    except (TypeError, ValueError):
        return [str(seat_from)] if seat_from not in (None, "") else []


def build_rows_from_embedded_offers(embedded_offers, scraped_at):
    """
    Build one CSV row per seat directly from the inventory response's
    embedded offer objects (embed=offer) -- each resale offer already
    carries section, row, seatFrom/seatTo, and price together, so this
    needs no cross-referencing against a separate facets/places response.

    This is the reliable seat+price source as of ~Sept 2026 (see the
    comment in scrape_listings() for why facet-based joining broke).
    Only 'resale' offers are used, matching the secondary-market scope of
    the rest of this pipeline (parse_seats' places_facets query filters to
    the same inventoryTypes:"resale").
    """
    rows = []
    for offer in embedded_offers:
        if offer.get("inventoryType") != "resale":
            continue
        section = (offer.get("section") or "").strip()
        row     = (offer.get("row") or "").strip()
        price   = offer.get("totalPrice")
        if price is None:
            price = offer.get("listPrice")
        for seat in _expand_seat_range(offer.get("seatFrom"), offer.get("seatTo")):
            rows.append({
                "section":        section,
                "row":            row,
                "seat":           seat,
                "price_usd":      price,
                "selection_type": "resale",
                "scraped_at":     scraped_at,
            })
    return rows


def parse_seats(all_facets, places_facets, offer_price_map, scraped_at):
    """
    Build seat-level CSV rows by joining:
      - places_facets: individual seat positions (section, row, seat)
      - all_facets + offer_price_map: prices per section

    Returns one row per seat:
        section, row, seat, price_usd, selection_type, scraped_at
    """
    # Build section → cheapest {price, sel_type}
    # Try both inventory facets AND places facets — TM sometimes groups inventory
    # by type (not section), so inventory facets lack a section key. Places facets
    # always have section + offers, making them a reliable source for this join.
    section_price = {}

    def _apply_facet_prices(facets_list):
        for facet in facets_list:
            section = (facet.get("section") or "").strip()
            if not section:
                continue
            inv_type = (facet.get("inventoryTypes") or ["unknown"])[0]
            sel_type = "resale" if inv_type == "resale" else "standard"
            prices = [
                offer_price_map[oid]
                for oid in facet.get("offers", [])
                if offer_price_map.get(oid) is not None
            ]
            if not prices:
                price_ranges = (
                    facet.get("totalPriceRange")
                    or facet.get("priceRange")
                    or []
                )
                if price_ranges:
                    direct = price_ranges[0].get("min") or price_ranges[0].get("low")
                    if direct is not None:
                        prices = [direct]
            if not prices:
                direct = offer_price_map.get(f"__sec__{section}")
                if direct is not None:
                    prices = [direct]
            if prices:
                min_price = min(p for p in prices if p is not None)
                if section not in section_price or min_price < section_price[section]["price"]:
                    section_price[section] = {"price": min_price, "sel_type": sel_type}

    _apply_facet_prices(all_facets)
    _apply_facet_prices(places_facets)  # places facets always have section + offers

    # Expand places to one row per individual seat
    rows = []
    for facet in places_facets:
        section_label = (facet.get("section") or "").strip()
        for compressed in facet.get("places", []):
            for place_str in expand_place_string(compressed):
                sec, row, seat = decode_place(place_str)
                section = sec or section_label
                info = section_price.get(section, {})
                if row and seat:
                    rows.append({
                        "section":        section,
                        "row":            row,
                        "seat":           seat,
                        "price_usd":      info.get("price"),
                        "selection_type": info.get("sel_type", ""),
                        "scraped_at":     scraped_at,
                    })
    return rows


# ── Event discovery ───────────────────────────────────────────────────────────

NON_GAME_EVENT_MARKERS = (
    "not a game ticket", "club pass", "hotel package", "parking", "tailgate pass",
)


def find_next_home_game(tm_keyword: str, game_date: str | None = None, classification: str = "Basketball") -> dict:
    """
    Return the home game for the given team via TM Discovery API.
    If game_date (YYYY-MM-DD) is provided, restrict results to that day only.
    classification: 'Basketball' for NBA, 'Baseball' for MLB.
    """
    if not TM_API_KEY:
        raise RuntimeError("TICKETMASTER_API_KEY not set in .env")

    resp = requests.get(
        "https://app.ticketmaster.com/discovery/v2/events.json",
        params={
            "apikey":             TM_API_KEY,
            "keyword":            tm_keyword,
            "classificationName": classification,
            "sort":               "date,asc",
            "size":               10,
        },
        timeout=15,
    )
    resp.raise_for_status()
    events = resp.json().get("_embedded", {}).get("events", [])
    if not events:
        raise RuntimeError(f"No home game found for '{tm_keyword}' on {game_date or 'upcoming dates'}.")

    # Filter by localDate if provided — avoids UTC midnight rollover issues
    if game_date:
        events = [
            e for e in events
            if e.get("dates", {}).get("start", {}).get("localDate") == game_date
        ]
        if not events:
            raise RuntimeError(f"No home game found for '{tm_keyword}' on {game_date}.")

    # TM lists paid add-ons as separate same-day events under the team's
    # keyword (confirmed live: Steelers "1933 Club Pass (NOT A GAME TICKET)"
    # was picked over the real game on 2026-09-13 and again queued for
    # 09-27; Raiders "Official Hotel Packages" on 09-13). Their resale pages
    # have no seat inventory, so drop them before choosing.
    events = [
        e for e in events
        if not any(m in e.get("name", "").lower() for m in NON_GAME_EVENT_MARKERS)
    ]
    if not events:
        raise RuntimeError(f"Only non-game add-on events found for '{tm_keyword}' on {game_date or 'upcoming dates'}.")

    # Filter out G-League affiliates
    keyword_lower = tm_keyword.lower()
    for event in events:
        if event.get("name", "").lower().startswith(keyword_lower):
            return event
    return events[0]


# ── Browser scraping ──────────────────────────────────────────────────────────

def _team_profile_path(team_slug: str) -> str:
    """
    Return a per-team profile directory seeded from the shared logged-in profile.
    Each team gets its own copy so multiple browsers don't conflict on the same dir.
    """
    shared = os.path.join(CHROME_PROFILE_BASE, "shared")
    team_path = os.path.join(CHROME_PROFILE_BASE, team_slug)
    if os.path.isdir(shared) and not os.path.isdir(team_path):
        print(f"  [browser] Copying shared profile → {team_path}")
        shutil.copytree(shared, team_path)
    elif not os.path.isdir(team_path):
        os.makedirs(team_path, exist_ok=True)
    return team_path


def launch_browser_session(team_slug: str):
    """
    Launch a persistent browser session using a per-team copy of the shared
    logged-in TM profile. Each team has its own profile dir to avoid conflicts.
    Returns (pw, ctx, page). Caller must call close_browser_session() when done.
    """
    pw = sync_playwright().start()
    chrome_profile = _team_profile_path(team_slug)
    headless = sys.platform != "darwin" or os.getenv("HEADLESS_BROWSER", "0") == "1"
    print(f"  [browser] profile={chrome_profile}  headless={headless}")
    ctx = pw.chromium.launch_persistent_context(
        chrome_profile,
        channel="chrome",
        headless=headless,
        args=["--disable-blink-features=AutomationControlled"],
        viewport={"width": 1280, "height": 800},
        locale="en-US",
        timezone_id="America/New_York",
    )
    page = ctx.new_page()
    Stealth().apply_stealth_sync(page)
    return pw, ctx, page


def close_browser_session(pw, ctx) -> None:
    ctx.close()
    pw.stop()


# Max real Chrome windows scraping at once on this machine, across every
# per-team subprocess. Each NFL game runs as its own process, so on a 1 PM
# Sunday 7-9 of them reach their halftime scrape within the same few minutes
# and all open a full (non-headless) Chrome at once; the runner can't load
# that many TM pages together and Page.goto times out -- 7-8 teams lost their
# halftime snapshot on 9/27, 10/4 and 10/11 (runs 36287218818, 37198112276,
# 38135994235). Jitter and goto retries only spread the collisions out; this
# caps them. Extra scrapes wait for a slot instead (each holds one ~1 min).
#
# A cap of 3 was load-tested clean (smoke-test.yml, parallel=9) but still
# lost 6 of 7 teams sharing an exact 1:00 PM ET kickoff on the first real
# 11-home-game Sunday under it (2026-10-18, run 39116865407: eagles, browns,
# patriots, colts, buccaneers, falcons all hit the same Page.goto 45s
# timeout the cap was meant to prevent; only 1 of the 7 got through). The
# smoke test re-loads one already-warm event page N times, which is cheaper
# than N distinct cold TM pages competing for this one Mac's CPU/network --
# 3 real concurrent cold loads is apparently still more than this machine
# reliably handles. Lowered to 2 real Chrome windows at once.
BROWSER_SLOTS          = int(os.getenv("BROWSER_SLOTS", "2"))
BROWSER_SLOT_MAX_WAIT_S = 20 * 60
SLOT_DIR               = os.path.join(CHROME_PROFILE_BASE, ".slots")


@contextmanager
def browser_slot(label: str = ""):
    """Hold one of BROWSER_SLOTS machine-wide browser slots for the duration.
    Uses fcntl file locks, which the OS releases if the holder dies, so a
    crashed scrape can never leave a slot stuck. After BROWSER_SLOT_MAX_WAIT_S
    it proceeds anyway rather than lose the snapshot entirely."""
    os.makedirs(SLOT_DIR, exist_ok=True)
    start = time.monotonic()
    announced = False
    while True:
        for i in range(BROWSER_SLOTS):
            fh = open(os.path.join(SLOT_DIR, f"slot{i}.lock"), "w")
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                fh.close()
                continue
            waited = time.monotonic() - start
            if announced:
                print(f"  [slot] {label} got browser slot {i} after {waited:.0f}s")
            try:
                yield
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)
                fh.close()
            return
        if time.monotonic() - start > BROWSER_SLOT_MAX_WAIT_S:
            print(f"  [slot] {label} waited {BROWSER_SLOT_MAX_WAIT_S // 60} min for a browser slot -- proceeding without one")
            yield
            return
        if not announced:
            print(f"  [slot] all {BROWSER_SLOTS} browser slots busy -- {label} waiting...")
            announced = True
        time.sleep(random.uniform(2, 4))


def _goto_with_retry(page, url: str, timeout: int = 60000, retries: int = 3, ready=None) -> None:
    """
    page.goto() with a few retries on a bare navigation timeout.
    A cluster of teams re-navigating for their halftime scrape within the
    same short jitter window (see nfl_run_game.py's ht_jitter) overloads the
    single runner machine's several simultaneous real (non-headless) Chrome
    instances enough that a plain page load can time out with no bot-block
    involved -- confirmed live 2026-09-27 (run 36287218818, 8 teams) and
    again 2026-10-04 (run 37198112276, 7 teams sharing a 1 PM ET kickoff).
    The first fix (2 retries, fixed 5s backoff) wasn't enough: every
    contending team hits this loop within the same few seconds and backs
    off by the same fixed amount, so they stay in lockstep and keep
    re-colliding on every retry instead of spreading apart. Backoff is now
    randomized (and widened) so contending teams desynchronize across
    retries, and one more retry is added for extra headroom under a full
    13-game Sunday slate.

    That second fix still wasn't enough on its own -- recurred a third time
    2026-10-11 (run 38135994235, 7 teams). Retrying harder can't fully fix a
    problem that's really about how many teams start navigating at once; see
    nfl_run_game.py's ht_jitter (widened 90s -> 240s) for the actual thinning
    of concurrent halftime browser launches, and browser_slot() above (added
    2026-10-14) for the hard concurrency cap that followed.

    Recurred a fourth time anyway 2026-10-18 (run 39116865407, 6 of 7 teams
    sharing a 1:00 PM ET kickoff) *despite* that cap -- even a capped 2-3
    real concurrent cold page loads on this one Mac can genuinely take
    longer than 45s, with no bot-block or stuck page involved (every
    contending team's log showed the same bare `Timeout 45000ms exceeded`
    after exhausting all retries). 45s was simply too tight a margin for a
    real, cold TM page load competing for this machine's CPU/network with
    its slot-mates, however few; raised to 60s so a genuinely-slow-but-
    still-loading page gets to finish instead of being killed mid-load.

    The actual root cause (found 2026-10-26): the timeout was on the page's
    full "load" event, which also waits for TM's ad/analytics/tracker
    requests -- and on a busy Sunday those don't finish. The 10/18 Browns log
    shows the inventory and places XHRs *captured* during the halftime load,
    then the scrape thrown away anyway on `Timeout ... waiting until "load"`.
    So navigation now waits only for "domcontentloaded" (the caller then
    waits WAIT_MS for the XHRs), and a timeout is not fatal once `ready()`
    says the data we need has already arrived.
    """
    for attempt in range(retries + 1):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=timeout)
            return
        except PlaywrightTimeoutError:
            if ready is not None and ready():
                print("  [goto] page never finished loading, but the listings request "
                      "was already captured -- continuing with it.")
                return
            if attempt == retries:
                raise
            backoff_ms = random.randint(5000, 20000)
            print(f"  [goto] navigation timed out — retrying ({attempt + 1}/{retries}) "
                  f"after {backoff_ms // 1000}s...")
            page.wait_for_timeout(backoff_ms)


def scrape_listings(event_url: str, max_retries: int = 1, team_slug: str = "default", session=None, save_endpoints_path: str | None = None) -> tuple[list[dict], dict, list[dict], list[dict]]:
    """
    Load the TM event page, intercept three XHR calls:
      - services.ticketmaster.com full-inventory facets → ALL available seats (primary + resale)
      - offeradapter price facets → offer_id → price map
      - services.ticketmaster.com places facets → individual seat rows/numbers

    Pass session=(pw, ctx, page) to reuse an existing browser (keeps cookies warm).
    If session is None, a new browser is launched and closed after scraping.

    Returns:
        (facets, offer_price_map, places_facets, embedded_offers)
        facets          — list of raw facet dicts, one per listing group
        offer_price_map — {offer_id: price_usd}
        places_facets   — list of raw places facet dicts (contains encoded seat data)
        embedded_offers — list of full offer objects (section, row, seatFrom,
                          seatTo, price) embedded in the inventory response via
                          embed=offer. This is the reliable seat+price source
                          -- see build_rows_from_embedded_offers().
    """
    offer_price_map: dict[str, float] = {}
    owns_browser = session is None

    slot = ExitStack()
    if owns_browser:
        slot.enter_context(browser_slot(team_slug))
        try:
            pw, ctx, page = launch_browser_session(team_slug)
        except BaseException:
            slot.close()
            raise
    else:
        pw, ctx, page = session

    try:
        # Capture three endpoints:
        #   inventory — services.ticketmaster.com facets with section+seating (all seats)
        #   pricing   — offeradapter facets with by=offers (offer→price map)
        #   places    — services.ticketmaster.com facets with compress=places (individual seats)
        captured = {"inventory": None, "pricing": None, "places": None}

        def on_request(req):
            url = req.url
            # Log ALL ticketmaster-related XHR/fetch requests for debugging
            if any(d in url for d in ["ticketmaster.com", "livenation.com", "offeradapter"]) \
                    and req.resource_type in ("xhr", "fetch"):
                print(f"  [tm-req] {url[:160]}")
            # Inventory: TM services/offeradapter facets endpoint
            _is_tm_facets = ("services.ticketmaster.com" in url or "offeradapter.ticketmaster.com" in url) and "facets" in url
            if _is_tm_facets \
                    and not captured["inventory"] \
                    and ("section" in url or "inventory" in url.lower()) \
                    and "compress=places" not in url \
                    and "by=offers" not in url:
                captured["inventory"] = {"url": url, "headers": dict(req.headers)}
                print(f"  [captured] inventory: {url[:120]}")
            # Pricing: TM services/offeradapter facets with by=offers (captures price range)
            elif not captured["pricing"] \
                    and _is_tm_facets \
                    and "by=offers" in url.lower():
                captured["pricing"] = {"url": url, "headers": dict(req.headers)}
                print(f"  [captured] pricing: {url[:120]}")
            # Places: seat-level row/seat data
            elif "services.ticketmaster.com" in url and "facets" in url \
                    and "compress=places" in url \
                    and not captured["places"]:
                captured["places"] = {"url": url, "headers": dict(req.headers)}
                print(f"  [captured] places: {url[:120]}")

        page.on("request", on_request)

        def human_browse(pg):
            """Simulate natural browsing: random scrolls and short pauses."""
            try:
                for _ in range(random.randint(2, 4)):
                    pg.mouse.move(random.randint(200, 1000), random.randint(200, 600))
                    pg.wait_for_timeout(random.randint(400, 900))
                    pg.evaluate(f"window.scrollBy(0, {random.randint(100, 400)})")
                    pg.wait_for_timeout(random.randint(600, 1400))
            except Exception:
                pass

        def is_bot_blocked(pg) -> bool:
            title = pg.title().lower()
            url   = pg.url.lower()
            return (
                "browsing activity has been paused" in title
                or "block.json" in url
                or "access denied" in title
                or pg.query_selector("text=Your Browsing Activity Has Been Paused") is not None
            )

        try:
            print(f"  Loading: {event_url}")
            _goto_with_retry(page, event_url, ready=lambda: captured["inventory"] is not None)
            human_browse(page)
            page.wait_for_timeout(WAIT_MS)

            if is_bot_blocked(page):
                raise RuntimeError("TM bot block detected — IP flagged. Try again later or re-run tm_login.py.")

            # Retry up to max_retries times if inventory XHR wasn't captured
            for attempt in range(max_retries):
                if captured["inventory"]:
                    break
                print(f"  Page title: {page.title()!r}  URL: {page.url[:100]}")
                print(f"  No inventory request captured — retrying in 15s... (attempt {attempt + 1}/{max_retries})")
                page.wait_for_timeout(random.randint(10000, 20000))
                captured["inventory"] = None
                captured["pricing"]   = None
                captured["places"]    = None
                _goto_with_retry(page, event_url, ready=lambda: captured["inventory"] is not None)
                human_browse(page)
                page.wait_for_timeout(WAIT_MS)
                if is_bot_blocked(page):
                    raise RuntimeError("TM bot block detected on retry — IP flagged.")

            if not captured["inventory"]:
                # Save screenshot + page title so we can diagnose what TM showed
                try:
                    title = page.title()
                    print(f"  Page title at failure: {title}")
                    print(f"  Final URL: {page.url}")
                    shot_path = f"/tmp/tm_failure_{team_slug}.png"
                    page.screenshot(path=shot_path)
                    print(f"  Screenshot saved: {shot_path}")
                    # Also save to data dir if it exists
                    import pathlib
                    data_shot = pathlib.Path(paths.games_dir("mlb", team_slug)) / "tm_failure.png"
                    if data_shot.parent.exists():
                        page.screenshot(path=str(data_shot))
                        print(f"  Screenshot also saved: {data_shot}")
                except Exception as shot_err:
                    print(f"  Screenshot failed: {shot_err}")
                raise RuntimeError(
                    "No inventory request captured after retry — TM may have changed their page."
                )

            # Optionally persist the captured XHR endpoint URLs + headers for later reuse
            if save_endpoints_path and captured["inventory"]:
                endpoints_data = {
                    "inventory": captured["inventory"],
                    "pricing":   captured["pricing"],
                    "places":    captured["places"],
                }
                os.makedirs(os.path.dirname(save_endpoints_path), exist_ok=True)
                with open(save_endpoints_path, "w", encoding="utf-8") as _f:
                    json.dump(endpoints_data, _f, indent=2)
                print(f"  Endpoints saved → {save_endpoints_path}")

            def browser_fetch(url: str, headers: dict) -> dict:
                resp = page.request.get(url, headers=headers)
                return resp.json()

            # Fetch all available seats (single call, no pagination needed)
            inv = captured["inventory"]
            inventory_data = browser_fetch(inv["url"], inv["headers"])
            all_facets = inventory_data.get("facets", [])
            total_seats = sum(f.get("count", 0) for f in all_facets)
            print(f"  Found {len(all_facets)} listing groups covering {total_seats} seats.")

            # TM's inventory URL requests embed=offer, which returns full offer
            # objects (section, row, seatFrom/seatTo, price) in _embedded.offer.
            # As of ~Sept 2026 TM stopped putting a "section" field directly on
            # facets/places facets (they're now grouped by offer id / shape
            # instead), which silently broke price-to-seat joining everywhere
            # else in this file -- embedded_offers is the reliable source now;
            # see build_rows_from_embedded_offers().
            embedded_offers = inventory_data.get("_embedded", {}).get("offer", [])

            # Build offer→price map
            # Try intercepted pricing URL first; if not captured, construct one from inventory URL
            pricing_sources = []
            if captured["pricing"]:
                pricing_sources.append(("intercepted", captured["pricing"]["url"], captured["pricing"]["headers"]))
            # Always also try a constructed pricing URL derived from the inventory URL
            try:
                parsed = urlparse(inv["url"])
                params = parse_qs(parsed.query, keep_blank_values=True)
                pricing_params = {k: v for k, v in params.items()
                                  if k.lower() not in ("by", "show", "compress", "includewithoutseat")}
                pricing_params["by"] = ["offers"]
                pricing_params["show"] = ["totalpricerange"]
                pricing_query = urlencode({k: v[0] for k, v in pricing_params.items()})
                constructed_url = urlunparse(parsed._replace(query=pricing_query))
                pricing_sources.append(("constructed", constructed_url, inv["headers"]))
            except Exception as _e:
                print(f"  Warning: could not build pricing URL: {_e}")

            for _src, _url, _hdrs in pricing_sources:
                if offer_price_map:
                    break  # already got prices from a previous source
                try:
                    pricing_data = browser_fetch(_url, _hdrs)
                    _count_before = len(offer_price_map)
                    for facet in pricing_data.get("facets", []):
                        price_ranges = (
                            facet.get("totalPriceRange")
                            or facet.get("priceRange")
                            or []
                        )
                        price = None
                        if price_ranges:
                            price = price_ranges[0].get("min") or price_ranges[0].get("low")
                        if price is None:
                            price = facet.get("listPrice") or facet.get("price")
                        for offer_id in facet.get("offers", []):
                            offer_price_map[offer_id] = price
                        sec = (facet.get("section") or "").strip()
                        if sec and price is not None:
                            sentinel = f"__sec__{sec}"
                            if sentinel not in offer_price_map or price < offer_price_map[sentinel]:
                                offer_price_map[sentinel] = price
                    added = len(offer_price_map) - _count_before
                    print(f"  [{_src} pricing] {added} offers/sections priced from {_url[:80]}")
                except Exception as e:
                    print(f"  Warning: could not fetch {_src} price data: {e}")

            if not offer_price_map:
                print("  Warning: no pricing data found — prices will be empty.")

            # Fetch seat-level places data
            all_places_facets = []
            if captured["places"]:
                try:
                    pl = captured["places"]
                    places_data = browser_fetch(pl["url"], pl["headers"])
                    all_places_facets = places_data.get("facets", [])
                    total_place_seats = sum(f.get("count", 0) for f in all_places_facets)
                    print(f"  Places endpoint: {len(all_places_facets)} groups, {total_place_seats} seats with row/seat data.")
                except Exception as e:
                    print(f"  Warning: could not fetch places data: {e}")
            else:
                print("  Warning: no places request captured — seat numbers will not be available.")

        finally:
            # Always remove the listener so it doesn't accumulate on reused pages
            page.remove_listener("request", on_request)

    finally:
        if owns_browser:
            try:
                ctx.close()
                pw.stop()
            finally:
                slot.close()

    print(f"  Price map built for {len(offer_price_map)} offers.")
    return all_facets, offer_price_map, all_places_facets, embedded_offers


def refresh_endpoints(page, event_url: str, endpoints_path: str) -> bool:
    """
    Navigate to the TM event URL with the existing browser session to capture
    fresh XHR endpoint URLs + auth headers, then save them to endpoints_path.

    Call this a few minutes before the halftime scrape so the saved endpoints
    are fresh when scrape_from_endpoints() runs.

    Returns True on success (inventory captured), False otherwise.
    """
    captured = {"inventory": None, "pricing": None, "places": None}

    def on_request(req):
        url = req.url
        if "services.ticketmaster.com" in url and "facets" in url \
                and not captured["inventory"] \
                and ("section" in url or "inventory" in url.lower()) \
                and "compress=places" not in url \
                and "by=offers" not in url:
            captured["inventory"] = {"url": url, "headers": dict(req.headers)}
        elif not captured["pricing"] \
                and ("offeradapter" in url or "services.ticketmaster.com" in url) \
                and "facets" in url \
                and ("by=offers" in url or "totalpricerange" in url or "offer" in url.lower()):
            captured["pricing"] = {"url": url, "headers": dict(req.headers)}
        elif "services.ticketmaster.com" in url and "facets" in url \
                and "compress=places" in url \
                and not captured["places"]:
            captured["places"] = {"url": url, "headers": dict(req.headers)}

    page.on("request", on_request)
    try:
        page.goto(event_url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(WAIT_MS)
    finally:
        page.remove_listener("request", on_request)

    if not captured["inventory"]:
        return False

    endpoints_data = {
        "inventory": captured["inventory"],
        "pricing":   captured["pricing"],
        "places":    captured["places"],
    }
    os.makedirs(os.path.dirname(endpoints_path), exist_ok=True)
    with open(endpoints_path, "w", encoding="utf-8") as f:
        json.dump(endpoints_data, f, indent=2)
    return True


def scrape_from_endpoints(page, endpoints_path: str, scraped_at: str) -> tuple[list[dict], dict, list[dict], list[dict]]:
    """
    Re-fetch TM inventory data using previously saved XHR endpoint URLs + headers.
    No page navigation — uses page.request.get() to call the APIs directly.
    This avoids re-loading the event URL and triggering TM bot detection.

    Args:
        page            — Playwright page object (must be in an active session)
        endpoints_path  — Path to endpoints.json saved by scrape_listings()
        scraped_at      — ISO timestamp string for logging

    Returns:
        (all_facets, offer_price_map, places_facets, embedded_offers) — same shape as scrape_listings()
    """
    print(f"  [direct] Loading saved endpoints from {endpoints_path}")
    with open(endpoints_path, "r", encoding="utf-8") as f:
        endpoints = json.load(f)

    def direct_fetch(url: str, headers: dict) -> dict:
        resp = page.request.get(url, headers=headers)
        return resp.json()

    # Inventory facets
    inv = endpoints.get("inventory")
    if not inv:
        raise RuntimeError("endpoints.json missing 'inventory' key — cannot scrape.")
    inventory_data = direct_fetch(inv["url"], inv["headers"])
    all_facets = inventory_data.get("facets", [])
    total_seats = sum(f.get("count", 0) for f in all_facets)
    print(f"  [direct] Found {len(all_facets)} listing groups covering {total_seats} seats.")
    embedded_offers = inventory_data.get("_embedded", {}).get("offer", [])

    # Offer → price map — try saved pricing URL then a constructed one from inventory URL
    offer_price_map: dict[str, float] = {}
    pricing_sources = []
    pr = endpoints.get("pricing")
    if pr:
        pricing_sources.append(("saved", pr["url"], pr["headers"]))
    try:
        parsed = urlparse(inv["url"])
        params = parse_qs(parsed.query, keep_blank_values=True)
        pricing_params = {k: v for k, v in params.items()
                          if k.lower() not in ("by", "show", "compress", "includewithoutseat")}
        pricing_params["by"] = ["offers"]
        pricing_params["show"] = ["totalpricerange"]
        pricing_query = urlencode({k: v[0] for k, v in pricing_params.items()})
        constructed_url = urlunparse(parsed._replace(query=pricing_query))
        pricing_sources.append(("constructed", constructed_url, inv["headers"]))
    except Exception as _e:
        print(f"  [direct] Warning: could not build pricing URL: {_e}")

    for _src, _url, _hdrs in pricing_sources:
        if offer_price_map:
            break
        try:
            pricing_data = direct_fetch(_url, _hdrs)
            _count_before = len(offer_price_map)
            for facet in pricing_data.get("facets", []):
                price_ranges = (
                    facet.get("totalPriceRange")
                    or facet.get("priceRange")
                    or []
                )
                price = None
                if price_ranges:
                    price = price_ranges[0].get("min") or price_ranges[0].get("low")
                if price is None:
                    price = facet.get("listPrice") or facet.get("price")
                for offer_id in facet.get("offers", []):
                    offer_price_map[offer_id] = price
                sec = (facet.get("section") or "").strip()
                if sec and price is not None:
                    sentinel = f"__sec__{sec}"
                    if sentinel not in offer_price_map or price < offer_price_map[sentinel]:
                        offer_price_map[sentinel] = price
            added = len(offer_price_map) - _count_before
            print(f"  [direct {_src} pricing] {added} offers/sections priced")
        except Exception as e:
            print(f"  [direct] Warning: could not fetch {_src} price data: {e}")

    if not offer_price_map:
        print("  [direct] Warning: no pricing data found — prices will be empty.")

    # Places facets (seat-level row/seat data)
    all_places_facets = []
    pl = endpoints.get("places")
    if pl:
        try:
            places_data = direct_fetch(pl["url"], pl["headers"])
            all_places_facets = places_data.get("facets", [])
            total_place_seats = sum(f.get("count", 0) for f in all_places_facets)
            print(f"  [direct] Places endpoint: {len(all_places_facets)} groups, {total_place_seats} seats with row/seat data.")
        except Exception as e:
            print(f"  [direct] Warning: could not fetch places data: {e}")
    else:
        print("  [direct] Warning: no places endpoint saved — seat numbers will not be available.")

    print(f"  [direct] Price map built for {len(offer_price_map)} offers.")
    return all_facets, offer_price_map, all_places_facets, embedded_offers


# ── Parsing / output ──────────────────────────────────────────────────────────

def parse_facet(facet: dict, offer_price_map: dict, scraped_at: str) -> list[dict]:
    """
    Convert a full-inventory facet entry into one CSV row per offer_id.
    Each facet = one listing group (section + inventory type + set of seats).
    """
    section   = (facet.get("section") or "").strip()
    quantity  = facet.get("count", 0)
    inv_type  = (facet.get("inventoryTypes") or ["unknown"])[0]
    sel_type  = "resale" if inv_type == "resale" else "standard"
    offer_ids = facet.get("offers", [])

    rows = []
    section_fallback_price = offer_price_map.get(f"__sec__{section}")
    for offer_id in offer_ids:
        price = offer_price_map.get(offer_id)
        if price is None:
            price = section_fallback_price
        rows.append({
            "offer_id":       offer_id,
            "section":        section,
            "quantity":       quantity,
            "price_usd":      price,
            "selection_type": sel_type,
            "scraped_at":     scraped_at,
        })
    return rows


def save_csv(rows: list[dict], path: str) -> None:
    """Append rows to CSV, writing header only on first run."""
    if not rows:
        print("No rows to save.")
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    file_exists = os.path.isfile(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        if not file_exists:
            writer.writeheader()
        writer.writerows(rows)



def print_summary(event: dict, rows: list[dict], output_csv: str) -> None:
    if not rows:
        print("No listings found.")
        return

    prices   = [r["price_usd"] for r in rows if r.get("price_usd") is not None]
    sections = [r["section"]   for r in rows if r.get("section")]
    types    = Counter(r.get("selection_type", "") for r in rows)
    top5     = Counter(sections).most_common(5)
    # seat-level schema has one row per seat; offer-level uses quantity field
    seat_level = rows and "seat" in rows[0]
    total_seats = len(rows) if seat_level else sum(r.get("quantity", 0) for r in rows if r.get("quantity"))

    name    = event.get("name", "Game")
    game_dt = event.get("dates", {}).get("start", {}).get("localDate", "?")
    venue   = event.get("_embedded", {}).get("venues", [{}])[0].get("name", "Arena")

    print()
    print("=" * 54)
    print(f"  {name}")
    print(f"  {venue}  |  {game_dt}")
    print("=" * 54)
    label = "seats" if seat_level else "listings"
    print(f"  Total {label}: {total_seats}")
    print(f"  Resale: {types.get('resale', 0)}  |  Standard: {types.get('standard', 0)}")
    if prices:
        print(f"  Price range:   ${min(prices):.0f} – ${max(prices):.0f}")
        print(f"  Median price:  ${sorted(prices)[len(prices) // 2]:.0f}")
    print()
    print("  Top sections by count:")
    for section, count in top5:
        print(f"    Section {section:<8} {count} {label}")
    print()
    print(f"  Saved to: {output_csv}")
    print("=" * 54)


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    valid_snapshots = ("pre_game", "halftime")
    if len(sys.argv) != 3 or sys.argv[2] not in valid_snapshots:
        print("Usage: python fetch_listings.py <team_slug> [pre_game|halftime]")
        print("  e.g. python fetch_listings.py warriors pre_game")
        sys.exit(1)

    team     = get_team(sys.argv[1])
    snapshot = sys.argv[2]

    scraped_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"[{scraped_at}] Team: {team['slug']}  |  Snapshot: {snapshot}")
    print(f"Finding next home game...")

    event   = find_next_home_game(team["tm_keyword"])
    name    = event.get("name", "Game")
    game_dt = event.get("dates", {}).get("start", {}).get("localDate", "?")
    url     = event.get("url")
    print(f"Found: {name}  ({game_dt})")

    gdir       = game_dir(team["slug"], game_dt, name)
    output_csv = pre_game_csv(gdir) if snapshot == "pre_game" else halftime_csv(gdir)
    os.makedirs(gdir, exist_ok=True)

    if not url:
        raise RuntimeError("Event has no URL in TM Discovery API response.")

    print(f"\nScraping listings from Ticketmaster...")
    facets, offer_price_map, places_facets = scrape_listings(url)

    if places_facets:
        rows = parse_seats(facets, places_facets, offer_price_map, scraped_at)
    else:
        rows = []
        for f in facets:
            rows.extend(parse_facet(f, offer_price_map, scraped_at))
    save_csv(rows, output_csv)
    print_summary(event, rows, output_csv)


if __name__ == "__main__":
    main()
