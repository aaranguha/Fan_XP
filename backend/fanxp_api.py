"""
fanxp_api.py — Fan XP Phase 3

Fan-facing web API backing frontend/site/fanxp_app.html.

  GET  /api/empty-seats              — list currently-empty seats for the demo game
  POST /api/seats/<seat_id>/request  — a fan asks to take a seat; texts the STH
  GET  /api/requests/<surrender_id>  — poll status of a request
  POST /webhooks/twilio/sms          — STH's YES/NO reply (Twilio inbound webhook)

Run locally:
    python fanxp_api.py
"""

import os
import re
import secrets
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
from datetime import datetime, timedelta, timezone

from flask import Flask, jsonify, request, Response
from flask_cors import CORS

from fanxp_common import (
    CREDIT_OFFER,
    NFL_OFFER_WINDOW_MINUTES,
    SERVICE_FEE_RATE,
    get_openai,
    get_stripe,
    get_supabase,
    get_twilio,
    send_nfl_seller_sms,
    send_or_log_sms,
    send_surrender_sms,
    send_telegram,
)

import fanxp_accounts
from fanxp_accounts import (
    current_user,
    find_seat_owner,
    get_or_create_account_seller,
    norm,
    profile_of,
    seat_key,
)

app = Flask(__name__)
CORS(app)


# ── Helpers ──────────────────────────────────────────────────────────────────

def fetch_one(query):
    """
    Runs a `.maybe_single()` query and returns its row dict, or None if no
    row matched. In the installed postgrest-py version, `.maybe_single()
    .execute()` itself returns None (not a response object with `.data`)
    on zero rows, so `.data` can't be accessed unconditionally.
    """
    result = query.execute()
    return result.data if result is not None else None


def demo_game_id(sb):
    """The most recent game_id that has seeded STH seat assignments."""
    result = (
        sb.table("sth_seat_assignments")
          .select("game_id")
          .order("game_id", desc=True)
          .limit(1)
          .execute()
    )
    return result.data[0]["game_id"] if result.data else None


def find_price(sb, game_id, seat):
    result = (
        sb.table("no_shows")
          .select("price_usd")
          .eq("game_id", game_id)
          .eq("section", str(seat["section"]))
          .eq("row", str(seat["row"]))
          .eq("seat", str(seat["seat"]))
          .limit(1)
          .execute()
    )
    return result.data[0]["price_usd"] if result.data else None


def latest_surrender(sb, seat_id, game_id):
    result = (
        sb.table("seat_surrenders")
          .select("*")
          .eq("seat_id", seat_id)
          .eq("game_id", game_id)
          .order("id", desc=True)
          .limit(1)
          .execute()
    )
    return result.data[0] if result.data else None


# ── Routes ───────────────────────────────────────────────────────────────────

HEALTH_DB_TIMEOUT_SEC = 2.5


@app.route("/healthz")
def healthz():
    """
    Liveness for Render (render.yaml healthCheckPath) and the deploy guard's
    "is the new commit live" probe: 200 whenever the app is up, with
    `commit` = Render's RENDER_GIT_COMMIT. Deliberately does NOT touch
    Supabase: Render probes this every few seconds, and a paused Supabase
    (has happened, see CLAUDE.md section 5) must not make Render restart a
    healthy API or refuse new deploys.

    /healthz?deep=1 also runs a cheap Supabase query (503 if it fails) for
    the deploy guard and monitoring. Error text stays short and generic.
    """
    checks = {}
    if request.args.get("deep"):
        try:
            # Worker thread so a hung connection can't stall past the budget.
            pool = ThreadPoolExecutor(max_workers=1)
            try:
                pool.submit(
                    lambda: get_supabase().table("games").select("id").limit(1).execute()
                ).result(timeout=HEALTH_DB_TIMEOUT_SEC)
            finally:
                pool.shutdown(wait=False)
            checks["supabase"] = "ok"
        except FuturesTimeout:
            checks["supabase"] = "timeout"
        except Exception:
            checks["supabase"] = "unreachable"

    ok = all(v == "ok" for v in checks.values())
    return jsonify({
        "ok": ok,
        "commit": os.getenv("RENDER_GIT_COMMIT", ""),
        "checks": checks,
    }), (200 if ok else 503)


