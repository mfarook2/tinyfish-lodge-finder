"""Core search: one TinyFish agent run per lodge, all in parallel, then one comparison table."""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Callable

import yaml

from .tinyfish import TERMINAL, TinyFishError

PRICE_PER_STEP = float(os.environ.get("TINYFISH_PRICE_PER_STEP", "0.016"))  # USD, tinyfish.ai pricing
# How many agents to run at once. Match your TinyFish account's concurrency limit; extra runs
# would only sit in TinyFish's queue. The app keeps the rest waiting locally instead.
MAX_CONCURRENT = int(os.environ.get("TINYFISH_MAX_CONCURRENT", "2"))
MAX_STEPS = int(os.environ.get("TINYFISH_MAX_STEPS", "30"))                 # per run (agent_config.max_steps)
MAX_RUN_SECONDS = int(os.environ.get("TINYFISH_MAX_RUN_SECONDS", "240"))    # per run (agent_config.max_duration_seconds)
ROOT = Path(__file__).resolve().parent.parent

OUTCOMES = ["available", "no_availability", "date_restriction", "no_public_availability", "could_not_complete"]

BASIS_TYPES = ["per_room_per_night", "per_room_total_stay", "per_person_per_night", "per_person_total_stay", "not_stated"]

OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": OUTCOMES},
        "dates_shown": {"type": "string", "description": "Check-in and check-out exactly as the page shows them"},
        "currency": {"type": "string"},
        "rooms": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "room_name": {"type": "string"},
                    "rate_name": {"type": "string", "description": "Rate plan name, e.g. Standard Rate, Fullboard, Direct Rack"},
                    "price_text": {"type": "string", "description": "Price exactly as shown, with currency"},
                    "price_amount": {"type": "number", "description": "The number only, e.g. 12710.00"},
                    "basis_type": {"type": "string", "enum": BASIS_TYPES},
                    "price_basis": {"type": "string", "description": "What the page says the price covers, in its words"},
                    "priced_for_guests": {"type": "integer", "description": "Number of adults this price is for, as shown"},
                    "max_guests": {"type": "string"},
                    "notes": {"type": "string"},
                },
                "required": ["room_name", "price_text", "price_amount", "basis_type", "priced_for_guests"],
            },
        },
        "notes": {"type": "string"},
    },
    "required": ["status", "rooms"],
}

GOAL_TEMPLATE = """You are checking public room availability on a safari lodge's own booking page.
Lodge: {name}
Trip: check-in {checkin_long} ({checkin_iso}), check-out {checkout_long} ({checkout_iso}), {nights} night(s), {adults} adult(s) sharing one room, no children.

Steps:
{engine_steps}

Rules:
- Only read what the page shows publicly. Do NOT log in, create an account, type any name, email or phone number, add a room to a booking, or submit any booking, enquiry or contact form.
- If a cookie banner appears, choose "Reject all" or the most privacy-preserving option.
- Skip rooms marked sold out, unavailable or "No Individual Room Available". Skip rates whose maximum guests is less than {adults} (for example a single rate for 1 guest).
- For each room, report the price for {adults} adult(s) whenever the page shows one. If it only shows a price for a different number of guests, report that price and set priced_for_guests to the number it is for.
- If the page only offers an enquiry form and shows no availability or prices, stop and use status "no_public_availability".
- If the page says nothing is available for these dates, use status "no_availability" with an empty rooms list.
- If the page shows a stay rule (minimum or maximum nights, arrival-day rule, closed dates), or changes the dates you set, try once more at most. If it still does not accept these exact dates, stop and use status "date_restriction", copying the page's message into notes. Never report prices for different dates.
- If you cannot set the dates or read the results, use status "could_not_complete" and explain why in notes.
- Be quick: stop as soon as you have read the results.
- Copy prices exactly as shown in price_text, put the number alone in price_amount, and do not calculate or convert anything.
- basis_type: per_room_per_night, per_room_total_stay, per_person_per_night or per_person_total_stay, only when the page makes it clear; otherwise not_stated. Put the page's own wording in price_basis.
- In dates_shown, write the check-in and check-out dates the page displays when you read the results.

Return only JSON with: status, dates_shown, currency, rooms (room_name, rate_name, price_text, price_amount, basis_type, price_basis, priced_for_guests, max_guests, notes), notes."""

