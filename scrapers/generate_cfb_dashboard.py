"""
generate_cfb_dashboard.py

Builds docs/cfb.html: the college football no-show dashboard (bowls and
CFP games from cfb_events.py, league="cfb" in Supabase). It's meant to show
value to a team: every confirmed empty seat with its section, row, seat and
listed price, per-game totals, the sections that sit empty most, and a
conservative estimate of what refilling those seats would recapture.

Usage:
    python generate_cfb_dashboard.py
"""

import paths

import json
import os
import statistics
from datetime import datetime, timezone

import supabase_client
from cfb_events import CFB_EVENTS, BY_SLUG

OUT = paths.site_file("cfb.html")

# Conservative recapture model (same as the NFL/NBA pitch model, 2026-12-21):
# 10% of empty seats released by their holders, 30% of those bought, at 1/4
# of the listed price, plus $35 of concessions per refilled seat.
RELEASE_RATE, SELL_RATE, PRICE_FACTOR, CONCESSIONS = 0.10, 0.30, 0.25, 35


def _all_rows(table: str, game_id: int, columns: str) -> list[dict]:
    client = supabase_client._get_client()
    rows, start = [], 0
    while True:
        batch = (client.table(table).select(columns).eq("game_id", game_id)
                 .range(start, start + 999).execute().data)
        rows += batch
        if len(batch) < 1000:
            return rows
        start += 1000


def recapture(seats: int, avg_price: float) -> dict:
    filled = seats * RELEASE_RATE * SELL_RATE
    return {"filled": round(filled, 1),
            "value": round(filled * (avg_price * PRICE_FACTOR + CONCESSIONS))}


def summarize_game(game: dict, no_shows: list[dict], pre: int, half: int) -> dict:
    prices = [float(r["price_usd"]) for r in no_shows if r.get("price_usd")]
    total = sum(prices)
    by_section: dict[str, dict] = {}
    for r in no_shows:
        s = by_section.setdefault(str(r["section"]), {"section": str(r["section"]), "seats": 0, "value": 0.0})
        s["seats"] += 1
        s["value"] += float(r.get("price_usd") or 0)
    ev = BY_SLUG.get(game["home_team"], {})
    avg = total / len(prices) if prices else 0
    return {
        "slug": game["home_team"],
        "label": ev.get("label", game["home_team"]),
        "cfp": ev.get("cfp", False),
        "matchup": game.get("opponent") or "",
        "date": game.get("game_date") or "",
        "venue": game.get("arena") or "",
        "pre": pre, "half": half,
        "empty": len(no_shows),
        "value": round(total),
        "median": round(statistics.median(prices), 2) if prices else 0,
        "recapture": recapture(len(no_shows), avg),
        "sections": sorted(({**v, "value": round(v["value"])} for v in by_section.values()),
                           key=lambda x: (-x["seats"], -x["value"]))[:10],
        "seats": sorted(([str(r["section"]), str(r["row"]), str(r["seat"]),
                          round(float(r.get("price_usd") or 0), 2)] for r in no_shows),
                        key=lambda x: -x[3]),
    }


def load_games() -> list[dict]:
    client = supabase_client._get_client()
    games = client.table("games").select("*").eq("league", "cfb").execute().data
    out = []
    for g in sorted(games, key=lambda g: g.get("game_date") or ""):
        no_shows = _all_rows("no_shows", g["id"], "section,row,seat,price_usd")
        if not no_shows:
            continue
        pre = supabase_client.count_listings(g["id"], "pre_game")
        half = supabase_client.count_listings(g["id"], "halftime")
        out.append(summarize_game(g, no_shows, pre, half))
    return out


def build_html(games: list[dict], generated: str) -> str:
    captured = {g["slug"] for g in games}
    upcoming = [{"label": e["label"], "date": e["date"]} for e in CFB_EVENTS if e["slug"] not in captured]
    payload = json.dumps({"games": games, "upcoming": sorted(upcoming, key=lambda e: e["date"]),
                          "model": {"release": RELEASE_RATE, "sell": SELL_RATE,
                                    "price": PRICE_FACTOR, "concessions": CONCESSIONS},
                          "generated": generated}, separators=(",", ":"))
    return TEMPLATE.replace("__DATA__", payload)


TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>College Football No-Shows | Fan XP</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Newsreader:opsz,wght@6..72,500&family=IBM+Plex+Mono:wght@400;500&display=swap" rel="stylesheet">
<style>
  :root{--bg:#fafaf9;--surface:#fff;--border:#e7e6e2;--text:#16181c;--muted:#6d7076;--muted-2:#9a9da3;--accent:#2f5fff;
        --serif:'Newsreader',serif;--sans:'Inter',system-ui,sans-serif;--mono:'IBM Plex Mono',monospace;}
  *{box-sizing:border-box;margin:0;padding:0}
  body{font-family:var(--sans);background:var(--bg);color:var(--text);line-height:1.55;-webkit-font-smoothing:antialiased}
  a{color:var(--accent);text-decoration:none}
  .wrap{max-width:1080px;margin:0 auto;padding:40px 20px 80px}
  .back{font-size:.82rem;color:var(--muted);display:inline-block;margin-bottom:24px}
  .tag{font-size:.72rem;font-weight:600;letter-spacing:.12em;text-transform:uppercase;color:var(--accent);margin-bottom:8px}
  h1{font-family:var(--serif);font-weight:500;font-size:clamp(1.7rem,3.6vw,2.4rem);margin-bottom:8px}
  .sub{color:var(--muted);font-size:.94rem;max-width:68ch;margin-bottom:28px}
  .kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:1px;background:var(--border);border:1px solid var(--border);border-radius:10px;overflow:hidden;margin-bottom:32px}
  .kpi{background:var(--surface);padding:18px 20px}
  .kpi .v{font-family:var(--mono);font-size:1.45rem;font-weight:500}
  .kpi .l{font-size:.76rem;color:var(--muted);margin-top:2px}
  h2{font-family:var(--serif);font-weight:500;font-size:1.35rem;margin:36px 0 12px}
  table{width:100%;border-collapse:collapse;background:var(--surface);border:1px solid var(--border);border-radius:10px;overflow:hidden;font-size:.86rem}
  th,td{padding:10px 14px;text-align:left;border-bottom:1px solid var(--border)}
  th{font-size:.7rem;text-transform:uppercase;letter-spacing:.08em;color:var(--muted);font-weight:600;background:#fcfcfb}
  td.n,th.n{text-align:right;font-family:var(--mono)}
  tr.game{cursor:pointer} tr.game:hover td{background:#f6f7ff} tr.sel td{background:#eef1ff}
  .pill{font-size:.66rem;font-weight:700;letter-spacing:.06em;color:var(--accent);border:1px solid #cdd6ff;border-radius:999px;padding:1px 7px;margin-left:6px;vertical-align:1px}
  .panel{display:grid;grid-template-columns:1fr 1.4fr;gap:20px;margin-top:16px}
  @media(max-width:820px){.panel{grid-template-columns:1fr}}
  .controls{display:flex;gap:10px;margin-bottom:10px;flex-wrap:wrap}
  .controls input,.controls select{font:inherit;font-size:.84rem;padding:7px 10px;border:1px solid var(--border);border-radius:8px;background:var(--surface)}
  .scroll{max-height:460px;overflow:auto;border-radius:10px}
  .xscroll{overflow-x:auto;border-radius:10px}
  .xscroll table{min-width:640px}
  .note{font-size:.8rem;color:var(--muted);margin-top:10px;max-width:80ch}
  .empty{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:22px;color:var(--muted)}
  .up li{margin-left:18px;font-size:.88rem;color:var(--muted)}
</style>
</head>
<body>
<div class="wrap">
  <a class="back" href="index.html">&larr; Fan XP</a>
  <div class="tag">College Football &middot; Bowl Season</div>
  <h1>Sold, but empty</h1>
  <p class="sub">Every seat below was listed for resale before kickoff and was still listed and unsold mid-game:
  bought, but nobody came. Captured from public Ticketmaster listings at each College Football Playoff game and major bowl.</p>
  <div class="kpis" id="kpis"></div>
  <div id="content"></div>
</div>
<script>
const D = __DATA__;
const $ = s => document.querySelector(s);
const money = n => '$' + Math.round(n).toLocaleString();
const num = n => Math.round(n).toLocaleString();
const G = D.games;

function kpis(){
  const empty = G.reduce((a,g)=>a+g.empty,0), value = G.reduce((a,g)=>a+g.value,0);
  const rec = G.reduce((a,g)=>a+g.recapture.value,0);
  const cards = [[G.length,'games tracked'],[num(empty),'confirmed empty seats'],
    [money(value),'listed value sitting empty'],
    [G.length?money(value/Math.max(empty,1)):'$0','average empty-seat price'],
    [money(rec),'recaptured, conservative model']];
  $('#kpis').innerHTML = cards.map(([v,l])=>`<div class="kpi"><div class="v">${v}</div><div class="l">${l}</div></div>`).join('');
}

function render(){
  kpis();
  const up = D.upcoming.length ? `<h2>Coming up</h2><ul class="up">${D.upcoming.map(e=>`<li>${e.date} &middot; ${e.label}</li>`).join('')}</ul>` : '';
  if(!G.length){
    $('#content').innerHTML = `<div class="empty">No college games captured yet. The first tracked games kick off on ${D.upcoming[0]?D.upcoming[0].date:'the next game day'}. This page fills in automatically after each game.</div>${up}`;
    return;
  }
  const rows = G.map((g,i)=>`<tr class="game" data-i="${i}"><td>${g.label}${g.cfp?'<span class="pill">CFP</span>':''}<br><span style="color:var(--muted);font-size:.78rem">${g.matchup} &middot; ${g.venue}</span></td>
    <td>${g.date}</td><td class="n">${num(g.pre)}</td><td class="n">${num(g.empty)}</td><td class="n">${money(g.value)}</td><td class="n">${money(g.median)}</td><td class="n">${money(g.recapture.value)}</td></tr>`).join('');
  $('#content').innerHTML = `
    <h2>Games</h2>
    <div class="xscroll"><table><thead><tr><th>Game</th><th>Date</th><th class="n">Listed pre-game</th><th class="n">Empty seats</th><th class="n">Listed value</th><th class="n">Median price</th><th class="n">Recaptured*</th></tr></thead><tbody>${rows}</tbody></table></div>
    <p class="note">Click a game to see every empty seat. *Conservative model: ${D.model.release*100}% of holders release their seat, ${D.model.sell*100}% of released seats sell at ${D.model.price*100}% of the listed price, plus $${D.model.concessions} of concessions per refilled seat. We only see seats listed for resale, so true no-shows are higher.</p>
    <div id="detail"></div>${up}`;
  document.querySelectorAll('tr.game').forEach(tr=>tr.addEventListener('click',()=>detail(+tr.dataset.i)));
  detail(0);
}

function detail(i){
  const g = G[i];
  document.querySelectorAll('tr.game').forEach(tr=>tr.classList.toggle('sel', +tr.dataset.i===i));
  const secs = g.sections.map(s=>`<tr><td>${s.section}</td><td class="n">${num(s.seats)}</td><td class="n">${money(s.value)}</td></tr>`).join('');
  $('#detail').innerHTML = `
    <h2>${g.label}: ${g.matchup}</h2>
    <div class="panel">
      <div><table><thead><tr><th>Section</th><th class="n">Empty</th><th class="n">Value</th></tr></thead><tbody>${secs}</tbody></table>
        <p class="note">Sections with the most confirmed empty seats.</p></div>
      <div>
        <div class="controls"><input id="q" placeholder="Filter by section, e.g. 112"><select id="sort"><option value="p">Highest price first</option><option value="s">By section</option></select></div>
        <div class="scroll"><table><thead><tr><th>Section</th><th>Row</th><th>Seat</th><th class="n">Listed price</th></tr></thead><tbody id="seats"></tbody></table></div>
        <p class="note" id="seatnote"></p>
      </div>
    </div>`;
  const draw = () => {
    const q = $('#q').value.trim().toLowerCase();
    let s = g.seats.filter(r => !q || r[0].toLowerCase().includes(q));
    if($('#sort').value==='s') s = [...s].sort((a,b)=>a[0].localeCompare(b[0],undefined,{numeric:true}) || a[1].localeCompare(b[1],undefined,{numeric:true}) || (+a[2])-(+b[2]));
    $('#seats').innerHTML = s.slice(0,600).map(r=>`<tr><td>${r[0]}</td><td>${r[1]}</td><td>${r[2]}</td><td class="n">${money(r[3])}</td></tr>`).join('');
    $('#seatnote').textContent = `${num(s.length)} empty seats${s.length>600?' (showing the first 600)':''}, ${money(s.reduce((a,r)=>a+r[3],0))} in listed value.`;
  };
  $('#q').addEventListener('input', draw); $('#sort').addEventListener('change', draw); draw();
}
render();
</script>
</body>
</html>
"""


def main():
    games = load_games()
    html = build_html(games, datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"Wrote {OUT}: {len(games)} game(s)")


if __name__ == "__main__":
    main()