@app.route("/api/empty-seats")
def empty_seats():
    sb = get_supabase()
    game_id = demo_game_id(sb)
    if game_id is None:
        return jsonify({"game": None, "seats": []})

    game = (
        sb.table("games")
          .select("id, opponent, game_date, arena")
          .eq("id", game_id)
          .single()
          .execute()
    ).data

    assignments = (
        sb.table("sth_seat_assignments")
          .select("seat_id, seats(id, section, row, seat)")
          .eq("game_id", game_id)
          .execute()
    ).data or []

    seats = []
    for a in assignments:
        seat = a["seats"]
        surrender = latest_surrender(sb, seat["id"], game_id)
        seats.append({
            "seat_id": seat["id"],
            "section": seat["section"],
            "row":     seat["row"],
            "seat":    seat["seat"],
            "price":   find_price(sb, game_id, seat),
            "status":  surrender["status"] if surrender else "available",
            "surrender_id": surrender["id"] if surrender else None,
        })

    return jsonify({"game": game, "seats": seats})


@app.route("/api/seats/<int:seat_id>/request", methods=["POST"])
def request_seat(seat_id):
    body = request.get_json(force=True) or {}
    fan_name  = (body.get("fan_name") or "").strip()
    fan_phone = (body.get("fan_phone") or "").strip()
    if not fan_name or not fan_phone:
        return jsonify({"error": "fan_name and fan_phone are required"}), 400

    sb = get_supabase()
    game_id = demo_game_id(sb)
    if game_id is None:
        return jsonify({"error": "no demo game seeded"}), 404

    assignment = (
        sb.table("sth_seat_assignments")
          .select("sth_id, seats(id, section, row, seat)")
          .eq("seat_id", seat_id)
          .eq("game_id", game_id)
          .limit(1)
          .execute()
    ).data
    if not assignment:
        return jsonify({"error": f"seat {seat_id} is not part of the demo game"}), 404
    assignment = assignment[0]
    seat = assignment["seats"]
    sth_id = assignment["sth_id"]

    sth = (
        sb.table("season_ticket_holders")
          .select("id, name, phone")
          .eq("id", sth_id)
          .single()
          .execute()
    ).data

    game = (
        sb.table("games")
          .select("opponent, game_date, arena")
          .eq("id", game_id)
          .single()
          .execute()
    ).data

    # ── Upsert fan by phone ────────────────────────────────────
    existing_fan = (
        sb.table("fans").select("id").eq("phone", fan_phone).limit(1).execute()
    ).data
    if existing_fan:
        fan_id = existing_fan[0]["id"]
    else:
        fan_id = (
            sb.table("fans").insert({"name": fan_name, "phone": fan_phone}).execute()
        ).data[0]["id"]

    # ── Create seat_surrenders row (detected) ──────────────────
    surrender = (
        sb.table("seat_surrenders")
          .insert({
              "game_id": game_id,
              "seat_id": seat_id,
              "sth_id":  sth_id,
              "fan_id":  fan_id,
              "status":  "detected",
          })
          .execute()
    ).data[0]
    surrender_id = surrender["id"]

    # ── Text the STH, update status ────────────────────────────
    twilio = get_twilio()
    message = send_surrender_sms(twilio, sth, seat, game, CREDIT_OFFER)

    (
        sb.table("seat_surrenders")
          .update({
              "status":      "sth_pinged",
              "message_sid": message.sid,
              "updated_at":  "now()",
          })
          .eq("id", surrender_id)
          .execute()
    )

    return jsonify({"surrender_id": surrender_id, "status": "sth_pinged"})


@app.route("/api/requests/<int:surrender_id>")
def request_status(surrender_id):
    sb = get_supabase()
    surrender = (
        sb.table("seat_surrenders").select("*").eq("id", surrender_id).single().execute()
    ).data
    if not surrender:
        return jsonify({"error": "not found"}), 404

    resp = {"surrender_id": surrender_id, "status": surrender["status"]}

    if surrender["status"] == "sold":
        auction = (
            sb.table("auctions")
              .select("id")
              .eq("surrender_id", surrender_id)
              .order("id", desc=True)
              .limit(1)
              .execute()
        ).data
        if auction:
            gate_pass = (
                sb.table("gate_passes")
                  .select("unique_pass_code")
                  .eq("auction_id", auction[0]["id"])
                  .limit(1)
                  .execute()
            ).data
            if gate_pass:
                resp["pass_code"] = gate_pass[0]["unique_pass_code"]

    return jsonify(resp)