ENGINE_STEPS = {
    "nightsbridge": """1. The address already contains the dates. Wait for the loading screen to finish; the results load by themselves. Check that Check-in shows {checkin_long} and Check-out shows {checkout_long} ({nights} nights). Only if the results do not appear, click "Check Availability" once. Do not use the calendar unless the dates shown are wrong.
2. For each room under "Available on these dates", click "View rates and book". This only opens a rate list on the same page. Under "Daily Rate", read the price on the "{adults} Guests" line and the rate name above it (for example "Fullboard"). This daily rate is per room per night for that many guests (basis_type per_room_per_night).
3. Do not click "Book Now" and do not change "How many Rooms/Units do you need?".""",
    "siteminder": """1. The address already contains the dates and number of adults. Check that the page shows {checkin_long} to {checkout_long} and {adults} guests; if not, set them and apply.
2. Read every room and each rate plan that allows {adults} guests, with its price and rate name. Prices on this page are for the whole stay (basis_type per_room_total_stay) unless the page says otherwise. Do not click "Select".""",
    "benson": """1. The address already contains the dates and number of adults, and the page opens on the room list for {checkin_long} to {checkout_long}. If it shows "Select your dates" instead, click "Check Available Rooms" once.
2. Skip any room showing "Sold Out" or "No Individual Room Available for the Entire Stay".
3. For each other room, click "SHOW RATES" and use ONLY the line "{adults} Adults" under "Average rate per day per occupancy": that is the price per room per night for {adults} adults (basis_type per_room_per_night, priced_for_guests {adults}). Record the rate name above it (for example "Direct Rack").
4. Ignore the "FROM ... Lowest rate for 1 adult" line. If a room has no "{adults} Adults" line after SHOW RATES, report its FROM price with basis_type not_stated and say so in notes.
5. Do not click "ADD ROOM".""",
    "resnova": """1. This page serves two lodges, Idube and Lukimbi. Report only rooms of Lukimbi Safari Lodge.
2. In the Lukimbi section, set "Your adventure dates" to {checkin_long} - {checkout_long} and click that section's "Search".
3. For each available Lukimbi room, set "Adults" to {adults} with the + and - buttons in the room card, then read the "From ZAR ..." price and the text under it (for example "for 2 adults per night"). Do not click "Add to booking".""",
}

# Slowest booking systems go first, so the whole search doesn't wait on them at the end.
ENGINE_PRIORITY = {"resnova": 0, "benson": 1, "siteminder": 2, "nightsbridge": 3}


@dataclass
class Trip:
    checkin: date
    checkout: date
    adults: int = 2

    @property
    def nights(self) -> int:
        return (self.checkout - self.checkin).days

    def validate(self) -> list[str]:
        errors = []
        if self.checkin < date.today():
            errors.append("Check-in is in the past.")
        if self.nights < 1:
            errors.append("Check-out must be after check-in.")
        if self.nights > 14:
            errors.append("Keep the stay to 14 nights or fewer.")
        if not 1 <= self.adults <= 6:
            errors.append("Adults must be between 1 and 6.")
        return errors

    def fields(self) -> dict:
        def long(d: date) -> str:
            return d.strftime("%a %d %b %Y")
        return {
            "checkin_iso": self.checkin.isoformat(), "checkout_iso": self.checkout.isoformat(),
            "checkin_long": long(self.checkin), "checkout_long": long(self.checkout),
            "checkin_dmy": self.checkin.strftime("%d-%m-%Y"), "checkout_dmy": self.checkout.strftime("%d-%m-%Y"),
            "checkin_day": self.checkin.day, "checkout_day": self.checkout.day,
            "checkin_month": self.checkin.strftime("%B"), "checkout_month": self.checkout.strftime("%B"),
            "checkin_year": self.checkin.year, "checkout_year": self.checkout.year,
            "nights": self.nights, "adults": self.adults,
        }


