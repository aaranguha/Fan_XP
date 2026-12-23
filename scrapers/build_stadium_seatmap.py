"""
build_stadium_seatmap.py

Turns a team's data/venues/nfl/{slug}/seatmap_extract.json + arena_full.svg into the
interactive seat-map page, drawn exactly like Ticketmaster's: their arena art, their own
section outlines and labels (blue = has open seats), click a section to see its real seats.

Usage:
    python3 build_stadium_seatmap.py <team_slug>

Output:
    docs/nfl_{slug}_seatmap.html
"""

import paths

import json
import os
import re
import sys

from nfl_teams import NFL_TEAMS
from generate_nfl_story import NFL_COLORS, NFL_ARENAS


def darken(hex_color: str, factor: float = 0.55) -> str:
    hex_color = hex_color.lstrip("#")
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (0, 2, 4))
    r, g, b = (max(0, int(c * factor)) for c in (r, g, b))
    return f"#{r:02x}{g:02x}{b:02x}"


def main():
    if len(sys.argv) != 2:
        print("Usage: python3 build_stadium_seatmap.py <team_slug>")
        sys.exit(1)
    slug = sys.argv[1]

    if slug not in NFL_TEAMS:
        print(f"ERROR: unknown team slug '{slug}'")
        sys.exit(1)

    extract_path = f"{paths.venue_dir('nfl', slug)}/seatmap_extract.json"
    arena_path = f"{paths.venue_dir('nfl', slug)}/arena_full.svg"
    if not os.path.isfile(extract_path) or not os.path.isfile(arena_path):
        print(f"ERROR: missing {extract_path} or {arena_path}. "
              f"Run fetch_geometry.py then extract_stadium_geo.py for {slug} first.")
        sys.exit(1)

    extract = json.load(open(extract_path))
    FULL_JSON = json.dumps({"secs": extract["secs"]}, separators=(",", ":"))
    META_JSON = json.dumps(
        {"tiers": extract["tiers"], "centroids": extract["centroids"], "hulls": extract.get("hulls", {}),
         "outlines": extract.get("outlines", [])},
        separators=(",", ":"),
    )

    using_real_data = extract.get("data_source") == "real"
    if using_real_data:
        subline = (
            f"Confirmed empty seats from the {extract.get('game_date', 'most recent')} game. "
            f"Tap a blue section to zoom in and see the exact open seats."
        )
        cart_note = "Built from real confirmed no-shows — claiming a seat sends a real request."
        legend_dot_label = "Empty &mdash; confirmed no-show"
    else:
        subline = (
            "This team hasn't had a home game yet, so these are illustrative open seats, "
            "not confirmed no-shows. Tap a blue section to zoom in."
        )
        cart_note = "Built from real seat data, but availability shown is a preview — claiming a seat still sends a real request."
        legend_dot_label = "Empty &mdash; preview only"

    # Different venues' seating bowls have genuinely different real-world
    # proportions (Lambeau Field's bowl is much closer to square/portrait
    # than Levi's Stadium's), but the page's map area is always a landscape
    # box — fitting the viewBox tightly to each bowl's own aspect ratio just
    # makes portrait-shaped venues render as a tall, narrow, letterboxed
    # shape inside that landscape box. Instead, fit to the content with
    # padding, then pad the *shorter* axis further so every venue's frame
    # ends up the same landscape aspect ratio as the page's map area.
    TARGET_ASPECT = 10240 / 7680  # 1.333 — matches the map area's own box

    xs = [p[0] for dots in extract["secs"].values() for p in dots]
    ys = [p[1] for dots in extract["secs"].values() for p in dots]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    pad_x = (max_x - min_x) * 0.16
    pad_y = (max_y - min_y) * 0.16
    vb_x, vb_w = min_x - pad_x, (max_x - min_x) + pad_x * 2
    vb_y, vb_h = min_y - pad_y, (max_y - min_y) + pad_y * 2

    cx, cy = vb_x + vb_w / 2, vb_y + vb_h / 2
    if vb_w / vb_h < TARGET_ASPECT:
        vb_w = vb_h * TARGET_ASPECT
    else:
        vb_h = vb_w / TARGET_ASPECT
    vb_x, vb_y = cx - vb_w / 2, cy - vb_h / 2

    # The ticket's mini-map keeps this tight crop around the seats.
    MINI_VIEWBOX_ATTR = f"{vb_x:.1f} {vb_y:.1f} {vb_w:.1f} {vb_h:.1f}"

    # Ticketmaster frames the whole 10240x7680 map canvas (their art is drawn for exactly that box),
    # so the overview shows the full canvas too -- identical framing to TM's own seat map.
    if extract.get("outlines"):
        vb_x, vb_y, vb_w, vb_h = 0, 0, 10240, 7680
    full_vb = {
        "x": round(vb_x, 1), "y": round(vb_y, 1),
        "w": round(vb_w, 1), "h": round(vb_h, 1),
    }
    FULL_VB_JSON = json.dumps(full_vb, separators=(",", ":"))
    VIEWBOX_ATTR = f"{full_vb['x']} {full_vb['y']} {full_vb['w']} {full_vb['h']}"

    arena_raw = open(arena_path, encoding="utf-8").read()
    inner = re.sub(r'^\s*<svg[^>]*>', '', arena_raw)
    inner = re.sub(r'</svg>\s*$', '', inner)
    ARENA_INNER = inner

    # Use the full tm_keyword ("San Francisco 49ers") rather than title-casing
    # the slug — slug.title() mangles "49ers" into "49Ers".
    team_name = NFL_TEAMS[slug]["tm_keyword"]
    arena_name = NFL_ARENAS.get(slug, "")
    city = NFL_TEAMS[slug].get("city", "")
    team_color = NFL_COLORS.get(slug, "#aa0000")
    team_color_dark = darken(team_color)

    HTML = """<!DOCTYPE html>
<meta charset="utf-8">
<title>Second Half Seats</title>
<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
<link rel="manifest" href="manifest.webmanifest">
<meta name="theme-color" content="#e8e9ec">
<link rel="icon" href="icons/icon-192.png">
<link rel="apple-touch-icon" href="icons/apple-touch-icon.png">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="Fan XP">
<meta name="mobile-web-app-capable" content="yes">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap" rel="stylesheet">
<style>
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0}
:root{
  --bg:#e8e9ec;
  --surface:#ffffff;
  --surface-sunken:#f1f2f5;
  --border:#dcdfe4;
  --text:#1c1e22;
  --muted:#6b7280;
  --muted-dim:#9aa0ab;
  --brand:#1454c9;
  --good:#0f8b6c;
  --font:'Inter',system-ui,-apple-system,sans-serif;
  --team:__TEAM_COLOR__;
  --team-dark:__TEAM_COLOR_DARK__;
  --gray-dot:#c7cbd3;
  --sec-standard:#2f66e0;
  --sec-premium:#a9c0ef;
  /* Ticketmaster seat-map colors */
  --tm-blue:#026cdf;
  --tm-blue-hover:#024ea3;
  --tm-label-on:#ffffff;
  --tm-label-off:#404040;
}
html,body{background:var(--bg);color:var(--text);font-family:var(--font);height:100%;-webkit-font-smoothing:antialiased;}
body{min-height:100vh;}
button{font-family:inherit;cursor:pointer;border:none;background:none;}
:focus-visible{outline:2px solid var(--brand);outline-offset:2px}
@media (prefers-reduced-motion: reduce){*{animation-duration:.001ms !important;transition-duration:.001ms !important;}}

#topbar{
  position:sticky;top:0;z-index:30;display:flex;align-items:center;justify-content:space-between;gap:16px;
  padding:14px 26px;background:rgba(255,255,255,.94);backdrop-filter:blur(10px);border-bottom:1px solid var(--border);
}
#eventinfo h1{font-size:1.05rem;font-weight:800;letter-spacing:-.01em;}
#eventinfo p{font-size:.76rem;color:var(--muted);margin-top:1px;}
#livepill{
  display:flex;align-items:center;gap:6px;flex:none;font-size:.66rem;font-weight:700;letter-spacing:.06em;text-transform:uppercase;
  color:var(--good);background:#e7f6f1;border:1px solid #bfe7da;padding:5px 11px 5px 9px;border-radius:999px;
}
.livedot{width:6px;height:6px;border-radius:50%;background:var(--good);animation:pulse 1.8s ease-in-out infinite;}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.4}}

#shell{display:grid;grid-template-columns:1fr 320px;max-width:1360px;margin:0 auto;}
@media (max-width:920px){#shell{grid-template-columns:1fr;}}

#stage{padding:22px 26px 60px;min-width:0;}
#stagehead{margin-bottom:14px;display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap;}
#stagehead h2{font-size:1.3rem;font-weight:800;letter-spacing:-.01em;margin-bottom:4px;}
#stagehead p{font-size:.82rem;color:var(--muted);max-width:60ch;line-height:1.5;}
#resetbtn{
  display:none;font-size:.74rem;font-weight:700;color:var(--brand);background:var(--surface);
  border:1px solid var(--border);padding:7px 14px;border-radius:8px;flex:none;
}
#resetbtn.show{display:block;}
#gamebar{display:none;align-items:center;gap:8px;margin-top:10px;flex-wrap:wrap;}
#gamebar.show{display:flex;}
#gamebar label{font-size:.72rem;font-weight:700;color:var(--muted);text-transform:uppercase;letter-spacing:.06em;}
#gamepick{font:inherit;font-size:.82rem;font-weight:600;padding:7px 10px;border:1px solid var(--border);border-radius:8px;background:var(--surface);color:var(--text);max-width:100%;}
#topright{display:flex;align-items:center;gap:12px;flex:none;}
#acct{font-size:.76rem;font-weight:600;color:var(--brand);text-decoration:none;white-space:nowrap;}
#livepill.off{display:none;}
#seclabel{display:none;font-size:.85rem;font-weight:800;margin-top:2px;}
#seclabel.show{display:block;}

#legend{display:flex;gap:16px;margin:14px 0 16px;flex-wrap:wrap;}
.legend-item{display:flex;align-items:center;gap:6px;font-size:.72rem;color:var(--muted);font-weight:500;}
.legend-swatch{width:10px;height:10px;border-radius:3px;flex:none;}
.legend-swatch.dot{border-radius:50%;width:8px;height:8px;}

#mapwrap{
  position:relative;background:var(--surface);border:1px solid var(--border);
  border-radius:16px;padding:6px;box-shadow:0 1px 2px rgba(15,20,30,.04);overflow:hidden;
}
#bowlsvg{width:100%;height:auto;display:block;border-radius:12px;}

.sec-standard{fill:var(--sec-standard) !important;stroke:#fff !important;stroke-width:6 !important;transition:opacity .12s,fill-opacity .15s;}
.sec-premium{fill:var(--sec-premium) !important;stroke:#fff !important;stroke-width:6 !important;transition:opacity .12s,fill-opacity .15s;}
.sec-path.clickable{cursor:pointer;}
.sec-path.clickable:hover{opacity:.8;}
.sec-path.faded{fill-opacity:.16 !important;}

.section-label{font-family:var(--font);font-size:92px;font-weight:800;fill:#fff;text-anchor:middle;pointer-events:none;}
/* Ticketmaster-style overlay: their exact section outlines on top of their art */
.tm-sec{stroke:#ffffff;stroke-width:8;transition:fill .12s,fill-opacity .15s;}
.tm-sec.tm-open{fill:var(--tm-blue);}
.tm-sec.tm-open:hover{fill:var(--tm-blue-hover);}
.tm-sec.tm-closed{fill:#000;fill-opacity:0;stroke:none;}
.tm-sec.tm-closed:hover{fill:var(--tm-blue);fill-opacity:.12;}
.tm-sec.faded{fill-opacity:.12 !important;}
/* the section you're looking into: light background so the seat dots stand out (as on TM) */
.tm-sec.zoomed{fill:#ffffff !important;fill-opacity:1 !important;stroke:var(--tm-blue) !important;stroke-width:6 !important;}
.tm-label{font-family:Arial,'Helvetica Neue',Helvetica,sans-serif;font-weight:700;text-anchor:middle;pointer-events:none;}
.tm-label.on{fill:var(--tm-label-on);}
.tm-label.off{fill:var(--tm-label-off);}
.section-badge{pointer-events:none;}
.section-badge circle{fill:var(--team);stroke:#fff;stroke-width:8;}
.section-badge text{font-family:var(--font);font-size:44px;font-weight:800;fill:#fff;text-anchor:middle;}

circle.dot-gray{fill:var(--gray-dot);}
circle.dot-open{fill:var(--tm-blue);cursor:pointer;}
circle.dot-open:hover{fill:var(--team-dark);}
circle.dot-picked{fill:var(--good) !important;}
#dots-open circle,#dots-gray circle{animation:dotin .35s ease-out both;}
@keyframes dotin{from{opacity:0}}

#tip{
  position:fixed;pointer-events:none;min-width:170px;
  background:var(--surface);border:1px solid var(--border);border-left:3px solid var(--tm-blue);
  border-radius:10px;padding:10px 13px;display:none;z-index:40;white-space:nowrap;
  box-shadow:0 10px 28px rgba(15,20,30,.18);
}
#tip.show{display:block;}
#tip.closed{border-left-color:var(--muted-dim);}
.tip-sec{font-size:.8rem;font-weight:800;color:var(--text);}
.tip-tag{font-size:.68rem;color:var(--muted);font-weight:600;margin-top:2px;}
.tip-price{display:flex;justify-content:space-between;align-items:baseline;gap:14px;margin-top:7px;font-size:.66rem;color:var(--muted);font-weight:600;}
.tip-price strong{font-size:.98rem;font-weight:800;color:var(--tm-blue);font-variant-numeric:tabular-nums;}

#cart{
  position:sticky;top:65px;align-self:start;padding:24px 22px 26px;border-left:1px solid var(--border);
  min-height:calc(100vh - 65px);display:flex;flex-direction:column;background:var(--surface);
}
@media (max-width:920px){#cart{position:static;border-left:none;border-top:1px solid var(--border);min-height:0;}}
#cart h4{font-size:.7rem;font-weight:800;text-transform:uppercase;letter-spacing:.08em;color:var(--muted);margin-bottom:14px;}
#cart-empty{font-size:.84rem;color:var(--muted);line-height:1.6;padding:20px 0;}
/* The selected seat, as a ticket: where it is in the building, then the price stub. */
#cart-item{display:none;position:relative;background:var(--surface);border:1px solid var(--border);border-radius:14px;margin-bottom:16px;box-shadow:0 6px 20px rgba(15,20,30,.08);}
#cart-item.filled{display:block;animation:ticketin .35s cubic-bezier(.2,.8,.2,1) both;}
@keyframes ticketin{from{opacity:0;transform:translateY(10px) scale(.98)}}
.tk-map{position:relative;background:#f4f4f2;border-radius:13px 13px 0 0;overflow:hidden;border-bottom:1px solid var(--border);}
.tk-map svg{display:block;width:100%;height:auto;}
.tk-maptag{position:absolute;left:10px;top:10px;font-size:.62rem;font-weight:700;letter-spacing:.04em;color:var(--text);background:rgba(255,255,255,.92);border:1px solid var(--border);padding:3px 8px;border-radius:999px;}
#tk-pin{fill:var(--good);stroke:#fff;stroke-width:40;}
#tk-pulse{fill:var(--good);opacity:.35;transform-box:fill-box;transform-origin:center;animation:pinpulse 1.8s ease-out infinite;}
@keyframes pinpulse{0%{transform:scale(.4);opacity:.5}100%{transform:scale(1.6);opacity:0}}
.tk-body{padding:14px 16px 12px;}
.tk-eyebrow{font-size:.62rem;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);}
.tk-sec{font-size:1.15rem;font-weight:800;letter-spacing:-.01em;margin-top:3px;}
.tk-grid{display:flex;gap:22px;margin-top:10px;}
.tk-grid span{display:block;font-size:.6rem;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);}
.tk-grid b{display:block;font-size:1.45rem;font-weight:800;line-height:1.15;font-variant-numeric:tabular-nums;}
.tk-game{font-size:.74rem;color:var(--muted);margin-top:10px;}
.tk-perf{border-top:2px dashed var(--border);margin:0 14px;}
#tk-sec path{fill:var(--tm-blue);stroke:#fff;stroke-width:10;}
.tk-stub{padding:12px 16px 14px;}
.cart-row{display:flex;justify-content:space-between;font-size:.8rem;color:var(--muted);margin-bottom:5px;font-variant-numeric:tabular-nums;}
#cart-total{display:flex;justify-content:space-between;align-items:baseline;font-size:.86rem;font-weight:800;margin-top:8px;}
#cart-total-amt{font-size:1.3rem;color:var(--tm-blue);font-variant-numeric:tabular-nums;}
#claimbtn{width:100%;padding:14px;margin-top:auto;border-radius:10px;background:var(--brand);color:#fff;font-weight:700;font-size:.9rem;transition:background .15s,transform .1s;}
#claimbtn:disabled{background:var(--surface-sunken);color:var(--muted-dim);cursor:not-allowed;}
#claimbtn:not(:disabled):hover{background:#0e3f9c;}
#claimbtn:not(:disabled):active{transform:scale(.98);}
#cart-note{font-size:.68rem;color:var(--muted-dim);text-align:center;margin-top:12px;line-height:1.5;}
#fan-fields{display:none;flex-direction:column;gap:8px;margin-bottom:12px;}
#fan-fields.show{display:flex;}
#fan-fields input{width:100%;padding:10px 12px;border-radius:8px;border:1px solid var(--border);background:var(--surface);color:var(--text);font:inherit;font-size:.84rem;}
#fan-fields input:focus{outline:none;border-color:var(--brand);}
#request-status{display:none;margin-top:12px;padding:14px;border-radius:10px;font-size:.82rem;line-height:1.5;}
#request-status.show{display:block;}
#request-status.pending{background:var(--surface-sunken);color:var(--muted);}
#request-status.confirmed{background:#e7f6f1;color:var(--good);}
#request-status.declined{background:#fbe9e9;color:#b3261e;}
#request-status .spin{display:inline-block;width:9px;height:9px;border-radius:50%;border:2px solid currentColor;border-right-color:transparent;animation:spin .7s linear infinite;margin-right:6px;vertical-align:-1px;}
#request-status .code{font-weight:800;font-variant-numeric:tabular-nums;letter-spacing:.04em;}
@keyframes spin{to{transform:rotate(360deg);}}

#toast{
  position:fixed;bottom:24px;left:50%;transform:translateX(-50%) translateY(20px);
  background:var(--text);color:#fff;border-radius:10px;padding:13px 20px;font-size:.82rem;font-weight:600;
  opacity:0;pointer-events:none;transition:opacity .25s,transform .25s;z-index:50;box-shadow:0 12px 32px rgba(0,0,0,.25);
  display:flex;align-items:center;gap:10px;max-width:340px;
}
#toast.show{opacity:1;transform:translateX(-50%) translateY(0);}
#toast .dot{width:7px;height:7px;border-radius:50%;background:var(--good);flex:none;}
</style>

<div id="topbar">
  <div id="eventinfo">
    <h1>__TEAM_NAME__ — Second Half Seats</h1>
    <p>__ARENA_NAME__ &middot; __CITY__</p>
  </div>
  <div id="topright">
    <div id="livepill" class="off"><span class="livedot"></span>2nd Half &middot; Live</div>
    <a id="acct" href="account.html">Sign in</a>
  </div>
</div>

<div id="shell">
  <div id="stage">
    <div id="stagehead">
      <div>
        <h2 id="headline">Claim an empty seat</h2>
        <p id="subline">__SUBLINE__</p>
        <div id="gamebar"><label for="gamepick">Game</label><select id="gamepick"></select></div>
        <div id="seclabel"></div>
      </div>
      <button id="resetbtn">&larr; All sections</button>
    </div>

    <div id="legend">
      <div class="legend-item"><span class="legend-swatch" style="background:var(--tm-blue)"></span>Sections with open seats</div>
      <div class="legend-item"><span class="legend-swatch" style="background:#e9e9e9;border:1px solid #d4d4d4"></span>No openings</div>
      <div class="legend-item"><span class="legend-swatch dot" style="background:var(--tm-blue)"></span>__LEGEND_DOT_LABEL__</div>
    </div>

    <div id="mapwrap">
      <svg id="bowlsvg" viewBox="__VIEWBOX_ATTR__" xmlns="http://www.w3.org/2000/svg">
        <g id="arena">
__ARENA_INNER__
        </g>
        <g id="sections"></g>
        <g id="labels"></g>
        <g id="badges"></g>
        <g id="dots-gray"></g>
        <g id="dots-open"></g>
      </svg>
      <div id="tip"></div>
    </div>
  </div>

  <div id="cart">
    <h4>Your selection</h4>
    <div id="cart-empty">Tap a section, then tap a blue seat to select it.</div>
    <div id="cart-item">
      <div class="tk-map">
        <svg viewBox="__MINI_VIEWBOX_ATTR__" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
          <use href="#arena"/><g id="tk-sec"></g>
          <circle id="tk-pulse" r="300"/><circle id="tk-pin" r="120"/>
        </svg>
        <span class="tk-maptag">Where you'll sit</span>
      </div>
      <div class="tk-body">
        <div class="tk-eyebrow" id="cart-tier">&mdash;</div>
        <div class="tk-sec" id="cart-secname">&mdash;</div>
        <div class="tk-grid">
          <div><span>Row</span><b id="cart-row-num">&mdash;</b></div>
          <div><span>Seat</span><b id="cart-seat-num">&mdash;</b></div>
          <div><span>Half</span><b>2nd</b></div>
        </div>
        <div class="tk-game" id="cart-game"></div>
      </div>
      <div class="tk-perf"></div>
      <div class="tk-stub">
        <div class="cart-row"><span id="cart-price-label">Seat price</span><span id="cart-face">$0</span></div>
        <div class="cart-row"><span>Service fee</span><span id="cart-fee">$0</span></div>
        <div id="cart-total"><span>Total</span><span id="cart-total-amt">$0</span></div>
      </div>
    </div>
    <div id="fan-fields">
      <input type="text" id="fan-name" placeholder="Full name" autocomplete="name">
      <input type="tel" id="fan-phone" placeholder="Phone (+1XXXXXXXXXX)" autocomplete="tel">
    </div>
    <button id="claimbtn" disabled>Select a seat first</button>
    <div id="request-status"></div>
    <p id="cart-note">__CART_NOTE__</p>
  </div>
</div>

<div id="toast"><span class="dot"></span><span id="toast-text"></span></div>

<script src="fanxp-auth.js"></script>
<script>
const SECS = __FULL_JSON__.secs;      // name -> [[x,y,row,seat,level,isOpen,price?,source?], ...]
const META = __META_JSON__;           // {tiers, centroids}
const ARENA_NAME = __ARENA_NAME_JSON__;
const DEFAULT_SUBLINE = document.getElementById('subline').textContent;
const TEAM_SLUG = __TEAM_SLUG_JSON__;
const API_BASE = __API_BASE_JSON__;
const svgNS = 'http://www.w3.org/2000/svg';
const PRICE_MAP = {'80':64,'90':78,'140':118,'160':142,'180':168,'200':195,'220':225,'260':275,'300':320};
function priceFor(level){ return PRICE_MAP[level] || 95; }
// A real game's seats carry their own listed price (d[6]); the preview map
// falls back to an estimate by seating level.
const seatPrice = d => (d[6] != null ? d[6] : priceFor(d[4]));
let currentGame = null;   // {date, opponent, live, ...} once a real game is selected

const svg = document.getElementById('bowlsvg');
const badgesG = document.getElementById('badges');
const labelsG = document.getElementById('labels');
const dotsGray = document.getElementById('dots-gray');
const dotsOpen = document.getElementById('dots-open');
const FULL_VB = __FULL_VB_JSON__;
let curVB = {...FULL_VB};
let zoomedSec = null;
let pickedSeat = null;

// ── Step 1 (default state): Ticketmaster's own section outlines ──
// These are drawn directly from real seat coordinates (a convex hull
// around every real seat in the section, computed in
// extract_stadium_geo.py), not matched against Ticketmaster's own
// background art. TM's SVG export turned out to have no usable shape at
// all for a large share of real sections, under several different and
// inconsistent id schemes -- confirmed live, with a real headless
// browser: chasing every id-naming variant we could find still only
// recovered 168/260 for one venue. Since every section's real seats are
// data we already fully control, drawing our own shape from them sidesteps
// that problem entirely and gets every section with real seat data.
const sectionsG = document.getElementById('sections');

const OUTLINES = META.outlines || [];
const openIn = name => (SECS[name] || []).filter(d => d[5]).length;
const outlined = new Set();

// Ticketmaster's exact section outlines and labels, from their own geometry
// file (shapes[].path / shapes[].labels) -- the same polygons TM draws.
OUTLINES.forEach(o => {
  const names = o.secs;
  names.forEach(n => outlined.add(n));
  const hasOpen = names.some(n => openIn(n) > 0);

  const path = document.createElementNS(svgNS, 'path');
  path.setAttribute('d', o.d);
  path.dataset.secName = names[0];
  path.dataset.secs = names.join('|');
  path.classList.add('tm-sec', 'sec-path', 'clickable', hasOpen ? 'tm-open' : 'tm-closed');
  const title = o.label ? String(o.label.text).replace('\\n', ' ') : names.join(' / ');
  path.addEventListener('click', () => zoomToSections(names, title));
  attachSecTip(path, names, title);
  sectionsG.appendChild(path);
  o._path = path;

  if (o.label && o.label.text) {
    // Same as TM's own markup: a <text font-size=size> whose lines hang below (x, y) via dy="Nem".
    const t = document.createElementNS(svgNS, 'text');
    t.setAttribute('font-size', o.label.size);
    t.setAttribute('class', 'tm-label ' + (hasOpen ? 'on' : 'off'));
    if (o.label.angle) t.setAttribute('transform', `rotate(${o.label.angle} ${o.label.x} ${o.label.y})`);
    String(o.label.text).split('\\n').forEach((line, i) => {
      const ts = document.createElementNS(svgNS, 'tspan');
      ts.setAttribute('x', o.label.x); ts.setAttribute('y', o.label.y);
      ts.setAttribute('dy', `${i + 1}em`);
      ts.textContent = line;
      t.appendChild(ts);
    });
    labelsG.appendChild(t);
    o._label = t;
  }
});

function refreshSectionColors(){
  OUTLINES.forEach(o => {
    const hasOpen = o.secs.some(n => openIn(n) > 0);
    o._path.classList.toggle('tm-open', hasOpen);
    o._path.classList.toggle('tm-closed', !hasOpen);
    if (o._label) o._label.setAttribute('class', 'tm-label ' + (hasOpen ? 'on' : 'off'));
  });
  document.querySelectorAll('.sec-path').forEach(el => {
    if (el.dataset.secs && el.dataset.secs.includes('|')) return;
    if (OUTLINES.some(o => o._path === el)) return;
    const open = openIn(el.dataset.secName) > 0;
    el.classList.toggle('tm-open', open);
    el.classList.toggle('tm-closed', !open);
  });
}

// Fallback: any section TM has no outline for gets a shape from its own seats (expected: none).
Object.keys(SECS).forEach(name => {
  if (outlined.has(name)) return;
  const hull = (META.hulls || {})[name];
  if (!hull || hull.length < 3) return;
  const path = document.createElementNS(svgNS, 'path');
  path.setAttribute('d', 'M' + hull.map(p => p.join(',')).join('L') + 'Z');
  path.dataset.secName = name;
  path.dataset.secs = name;
  path.classList.add('tm-sec', 'sec-path', 'clickable', openIn(name) > 0 ? 'tm-open' : 'tm-closed');
  path.addEventListener('click', () => zoomToSections([name], name));
  attachSecTip(path, [name], name);
  sectionsG.appendChild(path);
});

const tipEl = document.getElementById('tip');
function showTip(e, secName, rowLabel, num, price, source){
  const tag = source === 'release' ? 'Released by the seat owner' : (currentGame ? 'Empty, confirmed no-show' : 'Empty, preview');
  tipEl.classList.remove('closed');
  tipEl.innerHTML =
    `<div class="tip-sec">Section ${secName} · Row ${rowLabel} · Seat ${num}</div>` +
    `<div class="tip-tag">${tag}</div>` +
    `<div class="tip-price">${currentGame ? 'Price' : 'Est. price'} <strong>$${price}</strong></div>`;
  tipEl.classList.add('show');
  moveTip(e);
}

const TIER_NAMES = {upper: 'Upper level', lower: 'Lower level', mezz: 'Mezzanine', club: 'Club level', field: 'Field level', suite: 'Suite'};
const tierName = sec => TIER_NAMES[(META.tiers || {})[sec]] || '';

// Overview hover (mouse only, so a tap on a phone just zooms): the section's
// level, how many seats are open, and their price range.
function attachSecTip(path, names, title){
  path.addEventListener('pointerenter', e => {
    if (e.pointerType !== 'mouse' || zoomedSec) return;
    const open = names.flatMap(n => (SECS[n] || []).filter(d => d[5]));
    const prices = open.map(seatPrice);
    const lo = Math.min(...prices), hi = Math.max(...prices);
    const level = tierName(names[0]);
    tipEl.classList.toggle('closed', !open.length);
    tipEl.innerHTML =
      `<div class="tip-sec">Section ${title}</div>` +
      `<div class="tip-tag">${[level, open.length ? `${open.length} open seat${open.length === 1 ? '' : 's'}` : 'No open seats'].filter(Boolean).join(' · ')}</div>` +
      (open.length ? `<div class="tip-price">${currentGame ? '' : 'Est. '}${lo === hi ? 'Price' : 'From'} <strong>$${lo}${lo === hi ? '' : ' – $' + hi}</strong></div>` : '');
    tipEl.classList.add('show');
    moveTip(e);
  });
  path.addEventListener('pointermove', e => { if (e.pointerType === 'mouse' && !zoomedSec) moveTip(e); });
  path.addEventListener('pointerleave', hideTip);
}
function moveTip(e){
  const tw = tipEl.offsetWidth;
  const left = Math.min(e.clientX + 14, window.innerWidth - tw - 8);
  tipEl.style.left = left + 'px';
  tipEl.style.top  = Math.min(e.clientY - 10, window.innerHeight - 90) + 'px';
}
function hideTip(){ tipEl.classList.remove('show'); }
window.addEventListener('scroll', hideTip, {passive: true});

function setVB(vb){ svg.setAttribute('viewBox', `${vb.x} ${vb.y} ${vb.w} ${vb.h}`); }

let animRaf = null;
function animVB(from, to, dur, onDone){
  if (animRaf) cancelAnimationFrame(animRaf);
  const t0 = performance.now();
  function frame(now){
    const t = Math.min((now - t0) / dur, 1);
    const e = t < .5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
    curVB = {
      x: from.x + (to.x - from.x) * e, y: from.y + (to.y - from.y) * e,
      w: from.w + (to.w - from.w) * e, h: from.h + (to.h - from.h) * e,
    };
    setVB(curVB);
    if (t < 1) { animRaf = requestAnimationFrame(frame); }
    else if (onDone) onDone();
  }
  animRaf = requestAnimationFrame(frame);
}

// ── Step 2: on click, zoom in AND reveal that section's exact seats ──
function zoomToSection(name){ zoomToSections([name], name); }

function zoomToSections(names, title){
  const dots = names.flatMap(n => (SECS[n] || []).map(d => d));
  if (!dots.length) return;
  zoomedSec = names;

  document.querySelectorAll('.sec-path').forEach(el => {
    const mine = (el.dataset.secs || el.dataset.secName || '').split('|');
    const isMine = mine.some(n => names.includes(n));
    el.classList.toggle('faded', !isMine);
    el.classList.toggle('zoomed', isMine);
  });
  badgesG.style.display = 'none';
  labelsG.style.display = 'none';

  const xs = dots.map(d => d[0]), ys = dots.map(d => d[1]);
  const minX = Math.min(...xs), maxX = Math.max(...xs);
  const minY = Math.min(...ys), maxY = Math.max(...ys);
  const padX = Math.max((maxX - minX) * 0.35, 60), padY = Math.max((maxY - minY) * 0.35, 60);
  let w = (maxX - minX) + padX * 2, h = (maxY - minY) + padY * 2;
  const ar = FULL_VB.w / FULL_VB.h;
  if (w / h > ar) h = w / ar; else w = h * ar;
  const tx = (minX + maxX) / 2 - w / 2, ty = (minY + maxY) / 2 - h / 2;

  dotsGray.innerHTML = ''; dotsOpen.innerHTML = '';
  hideTip();
  animVB(curVB, {x: tx, y: ty, w, h}, 650, () => names.forEach(n => buildDots(n)));

  const openCount = dots.filter(d => d[5]).length;
  document.getElementById('resetbtn').classList.add('show');
  document.getElementById('headline').textContent = 'Section ' + title;
  const lbl = document.getElementById('seclabel');
  lbl.textContent = `${dots.length} seats · ${openCount} open now`;
  lbl.classList.add('show');
  document.getElementById('subline').textContent =
    openCount > 0 ? 'Tap a blue seat to select it.' : 'No openings in this section for this game.';
}

function buildDots(name){
  SECS[name].forEach(d => {
    const [x, y, row, num, level, isOpen] = d;
    const price = seatPrice(d), source = d[7];
    const c = document.createElementNS(svgNS, 'circle');
    c.setAttribute('cx', x); c.setAttribute('cy', y);
    if (isOpen) {
      c.setAttribute('r', 5.5);
      c.setAttribute('class', 'dot-open');
      c.addEventListener('click', (e) => { e.stopPropagation(); pickSeat(c, name, row, num, price); });
      c.addEventListener('mouseenter', (e) => showTip(e, name, row, num, price, source));
      c.addEventListener('mousemove', moveTip);
      c.addEventListener('mouseleave', hideTip);
      dotsOpen.appendChild(c);
    } else {
      c.setAttribute('r', 3.2);
      c.setAttribute('class', 'dot-gray');
      dotsGray.appendChild(c);
    }
  });
}

function resetView(){
  zoomedSec = null;
  dotsGray.innerHTML = ''; dotsOpen.innerHTML = '';
  document.querySelectorAll('.sec-path').forEach(el => el.classList.remove('faded', 'zoomed'));
  badgesG.style.display = '';
  labelsG.style.display = '';
  hideTip();
  animVB(curVB, FULL_VB, 550);
  document.getElementById('resetbtn').classList.remove('show');
  document.getElementById('seclabel').classList.remove('show');
  document.getElementById('headline').textContent = 'Claim an empty seat';
  document.getElementById('subline').textContent = gameSubline();
}

document.getElementById('resetbtn').addEventListener('click', resetView);
svg.addEventListener('click', (e) => { if (zoomedSec && e.target === svg) resetView(); });

// Trackpad pinch-out / ctrl+scroll-out while zoomed into a section zooms
// back out to the section overview, matching native map pinch-zoom feel.
document.getElementById('mapwrap').addEventListener('wheel', (e) => {
  if (!zoomedSec) return;
  if (!e.ctrlKey) return;
  if (e.deltaY <= 0) return;
  e.preventDefault();
  resetView();
}, { passive: false });

function fillCart(secName, rowLabel, num, price){
  document.getElementById('cart-empty').style.display = 'none';
  const item = document.getElementById('cart-item');
  item.classList.remove('filled'); void item.offsetWidth;  // replay the slide-in for each new seat
  item.classList.add('filled');
  document.getElementById('cart-tier').textContent = [tierName(secName), ARENA_NAME].filter(Boolean).join(' · ');
  document.getElementById('cart-secname').textContent = `Section ${secName}`;
  document.getElementById('cart-row-num').textContent = rowLabel;
  document.getElementById('cart-seat-num').textContent = num;
  const vs = currentGame && currentGame.opponent ? `vs ${currentGame.opponent} · ` : '';
  document.getElementById('cart-game').textContent =
    currentGame ? `${vs}${currentGame.live ? 'Today' : fmtDate(currentGame.date)}` : 'Preview seat';
  // The ticket's mini-map: the seat's section in blue, and a pin on the seat
  // itself (or the section's middle if the seat isn't on the map).
  const tkSec = document.getElementById('tk-sec');
  tkSec.innerHTML = '';
  OUTLINES.filter(o => o.secs.includes(secName)).forEach(o => {
    const sp = document.createElementNS(svgNS, 'path');
    sp.setAttribute('d', o.d);
    tkSec.appendChild(sp);
  });
  const d = SEAT_INDEX[seatKey(secName, rowLabel, num)];
  const at = d ? [d[0], d[1]] : (META.centroids || {})[secName];
  ['tk-pin', 'tk-pulse'].forEach(id => {
    const c = document.getElementById(id);
    c.style.display = at ? '' : 'none';
    if (at) { c.setAttribute('cx', at[0]); c.setAttribute('cy', at[1]); }
  });
  const fee = Math.round(price * 0.12);
  document.getElementById('cart-face').textContent = '$' + price;
  document.getElementById('cart-fee').textContent = '$' + fee;
  document.getElementById('cart-total-amt').textContent = '$' + (price + fee);
}

function pickSeat(el, secName, rowLabel, num, price){
  document.querySelectorAll('.dot-picked').forEach(s => { s.classList.remove('dot-picked'); s.classList.add('dot-open'); });
  el.classList.remove('dot-open'); el.classList.add('dot-picked');
  pickedSeat = {secName, rowLabel, num, price};
  hideTip();
  fillCart(secName, rowLabel, num, price);

  document.getElementById('fan-fields').classList.add('show');
  const btn = document.getElementById('claimbtn');
  btn.disabled = false;
  btn.textContent = 'Claim this seat';
  // Phones: the ticket sits under the map, so bring it into view.
  if (window.matchMedia('(max-width:920px)').matches) {
    document.getElementById('cart-item').scrollIntoView({behavior: 'smooth', block: 'nearest'});
  }
}

function showToast(msg, isError){
  const t = document.getElementById('toast');
  document.getElementById('toast-text').textContent = msg;
  t.querySelector('.dot').style.background = isError ? 'var(--bad, #d33)' : 'var(--good)';
  t.classList.add('show');
  setTimeout(() => t.classList.remove('show'), 3800);
}

let pollTimer = null;

function setRequestStatus(kind, html){
  const el = document.getElementById('request-status');
  el.className = 'show ' + kind;
  el.innerHTML = html;
}

function pollRequestStatus(requestId){
  if (pollTimer) clearInterval(pollTimer);
  const startedAt = Date.now();
  // Matches the server's real offer window (NFL_OFFER_WINDOW_MINUTES) —
  // the server is the source of truth for expiry (via lazy expiry checks
  // on read), this is just a client-side backstop in case a poll response
  // is somehow missed.
  const SELLER_WINDOW_MS = 30 * 60 * 1000;
  const SLOW_POLL_AFTER_MS = 2 * 60 * 1000;

  pollTimer = setInterval(async () => {
    const btn = document.getElementById('claimbtn');
    const elapsed = Date.now() - startedAt;
    if (elapsed > SELLER_WINDOW_MS) {
      clearInterval(pollTimer);
      setRequestStatus('declined', `This offer expired without a response. Try another seat.`);
      btn.textContent = 'Pick another seat';
      return;
    }
    try {
      const res = await fetch(`${API_BASE}/api/nfl/requests/${requestId}`);
      const data = await res.json();
      if (!res.ok) return;
      if (data.status === 'confirmed') {
        clearInterval(pollTimer);
        setRequestStatus('confirmed', `You're in! Gate pass code: <span class="code">${data.pass_code}</span>`);
        btn.textContent = 'Seat claimed';
      } else if (data.status === 'declined') {
        clearInterval(pollTimer);
        setRequestStatus('declined', `The seat owner kept their seat. Try another seat.`);
        btn.textContent = 'Pick another seat';
      } else if (data.status === 'expired') {
        clearInterval(pollTimer);
        setRequestStatus('declined', `This offer expired without a response. Try another seat.`);
        btn.textContent = 'Pick another seat';
      } else if (elapsed > SLOW_POLL_AFTER_MS) {
        setRequestStatus('pending', `<span class="spin"></span>Still waiting on the seat owner — this can take a little while. Feel free to keep browsing.`);
      }
      // status === 'seller_pinged' and still under SLOW_POLL_AFTER_MS -> keep waiting, poll again next tick
    } catch (err) {
      // transient network hiccup — keep polling
    }
  }, 4000);
}

document.getElementById('claimbtn').addEventListener('click', async () => {
  if (!pickedSeat) return;
  const fanName = document.getElementById('fan-name').value.trim();
  const fanPhone = document.getElementById('fan-phone').value.trim();
  if ((!fanName || !fanPhone) && !FanXP.user()) {
    showToast('Enter your name and phone number to claim this seat.', true);
    return;
  }

  const btn = document.getElementById('claimbtn');
  btn.disabled = true;
  btn.textContent = 'Sending…';

  try {
    const returnToUrl = window.location.href.split('?')[0];
    // Signed in: the request is tied to the account (see buy.html). For a
    // real game the server prices the seat itself from game_date.
    const data = await FanXP.api(`/api/nfl/${TEAM_SLUG}/request`, {
      method: 'POST',
      body: JSON.stringify({
        section: pickedSeat.secName,
        row: pickedSeat.rowLabel,
        seat: pickedSeat.num,
        price: pickedSeat.price,
        game_date: currentGame ? currentGame.date : undefined,
        fan_name: fanName,
        fan_phone: fanPhone,
        return_to_url: returnToUrl,
      }),
    });
    btn.textContent = 'Redirecting to payment…';
    window.location.href = data.checkout_url;
  } catch (err) {
    showToast(err.status ? err.message : `Couldn't reach Fan XP. Check your connection and try again.`, true);
    if (err.status === 409) loadGameSeats(currentGame);
    btn.disabled = false;
    btn.textContent = 'Claim this seat';
  }
});

async function resumeFromCheckoutReturn(){
  const params = new URLSearchParams(window.location.search);
  const requestId = params.get('request_id');
  const cancelledId = params.get('cancelled_request_id');
  if (!requestId && !cancelledId) return;

  history.replaceState(null, '', window.location.pathname);

  if (cancelledId) {
    showToast('Payment was cancelled — nothing was charged, feel free to try again.', true);
    return;
  }

  try {
    const res = await fetch(`${API_BASE}/api/nfl/requests/${requestId}`);
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'not found');
    fillCart(data.section, data.row, data.seat, data.price);
    document.getElementById('claimbtn').textContent = 'Waiting for seller…';
    document.getElementById('claimbtn').disabled = true;
    setRequestStatus('pending', `<span class="spin"></span>Payment authorized — texting the seat owner for Section ${data.section}, Row ${data.row} Seat ${data.seat}.`);
    pollRequestStatus(requestId);
  } catch (err) {
    showToast(`Couldn't load your request — is the API running at ${API_BASE}?`, true);
  }
}

// ── Live per-game seat data ──
// The seats baked into this page are only a fallback (the latest game, or a
// labeled preview). Each game's real open seats -- halftime no-shows plus
// seats owners released -- load from the API, so a game in progress shows
// up here as soon as its halftime scrape lands, not when the site rebuilds.
const SEAT_INDEX = {};
const seatKey = (sec, row, seat) => [sec, row, seat].map(v => String(v).trim().toUpperCase()).join('|');
Object.entries(SECS).forEach(([name, dots]) => dots.forEach(d => { SEAT_INDEX[seatKey(name, d[2], d[3])] = d; }));
const gamePick = document.getElementById('gamepick');
let games = [], livePoll = null;

function fmtDate(iso){
  return new Date(iso + 'T12:00:00').toLocaleDateString('en-US', {weekday: 'short', month: 'short', day: 'numeric'});
}

function gameSubline(){
  if (!currentGame) return DEFAULT_SUBLINE;
  const n = Object.values(SECS).flat().filter(d => d[5]).length;
  const vs = currentGame.opponent ? ` vs ${currentGame.opponent}` : '';
  if (currentGame.live && !n) return `Today${vs}. Empty seats appear here about 45 minutes after kickoff.`;
  if (!n) return `No open seats for ${fmtDate(currentGame.date)}${vs}.`;
  return `${n.toLocaleString()} open seats for ${currentGame.live ? 'today' : fmtDate(currentGame.date)}${vs}. Tap a blue section to see them.`;
}

function applySeats(list){
  Object.values(SECS).flat().forEach(d => { d[5] = false; d[6] = null; d[7] = null; });
  let matched = 0;
  list.forEach(([sec, row, seat, price, source]) => {
    const d = SEAT_INDEX[seatKey(sec, row, seat)];
    if (!d) return;
    d[5] = true; d[6] = price; d[7] = source; matched++;
  });
  refreshSectionColors();
  if (zoomedSec) { const z = zoomedSec; resetView(); zoomToSections(z, z.join(' / ')); }
  document.getElementById('subline').textContent = gameSubline();
  return matched;
}

async function loadGameSeats(game){
  if (!game) return;
  currentGame = game;
  document.getElementById('livepill').classList.toggle('off', !game.live);
  document.getElementById('cart-price-label').textContent = 'Seat price';
  try {
    const res = await fetch(`${API_BASE}/api/nfl/${TEAM_SLUG}/seats?date=${game.date}`);
    const data = await res.json();
    if (res.ok && currentGame === game) applySeats(data.seats || []);
  } catch (e) { /* keep whatever is showing; next poll retries */ }
}

async function loadGames(){
  try {
    const res = await fetch(`${API_BASE}/api/nfl/${TEAM_SLUG}/games`);
    if (!res.ok) return;
    games = await res.json();
  } catch (e) { return; }  // API unreachable: the baked fallback stays up
  if (!games.length) return;  // no real game yet: keep the labeled preview
  gamePick.innerHTML = games.map((g, i) => {
    const what = g.live ? 'Today' : fmtDate(g.date);
    const vs = g.opponent ? ` vs ${g.opponent}` : '';
    const n = g.no_shows + g.releases;
    return `<option value="${i}">${what}${vs}${n ? ` · ${n.toLocaleString()} open` : ''}</option>`;
  }).join('');
  document.getElementById('gamebar').classList.add('show');
  document.querySelectorAll('.legend-item')[2].lastChild.textContent = 'Open seat (confirmed empty or released by its owner)';
  const start = Math.max(0, games.findIndex(g => g.live || g.no_shows + g.releases > 0));
  gamePick.value = String(start);
  loadGameSeats(games[start]);
  if (livePoll) clearInterval(livePoll);
  livePoll = setInterval(() => { if (currentGame && currentGame.live) loadGameSeats(currentGame); }, 60000);
}
gamePick.addEventListener('change', () => loadGameSeats(games[Number(gamePick.value)]));

// Signed-in fans don't retype their name and number.
(function account(){
  const u = FanXP.user();
  const link = document.getElementById('acct');
  if (!u) { link.href = 'account.html?next=' + encodeURIComponent(location.pathname.split('/').pop()); return; }
  link.textContent = (u.full_name || 'Account').split(' ')[0];
  link.href = 'buy.html';
  if (u.full_name) document.getElementById('fan-name').value = u.full_name;
  if (u.phone) document.getElementById('fan-phone').value = u.phone;
})();

setVB(FULL_VB);
resumeFromCheckoutReturn();
loadGames();
</script>
"""

    HTML = (HTML
            .replace("__FULL_JSON__", FULL_JSON)
            .replace("__META_JSON__", META_JSON)
            .replace("__FULL_VB_JSON__", FULL_VB_JSON)
            .replace("__VIEWBOX_ATTR__", VIEWBOX_ATTR)
            .replace("__MINI_VIEWBOX_ATTR__", MINI_VIEWBOX_ATTR)
            .replace("__ARENA_INNER__", ARENA_INNER)
            .replace("__ARENA_NAME_JSON__", json.dumps(arena_name))
            .replace("__TEAM_SLUG_JSON__", json.dumps(slug))
            .replace("__API_BASE_JSON__", json.dumps("https://fanxp-api.onrender.com"))
            .replace("__TEAM_COLOR_DARK__", team_color_dark)
            .replace("__TEAM_COLOR__", team_color)
            .replace("__TEAM_NAME__", team_name)
            .replace("__ARENA_NAME__", arena_name)
            .replace("__CITY__", city)
            .replace("__SUBLINE__", subline)
            .replace("__CART_NOTE__", cart_note)
            .replace("__LEGEND_DOT_LABEL__", legend_dot_label))

    os.makedirs(paths.SITE, exist_ok=True)
    out_path = paths.site_file(f"nfl_{slug}_seatmap.html")
    with open(out_path, "w") as f:
        f.write(HTML)

    print(f"[{slug}] -> {out_path} ({os.path.getsize(out_path)/1024/1024:.2f} MB)")


if __name__ == "__main__":
    main()