def get_or_create_nfl_seller(sb, slug, section):
    existing = (
        sb.table("nfl_sellers")
          .select("*")
          .eq("team_slug", slug)
          .eq("section", section)
          .limit(1)
          .execute()
    ).data
    if existing:
        return existing[0]

    sth_phone = os.getenv("STH_PHONE", "").strip()
    if not sth_phone:
        raise RuntimeError("STH_PHONE not set in .env")

    return (
        sb.table("nfl_sellers")
          .insert({
              "team_slug": slug,
              "section":   section,
              "name":      f"Section {section} Season Ticket Holder",
              "phone":     sth_phone,
          })
          .execute()
    ).data[0]


def expire_if_stale(sb, req):
    """
    Requests never got a background sweep, so expiry is checked lazily
    wherever a request is read or acted on: if it's still 'requested'
    (checkout abandoned) or 'seller_pinged' past NFL_OFFER_WINDOW_MINUTES
    after creation, flip it to 'expired', release any payment hold, and
    return the updated row. Otherwise returns `req` unchanged.
    """
    if req["status"] not in ("requested", "seller_pinged"):
        return req
    created_at = datetime.fromisoformat(req["created_at"].replace("Z", "+00:00"))
    if datetime.now(timezone.utc) - created_at <= timedelta(minutes=NFL_OFFER_WINDOW_MINUTES):
        return req

    if req.get("stripe_payment_intent_id"):
        try:
            get_stripe().PaymentIntent.cancel(req["stripe_payment_intent_id"])
        except Exception:
            pass  # already captured/cancelled/expired on Stripe's side — fine

    return (
        sb.table("nfl_seat_requests")
          .update({"status": "expired", "updated_at": "now()"})
          .eq("id", req["id"])
          .execute()
    ).data[0]


def seller_payout(req) -> float:
    """What the seller is credited on YES: their own asking price for a seat
    they released for this game, else the flat no-show credit."""
    return float(req["price_usd"]) if req.get("release_id") else CREDIT_OFFER


def ping_nfl_seller(sb, req):
    """Texts the seller and flips the request to 'seller_pinged'. Called
    from the Stripe webhook once the card hold is authorized."""
    seller = (
        sb.table("nfl_sellers").select("*").eq("id", req["seller_id"]).single().execute()
    ).data
    twilio = get_twilio()
    message = send_nfl_seller_sms(twilio, seller, req, os.getenv("API_PUBLIC_URL", request.url_root),
                                  round(seller_payout(req)))
    sb.table("nfl_seat_requests").update({
        "status":      "seller_pinged",
        "message_sid": message.sid,
        "updated_at":  "now()",
    }).eq("id", req["id"]).execute()


def lookup_open_seat(sb, slug, game_date, section, row_label, seat_num):
    """This seat's live listing for one game, checked server-side so the
    price a fan pays never comes from the browser: a seller release (their
    price) wins over a confirmed no-show (its resale price). None if the
    seat isn't open for that game."""
    want = seat_key(section, row_label, seat_num)
    try:
        releases = (
            sb.table("seat_releases").select(fanxp_accounts.RELEASE_SELECT)
              .eq("seller_seats.team_slug", slug).eq("game_date", game_date)
              .eq("status", "available").eq("seller_seats.seat_num", norm(seat_num))
              .execute()
        ).data or []
    except Exception:
        releases = []  # accounts migration not applied yet
    for r in releases:
        s = r["seller_seats"]
        if seat_key(s["section"], s["row_label"], s["seat_num"]) == want:
            return {"price": float(r["price_usd"]), "release_id": r["id"]}

    game = (
        sb.table("games").select("id").eq("league", "nfl").eq("home_team", slug)
          .eq("game_date", game_date).limit(1).execute()
    ).data
    if not game:
        return None
    for r in (
        sb.table("no_shows").select("section, row, seat, price_usd")
          .eq("game_id", game[0]["id"]).eq("seat", str(seat_num).strip()).execute()
    ).data or []:
        if seat_key(r["section"], r["row"], r["seat"]) == want and r.get("price_usd") not in (None, ""):
            return {"price": float(r["price_usd"]), "release_id": None}
    return None