@dataclass
class LodgeResult:
    lodge_id: str
    name: str
    area: str
    engine: str
    url: str
    # waiting  = held in this app until a slot is free (see MAX_CONCURRENT)
    # queued   = sent to TinyFish, status PENDING (waiting in TinyFish's queue)
    # running  = TinyFish status RUNNING (the agent is working)
    # done / failed
    state: str = "waiting"
    outcome: str | None = None       # one of OUTCOMES
    run_id: str | None = None
    streaming_url: str | None = None
    steps: int | None = None
    cost_usd: float | None = None
    currency: str | None = None
    dates_shown: str | None = None
    rooms: list = field(default_factory=list)
    message: str | None = None
    submitted: float | None = None   # sent to TinyFish
    started: float | None = None     # first seen RUNNING — the run timeout counts from here
    finished: float | None = None    # when this app saw the run finish
    # ---- diagnostics (for the Performance tab and the JSON/HTML report) ----
    goal: str = ""                                   # exact goal text sent
    settings: dict = field(default_factory=dict)     # what was sent: browser_profile, agent_config, schema
    run_status: str | None = None                    # TinyFish run status at the end
    error: dict = field(default_factory=dict)        # TinyFish error object (code, category, message, ...)
    profile_hint: dict = field(default_factory=dict) # TinyFish hint about bot challenge / auth wall
    tf_created_at: str | None = None                 # TinyFish's own timestamps (more exact than polling)
    tf_started_at: str | None = None
    tf_finished_at: str | None = None
    step_log: list = field(default_factory=list)     # [{n, time, action, duration, status, screenshot}]
    video_url: str | None = None                     # presigned recording URL (expires ~15 min)
    raw_result: str | None = None                    # agent output as returned (trimmed), for debugging
    schema_used: bool | None = None
    api_ms: list = field(default_factory=list)       # latency of each call this app made to TinyFish
    submit_ms: float | None = None

    @property
    def seconds(self) -> float | None:
        """Agent working time (excludes time waiting in any queue)."""
        if self.started and self.finished:
            return round(self.finished - self.started, 1)
        return None

    @property
    def queue_seconds(self) -> float | None:
        if self.submitted and self.started:
            return round(self.started - self.submitted, 1)
        return None

    def to_dict(self) -> dict:
        d = asdict(self)
        d["seconds"] = self.seconds
        d["queue_seconds"] = self.queue_seconds
        return d


def load_lodges(path: Path | str = ROOT / "lodges.yaml") -> tuple[str, list[dict]]:
    data = yaml.safe_load(Path(path).read_text())
    return data.get("region", ""), data["lodges"]


def build_task(lodge: dict, trip: Trip) -> tuple[str, str]:
    f = trip.fields()
    url = lodge["url"].format(**f)
    steps = ENGINE_STEPS[lodge["engine"]].format(**f)
    goal = GOAL_TEMPLATE.format(name=lodge["name"], engine_steps=steps, **f)
    return url, goal


# ---------- turning the agent's answer into one shape ----------

def _parse_json_text(text: str):
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1)
    try:
        return json.loads(text)
    except ValueError:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                return None
    return None


def extract_payload(result) -> dict | None:
    """Find our JSON object in the run's `result`, wherever the agent put it."""
    if result is None:
        return None
    if isinstance(result, str):
        return extract_payload(_parse_json_text(result))
    if isinstance(result, list):
        for item in result:
            found = extract_payload(item)
            if found:
                return found
        return None
    if isinstance(result, dict):
        if "rooms" in result or result.get("status") in OUTCOMES:
            return result
        for value in result.values():
            if isinstance(value, (dict, list, str)):
                found = extract_payload(value)
                if found:
                    return found
    return None


_CURRENCY_ALIASES = {"R": "ZAR", "RAND": "ZAR", "ZAR": "ZAR", "ZAR (R)": "ZAR", "R (ZAR)": "ZAR", "ZAR R": "ZAR",
                     "$": "USD", "US$": "USD", "USD": "USD", "€": "EUR", "EUR": "EUR", "£": "GBP", "GBP": "GBP"}