@app.route("/api/nfl/<slug>/request", methods=["POST"])
def request_nfl_seat(slug):
    body = request.get_json(force=True) or {}
    section       = str(body.get("section") or "").strip()
    row_label     = str(body.get("row") or "").strip()
    seat_num      = str(body.get("seat") or "").strip()
    price         = body.get("price")
    game_date     = str(body.get("game_date") or "").strip()
    fan_name      = (body.get("fan_name") or "").strip()
    fan_phone     = (body.get("fan_phone") or "").strip()
    return_to_url = (body.get("return_to_url") or "").strip()

    # A signed-in buyer's request is tied to their account (shows up under
    # "My seats") and their saved name/phone fill in anything left blank.
    buyer = current_user() if request.headers.get("Authorization") else None
    if buyer:
        prof = profile_of(buyer)
        fan_name = fan_name or prof["full_name"]
        fan_phone = fan_phone or prof["phone"]

    # Price is only taken from the browser for the preview seat map (no real
    # game data yet); for a real game it's looked up server-side below.
    if not section or not row_label or not seat_num or (price is None and not game_date):
        return jsonify({"error": "section, row, seat, and price are required"}), 400
    if not fan_name or not fan_phone:
        return jsonify({"error": "fan_name and fan_phone are required"}), 400
    if not return_to_url:
        return jsonify({"error": "return_to_url is required"}), 400

    sb = get_supabase()
    release_id = None
    if game_date:
        live = lookup_open_seat(sb, slug, game_date, section, row_label, seat_num)
        if not live:
            return jsonify({"error": "That seat isn't open for this game anymore. Pick another one."}), 409
        price, release_id = live["price"], live["release_id"]

    price = float(price)
    fee = round(price * SERVICE_FEE_RATE, 2)
    total_cents = round((price + fee) * 100)

    try:
        owner = find_seat_owner(sb, slug, section, row_label, seat_num)
    except Exception:
        owner = None  # accounts migration not applied yet
    if owner:
        seller = get_or_create_account_seller(sb, owner["user_id"], slug)
    else:
        seller = get_or_create_nfl_seller(sb, slug, section)

    insert = {
        "team_slug": slug,
        "section":   section,
        "row_label": row_label,
        "seat_num":  seat_num,
        "price_usd": price,
        "fan_name":  fan_name,
        "fan_phone": fan_phone,
        "seller_id": seller["id"],
    }
    if buyer:
        insert["buyer_user_id"] = buyer.id
    if game_date:
        insert["game_date"] = game_date
    if release_id:
        insert["release_id"] = release_id

    row = (
        sb.table("nfl_seat_requests")
          .insert(insert)
          .execute()
    ).data[0]

    try:
        stripe = get_stripe()
        session = create_checkout_session(stripe, slug, section, row_label, seat_num,
                                          total_cents, return_to_url, row["id"])
    except Exception as e:
        # The request never became real without a checkout, so don't leave
        # it behind, and say why instead of returning a bare HTML 500
        # (that's how a checkout failure looked on 2026-10-14).
        sb.table("nfl_seat_requests").delete().eq("id", row["id"]).execute()
        msg = getattr(e, "user_message", None) or str(e)
        app.logger.error(f"Stripe checkout failed for request {row['id']}: {e}")
        return jsonify({"error": f"Couldn't start payment: {msg}"}), 502

    sb.table("nfl_seat_requests").update({
        "stripe_session_id": session.id,
        "updated_at":        "now()",
    }).eq("id", row["id"]).execute()

    return jsonify({"request_id": row["id"], "checkout_url": session.url})


def create_checkout_session(stripe, slug, section, row_label, seat_num, total_cents, return_to_url, request_id):
    return stripe.checkout.Session.create(
        mode="payment",
        payment_intent_data={"capture_method": "manual"},
        # Card only: BNPL/wallet methods (Klarna, Affirm, Cash App Pay,
        # etc.) have their own settlement timing that hasn't been tested
        # against manual capture, and a seat claim needs to be fast anyway.
        payment_method_types=["card"],
        # Managed Payments (Stripe Tax) is on by default for new accounts
        # and requires a tax_code per product we don't need for this
        # marketplace-credit flow — turn it off for this session.
        managed_payments={"enabled": False},
        line_items=[{
            "price_data": {
                "currency": "usd",
                "unit_amount": total_cents,
                "product_data": {
                    "name": f"{slug.upper()} — Sec {section}, Row {row_label}, Seat {seat_num}",
                    "description": "Card is authorized now and only charged if the seat owner confirms.",
                },
            },
            "quantity": 1,
        }],
        success_url=f"{return_to_url}?request_id={request_id}",
        cancel_url=f"{return_to_url}?cancelled_request_id={request_id}",
        metadata={"request_id": str(request_id)},
    )