def normalize_currency(currency, rooms: list) -> str | None:
    """'R', 'ZAR', 'ZAR (R)' ... -> 'ZAR'. Falls back to the symbol in the first price."""
    c = re.sub(r"\s+", " ", str(currency or "")).strip().upper()
    if c in _CURRENCY_ALIASES:
        return _CURRENCY_ALIASES[c]
    for code in ("ZAR", "USD", "EUR", "GBP"):
        if code in c:
            return code
    for room in rooms:
        text = str(room.get("price_text") or "").strip().upper()
        for code in ("ZAR", "USD", "EUR", "GBP"):
            if code in text:
                return code
        if re.match(r"^(FROM\s+)?R\s?\d", text):
            return "ZAR"
    return c or None


def apply_run(res: LodgeResult, run: dict) -> None:
    """Copy a finished run into the LodgeResult."""
    res.steps = run.get("num_of_steps")
    res.cost_usd = round(res.steps * PRICE_PER_STEP, 3) if res.steps is not None else None
    res.streaming_url = run.get("streaming_url") or res.streaming_url
    res.finished = time.time()
    status = run.get("status")
    error = run.get("error") or {}
    res.run_status = status
    res.error = {k: error.get(k) for k in ("code", "category", "message", "retry_after", "help_url") if error.get(k)}
    res.profile_hint = run.get("profile_hint") or error.get("profile_hint") or {}
    res.tf_created_at, res.tf_started_at, res.tf_finished_at = (run.get("created_at"), run.get("started_at"),
                                                                  run.get("finished_at"))
    res.video_url = run.get("video_url")
    res.step_log = [{"n": i + 1, "time": st.get("timestamp"), "action": st.get("action") or "",
                     "duration": st.get("duration"), "status": st.get("status"),
                     "screenshot": st.get("screenshot") if str(st.get("screenshot") or "").startswith("http") else None}
                    for i, st in enumerate(run.get("steps") or []) if isinstance(st, dict)]
    raw = run.get("result")
    res.raw_result = (json.dumps(raw) if not isinstance(raw, str) else raw)[:4000] if raw is not None else None

    if res.started is None:  # finished before we ever saw it RUNNING
        res.started = res.submitted
    if status != "COMPLETED":
        res.state, res.outcome = "failed", "could_not_complete"
        label = " ".join(x for x in (error.get("code"), error.get("category")) if x)
        res.message = f"{status} ({label}): {error.get('message', '')}" if label else f"{status}: {error.get('message', '')}"
        return

    result = run.get("result")
    if isinstance(result, dict) and result.get("status") == "failure":  # the goal itself failed
        res.state, res.outcome = "failed", "could_not_complete"
        res.message = f"Agent could not finish: {result.get('reason', 'no reason given')}"
        return

    payload = extract_payload(result)
    if not payload:
        res.state, res.outcome = "failed", "could_not_complete"
        res.message = "Run finished but no JSON result was found."
        return

    res.state = "done"
    res.outcome = payload.get("status") if payload.get("status") in OUTCOMES else (
        "available" if payload.get("rooms") else "no_availability")
    res.dates_shown = payload.get("dates_shown")
    res.rooms = [r for r in (payload.get("rooms") or []) if isinstance(r, dict)]
    res.currency = normalize_currency(payload.get("currency"), res.rooms)
    res.message = payload.get("notes")
    if res.outcome == "available" and not res.rooms:
        res.outcome = "no_availability"


# ---------- the runner ----------