@app.route("/webhooks/stripe", methods=["POST"])
def stripe_webhook():
    stripe = get_stripe()
    payload = request.get_data()
    sig     = request.headers.get("Stripe-Signature", "")
    secret  = os.getenv("STRIPE_WEBHOOK_SECRET", "").strip()

    try:
        event = stripe.Webhook.construct_event(payload, sig, secret)
    except Exception as e:
        return jsonify({"error": f"invalid webhook: {e}"}), 400

    if event["type"] == "checkout.session.completed":
        session = event["data"]["object"]
        request_id = int(session["metadata"]["request_id"])
        payment_intent_id = session["payment_intent"]

        sb = get_supabase()
        req = fetch_one(sb.table("nfl_seat_requests").select("*").eq("id", request_id).maybe_single())
        if req and req["status"] == "requested":
            sb.table("nfl_seat_requests").update({
                "stripe_payment_intent_id": payment_intent_id,
                "updated_at":               "now()",
            }).eq("id", request_id).execute()
            req["stripe_payment_intent_id"] = payment_intent_id
            ping_nfl_seller(sb, req)

    return jsonify({"received": True})


@app.route("/api/nfl/requests/<int:request_id>")
def nfl_request_status(request_id):
    sb = get_supabase()
    row = fetch_one(sb.table("nfl_seat_requests").select("*").eq("id", request_id).maybe_single())
    if not row:
        return jsonify({"error": "not found"}), 404
    row = expire_if_stale(sb, row)

    resp = {
        "request_id": request_id,
        "status":     row["status"],
        "section":    row["section"],
        "row":        row["row_label"],
        "seat":       row["seat_num"],
        "price":      float(row["price_usd"]),
    }
    if row["status"] == "confirmed" and row.get("pass_code"):
        resp["pass_code"] = row["pass_code"]
    return jsonify(resp)


def resolve_nfl_seat_request(sb, req, seller, decision):
    """
    Applies a seller's YES/NO decision to a pending nfl_seat_requests row:
    on YES, confirms it with a gate-pass code, credits the seller, and
    notifies the fan; on NO, marks it declined. Used by both the real
    Twilio webhook and the /respond endpoint (which also backs the
    TWILIO_DRY_RUN "simulate the seller" path used when SMS sending is
    blocked, e.g. by A2P 10DLC on a trial account).
    """
    if decision == "YES":
        if req.get("stripe_payment_intent_id"):
            try:
                get_stripe().PaymentIntent.capture(req["stripe_payment_intent_id"])
            except Exception:
                # Don't confirm a seat whose payment wasn't actually
                # captured -- leave the row as 'seller_pinged' so the
                # seller's next tap/reply can retry instead of silently
                # handing out a seat nobody paid for.
                return "capture_failed"

        pass_code = secrets.token_hex(6).upper()

        sb.table("nfl_seat_requests").update({
            "status":     "confirmed",
            "pass_code":  pass_code,
            "updated_at": "now()",
        }).eq("id", req["id"]).execute()

        sb.table("nfl_sellers").update({
            "credit_balance": float(seller["credit_balance"]) + seller_payout(req),
        }).eq("id", seller["id"]).execute()

        if req.get("release_id"):
            sb.table("seat_releases").update({"status": "claimed"}).eq("id", req["release_id"]).execute()

        send_or_log_sms(
            get_twilio(),
            req["fan_phone"],
            f"You're in! Your seat is confirmed for the 2nd half.\n\n"
            f"Sec {req['section']} · Row {req['row_label']} · Seat {req['seat_num']}\n"
            f"Gate pass code: {pass_code}\n\n"
            f"Show this at the gate to enter.",
        )
        return "confirmed"

    elif decision == "NO":
        if req.get("stripe_payment_intent_id"):
            try:
                get_stripe().PaymentIntent.cancel(req["stripe_payment_intent_id"])
            except Exception:
                pass  # already captured/cancelled/expired on Stripe's side -- fine

        sb.table("nfl_seat_requests").update({
            "status":     "declined",
            "updated_at": "now()",
        }).eq("id", req["id"]).execute()
        return "declined"

    return None