def run_search(trip: Trip, lodges: list[dict], client, *,
               on_update: Callable[[list[LodgeResult]], None] | None = None,
               poll_interval: float = 3.0,
               max_concurrent: int = MAX_CONCURRENT,
               run_timeout: float = MAX_RUN_SECONDS + 60,   # safety net, counted from RUNNING
               queue_timeout: float = 1200.0,               # give up if TinyFish never starts it
               use_schema: bool = True,
               meta: dict | None = None) -> list[LodgeResult]:
    """Keep at most `max_concurrent` runs at TinyFish; start the next lodge when one finishes.
    If `meta` is given, it is filled with search-level settings and timings for the diagnostics."""
    meta = meta if meta is not None else {}
    meta.update({"started": time.time(), "max_concurrent": max_concurrent, "poll_interval": poll_interval,
                 "run_timeout": run_timeout, "price_per_step": PRICE_PER_STEP,
                 "requested_agent_config": {"max_steps": MAX_STEPS, "max_duration_seconds": MAX_RUN_SECONDS},
                 "mock": type(client).__name__ == "MockClient"})
    results = [LodgeResult(l["id"], l["name"], l.get("area", ""), l["engine"], "") for l in lodges]
    tasks = {}
    for lodge, res in zip(lodges, results):
        res.url, goal = build_task(lodge, trip)
        tasks[res.lodge_id] = goal
    notify = on_update or (lambda _r: None)
    agent_config = {}
    if MAX_STEPS > 0:
        agent_config["max_steps"] = MAX_STEPS
    if MAX_RUN_SECONDS > 0:
        agent_config["max_duration_seconds"] = MAX_RUN_SECONDS
    dropped: list[str] = []  # optional settings this account refused; reported once

    def start(res: LodgeResult) -> None:
        """Start a run. If the account refuses an optional setting (custom max steps, run duration,
        output schema), drop that setting for this and every later lodge and try again."""
        nonlocal use_schema
        goal = tasks[res.lodge_id]
        res.goal = goal
        for _ in range(4):
            try:
                t0 = time.time()
                res.run_id = client.start_run(res.url, goal, output_schema=OUTPUT_SCHEMA if use_schema else None,
                                              agent_config=agent_config or None)
                res.submit_ms = round((time.time() - t0) * 1000)
                res.state, res.submitted = "queued", time.time()
                res.schema_used = use_schema
                res.settings = {"browser_profile": "lite", "agent_config": dict(agent_config),
                                "output_schema": use_schema, "refused_by_account": list(dropped)}
                if dropped:
                    res.message = "Account does not allow: " + ", ".join(dropped)
                return
            except TinyFishError as e:
                msg = str(e).lower()
                if e.status and 400 <= e.status < 500 and e.status != 429:
                    if "max_steps" in agent_config and "step" in msg:
                        agent_config.pop("max_steps"); dropped.append("custom max steps")
                        continue
                    if "max_duration_seconds" in agent_config and ("duration" in msg or "time limit" in msg):
                        agent_config.pop("max_duration_seconds"); dropped.append("custom run duration")
                        continue
                    if use_schema and ("schema" in msg or e.status == 400):
                        use_schema = False; dropped.append("output schema")
                        continue
                res.state, res.outcome, res.message = "failed", "could_not_complete", f"Could not start: {e}"
                res.finished = time.time()
                return
        res.state, res.outcome, res.message = "failed", "could_not_complete", "Could not start after retries."
        res.finished = time.time()

    active = lambda: [r for r in results if r.state in ("queued", "running")]

    while True:
        # fill free slots
        for res in sorted(results, key=lambda r: ENGINE_PRIORITY.get(r.engine, 9)):
            if len(active()) >= max_concurrent:
                break
            if res.state == "waiting":
                start(res)
        notify(results)
        if not active() and not any(r.state == "waiting" for r in results):
            break
        time.sleep(poll_interval)

        for res in active():
            try:
                t0 = time.time()
                run = client.get_run(res.run_id)
                res.api_ms.append(round((time.time() - t0) * 1000))
            except TinyFishError as e:
                res.message = f"Polling error (will retry): {e}"
                continue
            status = run.get("status")
            res.streaming_url = run.get("streaming_url") or res.streaming_url
            if status == "RUNNING" and res.state == "queued":
                res.state, res.started, res.message = "running", time.time(), None
            elif status == "PENDING":
                res.message = "Waiting in TinyFish queue"
            if status in TERMINAL:
                try:  # one last fetch with step screenshot links, for the diagnostics
                    t0 = time.time()
                    run = client.get_run(res.run_id, screenshots="url")
                    res.api_ms.append(round((time.time() - t0) * 1000))
                except (TinyFishError, TypeError):
                    pass
                apply_run(res, run)
                continue
            now = time.time()
            if res.state == "running" and now - res.started > run_timeout:
                client.cancel_run(res.run_id)
                res.state, res.outcome, res.finished = "failed", "could_not_complete", now
                res.message = f"Agent ran over {int(run_timeout)}s; run cancelled."
            elif res.state == "queued" and now - res.submitted > queue_timeout:
                client.cancel_run(res.run_id)
                res.state, res.outcome, res.finished = "failed", "could_not_complete", now
                res.message = f"Never started: waited {int(queue_timeout)}s in TinyFish queue; cancelled."
    meta["finished"] = time.time()
    meta["refused_by_account"] = list(dropped)
    meta["output_schema_used"] = use_schema
    return results