def handle_nfl_sms_reply(sb, from_phone, body_text):
    """
    Returns True if `from_phone` matches a known NFL seller and the reply
    was handled (regardless of YES/NO/gibberish) — False means the caller
    should fall through to the season-ticket-holder flow below, since both
    flows can share the same test phone number (STH_PHONE) during a demo.
    """
    seller_rows = (
        sb.table("nfl_sellers").select("id, name, credit_balance").eq("phone", from_phone).execute()
    ).data
    if not seller_rows:
        return False
    seller_ids = [s["id"] for s in seller_rows]

    # A specific request id in the reply ("YES 12") disambiguates when one
    # seller phone has multiple pending requests; otherwise fall back to
    # the most recently pinged one for this phone.
    id_match = re.search(r"\b(\d+)\b", body_text)
    query = (
        sb.table("nfl_seat_requests")
          .select("*")
          .in_("seller_id", seller_ids)
          .eq("status", "seller_pinged")
    )
    if id_match:
        query = query.eq("id", int(id_match.group(1)))
    pending = query.order("id", desc=True).limit(1).execute().data
    if not pending:
        return True  # it's our number, just nothing pending — swallow it
    req = pending[0]
    seller = next(s for s in seller_rows if s["id"] == req["seller_id"])

    if re.match(r"^YES\b", body_text):
        resolve_nfl_seat_request(sb, req, seller, "YES")
    elif re.match(r"^NO\b", body_text):
        resolve_nfl_seat_request(sb, req, seller, "NO")

    return True


def apply_nfl_response(request_id, decision):
    """
    Shared by the JSON /respond endpoint and the tap-to-confirm SMS link.
    Returns (new_status_or_None, error_message_or_None).
    """
    if decision not in ("YES", "NO"):
        return None, "decision must be YES or NO"

    sb = get_supabase()
    req = fetch_one(sb.table("nfl_seat_requests").select("*").eq("id", request_id).maybe_single())
    if not req:
        return None, "not found"
    req = expire_if_stale(sb, req)
    if req["status"] != "seller_pinged":
        return None, f"request is '{req['status']}', not awaiting a response"

    seller = (
        sb.table("nfl_sellers").select("*").eq("id", req["seller_id"]).single().execute()
    ).data

    return resolve_nfl_seat_request(sb, req, seller, decision), None


@app.route("/api/nfl/requests/<int:request_id>/respond", methods=["POST"])
def respond_nfl_request(request_id):
    """
    Lets a seller confirm/decline a request without texting back — used to
    simulate the seller's reply when real SMS delivery is unavailable
    (TWILIO_DRY_RUN), and as the JSON form of the tap-to-confirm SMS link
    below.
    """
    body = request.get_json(force=True) or {}
    decision = (body.get("decision") or "").strip().upper()
    new_status, error = apply_nfl_response(request_id, decision)
    if error:
        status_code = 404 if error == "not found" else 409 if "awaiting" in error else 400
        return jsonify({"error": error}), status_code
    if new_status == "capture_failed":
        return jsonify({"error": "payment capture failed, please try again"}), 502
    return jsonify({"request_id": request_id, "status": new_status})