# ---------- output ----------

def summary(results: list[LodgeResult]) -> dict:
    steps = sum(r.steps or 0 for r in results)
    return {
        "lodges": len(results),
        "available": sum(r.outcome == "available" for r in results),
        "no_availability": sum(r.outcome == "no_availability" for r in results),
        "date_restriction": sum(r.outcome == "date_restriction" for r in results),
        "no_public_availability": sum(r.outcome == "no_public_availability" for r in results),
        "could_not_complete": sum(r.outcome == "could_not_complete" for r in results),
        "steps": steps,
        "cost_usd": round(steps * PRICE_PER_STEP, 2),
    }


def _amount(room: dict) -> float | None:
    v = room.get("price_amount")
    if isinstance(v, (int, float)) and v > 0:
        return float(v)
    m = re.search(r"\d[\d,]*(?:\.\d+)?", str(room.get("price_text") or "").replace(" ", ""))
    return float(m.group(0).replace(",", "")) if m else None


def trip_total(room: dict, trip: Trip) -> tuple[float | None, str]:
    """Cost of the whole trip for this room, worked out by this code (not the agent).
    Only when the basis is clear and the price is for the trip's number of adults."""
    amount, basis = _amount(room), room.get("basis_type")
    guests = room.get("priced_for_guests")
    if amount is None or basis not in BASIS_TYPES or basis == "not_stated":
        return None, "basis not stated"
    if basis.startswith("per_room"):
        if guests not in (None, trip.adults):
            return None, f"priced for {guests} adult(s)"
        return (amount * trip.nights if basis == "per_room_per_night" else amount), ""
    # per person
    total = amount * trip.adults * (trip.nights if basis == "per_person_per_night" else 1)
    return total, "per person × adults"


def table_rows(results: list[LodgeResult], trip: Trip | None = None) -> list[dict]:
    """One row per room (or one row per lodge when there are no rooms)."""
    rows = []
    for r in results:
        base = {"lodge": r.name, "area": r.area, "outcome": r.outcome or r.state,
                "steps": r.steps, "cost_usd": r.cost_usd, "replay": r.streaming_url or ""}
        if r.rooms:
            for room in r.rooms:
                total, why = trip_total(room, trip) if trip else (None, "")
                rows.append({**base, "room": room.get("room_name", ""), "rate": room.get("rate_name", ""),
                             "price": room.get("price_text", ""), "basis": room.get("price_basis", ""),
                             "basis_type": room.get("basis_type", ""), "guests": room.get("priced_for_guests"),
                             "trip_total": round(total, 2) if total is not None else None,
                             "flag": why, "notes": room.get("notes", "")})
        else:
            rows.append({**base, "room": "", "rate": "", "price": "", "basis": "", "basis_type": "", "guests": None,
                         "trip_total": None, "flag": "", "notes": r.message or ""})
    return rows


def cheapest_by_lodge(results: list[LodgeResult], trip: Trip) -> list[dict]:
    """Lowest trip total per lodge (lodges without a comparable price are listed last)."""
    out = []
    for r in results:
        priced = [(row["trip_total"], row) for row in table_rows([r], trip) if row["trip_total"] is not None]
        if priced:
            total, row = min(priced, key=lambda x: x[0])
            out.append({"lodge": r.name, "area": r.area, "room": row["room"], "rate": row["rate"],
                        "trip_total": total, "currency": r.currency or "", "note": row["flag"]})
        else:
            why = ("no comparable price" if r.rooms else (r.outcome or r.state)).replace("_", " ")
            out.append({"lodge": r.name, "area": r.area, "room": "", "rate": "", "trip_total": None,
                        "currency": r.currency or "", "note": why})
    return sorted(out, key=lambda x: (x["trip_total"] is None, x["trip_total"] or 0))