NFL_RESPOND_PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Fan XP</title>
<style>
  body{{font-family:-apple-system,system-ui,sans-serif;background:#f4f6fb;color:#14181f;
       display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;padding:24px;}}
  .card{{max-width:380px;background:#fff;border-radius:16px;padding:32px 28px;text-align:center;
        box-shadow:0 12px 32px rgba(0,0,0,.08);}}
  .icon{{font-size:2.4rem;margin-bottom:12px;}}
  h1{{font-size:1.1rem;margin:0 0 8px;}}
  p{{color:#5b6472;font-size:.9rem;line-height:1.5;margin:0;}}
  .code{{display:inline-block;margin-top:14px;font-weight:800;font-size:1.05rem;
        letter-spacing:.04em;background:#f4f6fb;border-radius:8px;padding:8px 14px;}}
</style></head>
<body><div class="card">
  <div class="icon">{icon}</div>
  <h1>{heading}</h1>
  <p>{body}</p>
</div></body></html>"""


@app.route("/nfl/respond/<int:request_id>")
def nfl_respond_link(request_id):
    decision = (request.args.get("decision") or "").strip().upper()
    new_status, error = apply_nfl_response(request_id, decision)

    if error == "not found":
        return NFL_RESPOND_PAGE.format(icon="\U0001F937", heading="Request not found",
                                        body="This link doesn't match a Fan XP request."), 404
    if error and error.startswith("request is 'expired'"):
        return NFL_RESPOND_PAGE.format(icon="⏰", heading="This offer expired",
                                        body="Too much time passed before this was answered, so the fan's request already timed out.")
    if error:
        return NFL_RESPOND_PAGE.format(icon="✅", heading="Already handled",
                                        body="This request was already responded to.")

    if new_status == "confirmed":
        return NFL_RESPOND_PAGE.format(icon="\U0001F389", heading="Seat released — thanks!",
                                        body="The fan has been sent their gate pass. Your stadium credit has been added.")
    if new_status == "capture_failed":
        return NFL_RESPOND_PAGE.format(icon="⚠️", heading="Something went wrong",
                                        body="We couldn't complete the payment on our end. Please tap the link again in a moment."), 502
    return NFL_RESPOND_PAGE.format(icon="\U0001F44D", heading="Got it, seat kept",
                                    body="We let the fan know it's not available.")


fanxp_accounts.register(app, expire_if_stale, apply_nfl_response)


@app.route("/webhooks/twilio/sms", methods=["POST"])
def twilio_sms_webhook():
    from_phone = (request.form.get("From") or "").strip()
    body_text  = (request.form.get("Body") or "").strip().upper()

    sb = get_supabase()

    if handle_nfl_sms_reply(sb, from_phone, body_text):
        return Response("<Response></Response>", mimetype="text/xml")

    sth = (
        sb.table("season_ticket_holders").select("id, credit_balance").eq("phone", from_phone).limit(1).execute()
    ).data
    if not sth:
        return Response("<Response></Response>", mimetype="text/xml")
    sth = sth[0]

    surrender = (
        sb.table("seat_surrenders")
          .select("*")
          .eq("sth_id", sth["id"])
          .eq("status", "sth_pinged")
          .order("id", desc=True)
          .limit(1)
          .execute()
    ).data
    if not surrender:
        return Response("<Response></Response>", mimetype="text/xml")
    surrender = surrender[0]
    surrender_id = surrender["id"]

    if re.match(r"^YES\b", body_text):
        (
            sb.table("seat_surrenders")
              .update({"status": "released", "updated_at": "now()"})
              .eq("id", surrender_id)
              .execute()
        )

        # ── Single-bid auction: the requesting fan wins instantly ──
        auction = (
            sb.table("auctions")
              .insert({"surrender_id": surrender_id, "status": "live", "start_time": "now()"})
              .execute()
        ).data[0]
        auction_id = auction["id"]

        fan_id = surrender["fan_id"]
        bid_amount = CREDIT_OFFER

        if fan_id:
            sb.table("bids").insert({
                "auction_id":     auction_id,
                "fan_id":         fan_id,
                "bid_amount_usd": bid_amount,
            }).execute()

        (
            sb.table("auctions")
              .update({
                  "status":          "closed",
                  "highest_bid_usd": bid_amount,
                  "winning_fan_id":  fan_id,
                  "end_time":        "now()",
              })
              .eq("id", auction_id)
              .execute()
        )

        (
            sb.table("seat_surrenders")
              .update({"status": "sold", "updated_at": "now()"})
              .eq("id", surrender_id)
              .execute()
        )

        if fan_id:
            gate_pass = (
                sb.table("gate_passes")
                  .insert({"auction_id": auction_id, "fan_id": fan_id})
                  .execute()
            ).data[0]

            fan = (
                sb.table("fans").select("phone").eq("id", fan_id).single().execute()
            ).data

            twilio = get_twilio()
            from_number = os.getenv("TWILIO_FROM_NUMBER", "").strip()
            twilio.messages.create(
                body=(
                    f"You're in! Your seat is confirmed for the 2nd half.\n\n"
                    f"Gate pass code: {gate_pass['unique_pass_code']}\n\n"
                    f"Show this at the gate to enter."
                ),
                from_=from_number,
                to=fan["phone"],
            )

        sb.table("season_ticket_holders").update({
            "credit_balance": float(sth["credit_balance"]) + CREDIT_OFFER,
        }).eq("id", sth["id"]).execute()

    elif re.match(r"^NO\b", body_text):
        (
            sb.table("seat_surrenders")
              .update({"status": "expired", "updated_at": "now()"})
              .eq("id", surrender_id)
              .execute()
        )

    return Response("<Response></Response>", mimetype="text/xml")


def answer_seat_question(question: str) -> str:
    """
    Answers a natural-language question about empty NFL 49ers seats using
    real captured data: no_shows (confirmed empty -- listed pre-game and
    still listed at halftime) for the most recent game if that data exists
    yet, otherwise falls back to pre_game listings (not yet confirmed
    empty, since halftime hasn't happened) so the bot is still useful
    mid-game before the halftime scrape has run.
    """
    sb = get_supabase()
    games = (
        sb.table("games").select("*")
          .eq("league", "nfl").eq("home_team", "49ers")
          .order("game_date", desc=True).limit(1).execute()
    ).data
    if not games:
        return "I don't have any 49ers game data yet."
    game = games[0]
    game_id = game["id"]
    opponent = game.get("opponent", "the opponent")
    game_date = game.get("game_date", "")

    no_shows = (
        sb.table("no_shows").select("section,row,seat,price_usd")
          .eq("game_id", game_id).execute()
    ).data

    if no_shows:
        basis = "confirmed empty seats (listed for resale before kickoff and still empty at halftime)"
        seats = no_shows
    else:
        listings = (
            sb.table("listings").select("section,row,seat,price_usd")
              .eq("game_id", game_id).eq("snapshot", "pre_game").execute()
        ).data
        if not listings:
            return f"No seat data captured yet for the {opponent} game ({game_date})."
        basis = "seats currently listed for resale before kickoff -- halftime hasn't happened yet, so these aren't confirmed empty, just listed"
        seats = listings

    lines = [
        f"Sec {r['section']}, Row {r['row']}, Seat {r['seat']}, ${r['price_usd']:.0f}"
        if r.get("price_usd") is not None else f"Sec {r['section']}, Row {r['row']}, Seat {r['seat']}, price unknown"
        for r in seats
    ]
    data_str = "\n".join(lines)

    client = get_openai()
    resp = client.chat.completions.create(
        model="gpt-5-nano",
        max_completion_tokens=500,
        # Without this, gpt-5-nano can spend its entire token budget on
        # internal reasoning and return an empty message (confirmed live:
        # finish_reason "length", 0 output text, 100/100 tokens spent on
        # reasoning) -- this task is a simple data lookup, not something
        # that needs deep reasoning, so minimal also means fewer billed
        # tokens.
        reasoning_effort="minimal",
        messages=[
            {
                "role": "system",
                "content": (
                    "You answer questions about NFL stadium seat data for Fan XP, a "
                    "no-show detection product. You're given a list of seats "
                    f"({basis}) for one specific game, and a question about it. "
                    "Answer concisely and specifically using only the data given -- "
                    "never invent a seat, section, or price not in the list. If "
                    "asked about specific sections, filter to those and say clearly "
                    "if a requested section has none. If asked for the 'best' or "
                    "'most' sections, rank by count of seats (mention total $ value "
                    "too) and summarize the top few. Keep replies short -- this is "
                    "a text message, not a report."
                ),
            },
            {
                "role": "user",
                "content": f"Game: 49ers vs {opponent} ({game_date}).\n\nData ({basis}):\n{data_str}\n\nQuestion: {question}",
            },
        ],
    )
    return resp.choices[0].message.content


@app.route("/webhooks/telegram", methods=["POST"])
def telegram_webhook():
    """
    Receives Telegram messages sent to the Fan XP bot. Only responds to the
    configured TELEGRAM_CHAT_ID (the owner) -- anyone else messaging the bot
    is silently ignored. Verifies the request actually came from Telegram
    via the secret token header set on the webhook (see set_telegram_webhook.py).
    """
    expected_secret = os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
    if expected_secret:
        got_secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if got_secret != expected_secret:
            return jsonify({"ok": False}), 403

    update  = request.get_json(force=True) or {}
    message = update.get("message") or {}
    chat_id = str(message.get("chat", {}).get("id", ""))
    text    = (message.get("text") or "").strip()

    allowed_chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not text or not allowed_chat_id or chat_id != allowed_chat_id:
        return jsonify({"ok": True})

    try:
        answer = answer_seat_question(text)
    except Exception as e:
        answer = f"Sorry, something went wrong answering that: {e}"

    send_telegram(chat_id, answer)
    return jsonify({"ok": True})


if __name__ == "__main__":
    app.run(debug=True, port=5000)
