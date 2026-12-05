"""Performance and diagnostic numbers for one search, worked out after the runs finish.

Everything here is derived from what TinyFish returned (timestamps, steps, errors) plus this app's own
timings, so tuning later means reading the report, not re-running the search.
"""
from __future__ import annotations

import re
import statistics
from collections import Counter
from datetime import datetime, timezone

from .search import LodgeResult, Trip, table_rows

# How a free-text step action is classified (first match wins). TinyFish has no action-type field.
ACTION_TYPES = [
    ("click", r"\b(click|tap|press|select|choose|toggle|check the box|open the (?:menu|dropdown|calendar))\b"),
    ("type", r"\b(type|enter|fill|input|write)\b"),
    ("scroll", r"\bscroll"),
    ("navigate", r"\b(navigate|go to|goto|open (?:the )?(?:url|page|link)|visit|load|reload|go back)\b"),
    ("wait", r"\b(wait|pause|sleep)\b"),
    ("read", r"\b(read|extract|look|observe|verify|check|confirm|review|identify|find|locate|note|capture|record)\b"),
]
ACTION_ORDER = [name for name, _ in ACTION_TYPES] + ["other"]


def classify(action: str) -> str:
    text = (action or "").lower()
    for name, pattern in ACTION_TYPES:
        if re.search(pattern, text):
            return name
    return "other"


def parse_iso(value) -> datetime | None:
    if not value:
        return None
    s = str(value).strip().replace("Z", "+00:00")
    m = re.match(r"(.*?\.\d{1,6})\d*(.*)$", s)  # trim fractions beyond microseconds
    if m:
        s = m.group(1) + m.group(2)
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def parse_duration(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().lower()
    m = re.match(r"^([\d.]+)\s*ms$", s)
    if m:
        return float(m.group(1)) / 1000
    m = re.match(r"^([\d.]+)\s*s(ec(onds?)?)?$", s)
    if m:
        return float(m.group(1))
    m = re.match(r"^(\d+):(\d+):([\d.]+)$", s)
    if m:
        return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    try:
        return float(s)
    except ValueError:
        return None


def _secs(a: datetime | None, b: datetime | None) -> float | None:
    if a and b:
        return round((b - a).total_seconds(), 1)
    return None


def _r(v, n=1):
    return None if v is None else round(v, n)


def _dates_ok(dates_shown: str | None, trip: Trip) -> bool | None:
    if not dates_shown or "MOCK" in str(dates_shown):
        return None
    text = str(dates_shown)
    def has(d):
        day = rf"\b0?{d.day}\b"
        month = d.strftime("%b")
        return bool(re.search(day, text)) and (month.lower() in text.lower() or d.isoformat() in text
                                                 or f"{d.month:02d}" in text)
    return has(trip.checkin) and has(trip.checkout)


def lodge_diagnostics(r: LodgeResult, trip: Trip, t0: float) -> dict:
    created, started, finished = parse_iso(r.tf_created_at), parse_iso(r.tf_started_at), parse_iso(r.tf_finished_at)
    queue_s = _secs(created, started) if created and started else r.queue_seconds
    agent_s = _secs(started, finished) if started and finished else r.seconds
    timing_source = "TinyFish timestamps" if (created and started and finished) else "app polling (±poll interval)"

    steps = r.step_log or []
    durations = [parse_duration(s.get("duration")) for s in steps]
    known = [d for d in durations if d is not None]
    step_sum = round(sum(known), 1) if known else None
    kinds = [classify(s.get("action", "")) for s in steps]
    counts = Counter(kinds)
    failed_steps = sum(1 for s in steps if str(s.get("status", "")).upper() == "FAILED")

    # repeated actions: same action text back to back is usually the agent retrying or looping
    norm = [re.sub(r"\W+", " ", (s.get("action") or "").lower()).strip() for s in steps]
    repeats, streak, max_streak = 0, 1, 1 if steps else 0
    for i in range(1, len(norm)):
        if norm[i] and norm[i] == norm[i - 1]:
            repeats += 1
            streak += 1
            max_streak = max(max_streak, streak)
        else:
            streak = 1

    first_step_at = parse_iso(steps[0].get("time")) if steps else None
    first_action_s = _secs(started, first_step_at) if started and first_step_at else None

    slowest = sorted(
        [{"n": s["n"], "action": s.get("action", ""), "seconds": d, "type": k}
         for s, d, k in zip(steps, durations, kinds) if d is not None],
        key=lambda x: -x["seconds"])[:3]

    rows = [row for row in table_rows([r], trip) if row["room"]]
    comparable = [row for row in rows if row["trip_total"] is not None]
    not_comparable = Counter(row["flag"] or "no price" for row in rows if row["trip_total"] is None)
    polls = r.api_ms[:-1] if len(r.api_ms) > 1 else r.api_ms

    d = {
        "lodge": r.name, "lodge_id": r.lodge_id, "engine": r.engine, "outcome": r.outcome or r.state,
        "run_id": r.run_id, "run_status": r.run_status, "url": r.url, "replay": r.streaming_url,
        "video_url": r.video_url,
        "timeline": {  # seconds from the start of the search (this app's clock)
            "sent": _r(r.submitted - t0) if r.submitted else None,
            "running": _r(r.started - t0) if r.started else None,
            "done": _r(r.finished - t0) if r.finished else None,
        },
        "latency": {
            "queue_s": queue_s, "agent_s": agent_s, "timing_source": timing_source,
            "first_action_s": first_action_s,
            "step_time_s": step_sum,
            "between_steps_s": (round(agent_s - step_sum, 1) if agent_s is not None and step_sum is not None
                                and agent_s >= step_sum else None),
            "submit_ms": r.submit_ms, "polls": len(polls),
            "poll_ms_avg": round(statistics.mean(polls)) if polls else None,
            "poll_ms_max": max(polls) if polls else None,
        },
        "steps": {
            "total": r.steps, "logged": len(steps), "by_type": {k: counts.get(k, 0) for k in ACTION_ORDER},
            "clicks": counts.get("click", 0), "failed": failed_steps, "repeated": repeats,
            "longest_repeat_streak": max_streak, "slowest": slowest,
            "per_room": round(r.steps / len(rows), 1) if r.steps and rows else None,
        },
        "quality": {
            "rooms": len(rows), "comparable": len(comparable), "not_comparable": dict(not_comparable),
            "dates_shown": r.dates_shown, "dates_match": _dates_ok(r.dates_shown, trip),
            "currency": r.currency, "schema_used": r.schema_used,
        },
        "cost": {
            "usd": r.cost_usd,
            "per_comparable_price": round(r.cost_usd / len(comparable), 3) if r.cost_usd and comparable else None,
        },
        "error": r.error, "profile_hint": r.profile_hint, "message": r.message,
        "settings": r.settings, "goal": r.goal, "raw_result": r.raw_result,
        "step_log": [{**s, "type": k} for s, k in zip(steps, kinds)],
    }
    d["hints"] = lodge_hints(d)
    return d


def lodge_hints(d: dict) -> list[str]:
    h = []
    st, lat, q = d["steps"], d["latency"], d["quality"]
    name = d["lodge"]
    if d["error"]:
        cat = d["error"].get("category")
        advice = {"SYSTEM_FAILURE": "TinyFish-side problem; retrying usually works.",
                  "AGENT_FAILURE": "the agent gave up; open the replay and tighten this booking system's steps.",
                  "BILLING_FAILURE": "check your TinyFish balance.",
                  }.get(cat, "see the error message.")
        h.append(f"{name}: run failed ({cat or 'unknown'}) — {advice}")
    elif d["outcome"] == "could_not_complete":
        reason = re.sub(r"^Agent could not finish:\s*", "", d["message"] or "no reason given")
        h.append(f"{name}: the agent could not finish ({reason}). Open the browser view or step log to see where it stopped.")
    if d["profile_hint"]:
        h.append(f"{name}: TinyFish reports a {d['profile_hint'].get('reason', 'bot challenge / login wall')} — "
                 "try browser_profile 'stealth' for this lodge.")
    if (st["total"] or 0) > 20:
        h.append(f"{name}: {st['total']} steps ({st['clicks']} clicks, {st['repeated']} repeated). Check its step log "
                 "for steps that could be skipped, then tighten the steps for its booking system in ENGINE_STEPS.")
    if st["longest_repeat_streak"] >= 3:
        h.append(f"{name}: the same action ran {st['longest_repeat_streak']} times in a row — likely a loop "
                 "(date picker or a button that did not respond).")
    if st["failed"]:
        h.append(f"{name}: {st['failed']} step(s) failed.")
    if st["slowest"] and st["slowest"][0]["seconds"] >= 15:
        s = st["slowest"][0]
        h.append(f"{name}: one step took {s['seconds']:.0f}s (\"{s['action'][:60]}\") — usually a slow page load.")
    if q["dates_match"] is False:
        h.append(f"{name}: the page showed '{q['dates_shown']}', which does not look like the requested dates.")
    if q["rooms"] and q["comparable"] < q["rooms"]:
        reasons = ", ".join(f"{k} ×{v}" for k, v in q["not_comparable"].items())
        h.append(f"{name}: {q['rooms'] - q['comparable']} of {q['rooms']} prices not comparable ({reasons}).")
    if q["schema_used"] is False:
        h.append(f"{name}: sent without output_schema (account refused it); JSON came from the goal instructions only.")
    return h


def search_diagnostics(results: list[LodgeResult], trip: Trip, meta: dict) -> dict:
    t0 = meta.get("started") or min((r.submitted for r in results if r.submitted), default=0)
    t1 = meta.get("finished") or max((r.finished for r in results if r.finished), default=t0)
    lodges = [lodge_diagnostics(r, trip, t0) for r in results]
    wall = round(t1 - t0, 1) if t0 and t1 else None
    conc = meta.get("max_concurrent") or 1

    q = [l["latency"]["queue_s"] for l in lodges if l["latency"]["queue_s"] is not None]
    a = [l["latency"]["agent_s"] for l in lodges if l["latency"]["agent_s"] is not None]
    first = [l["latency"]["first_action_s"] for l in lodges if l["latency"]["first_action_s"] is not None]
    polls = [ms for r in results for ms in r.api_ms]
    submits = [r.submit_ms for r in results if r.submit_ms is not None]
    steps = sum(r.steps or 0 for r in results)
    clicks = sum(l["steps"]["clicks"] for l in lodges)
    cost = round(steps * meta.get("price_per_step", 0.016), 2)
    priced = [l for l in lodges if l["quality"]["comparable"]]
    occupied = sum(q) + sum(a)  # time runs held a slot (queued at TinyFish or running)

    engines = {}
    for l in lodges:
        e = engines.setdefault(l["engine"], {"lodges": 0, "priced": 0, "steps": [], "clicks": [], "agent_s": [], "queue_s": []})
        e["lodges"] += 1
        e["priced"] += 1 if l["quality"]["comparable"] else 0
        for key, val in (("steps", l["steps"]["total"]), ("clicks", l["steps"]["clicks"]),
                         ("agent_s", l["latency"]["agent_s"]), ("queue_s", l["latency"]["queue_s"])):
            if val is not None:
                e[key].append(val)
    by_engine = [{"engine": k, "lodges": v["lodges"], "priced": v["priced"],
                  "avg_steps": _r(statistics.mean(v["steps"])) if v["steps"] else None,
                  "avg_clicks": _r(statistics.mean(v["clicks"])) if v["clicks"] else None,
                  "avg_agent_s": _r(statistics.mean(v["agent_s"])) if v["agent_s"] else None,
                  "avg_queue_s": _r(statistics.mean(v["queue_s"])) if v["queue_s"] else None,
                  "cost_usd": round(sum(v["steps"]) * meta.get("price_per_step", 0.016), 2)}
                 for k, v in engines.items()]
    by_engine.sort(key=lambda e: -(e["avg_steps"] or 0))

    totals = {
        "wall_s": wall, "lodges": len(results), "priced_lodges": len(priced),
        "success_rate": round(len(priced) / len(results), 2) if results else None,
        "steps": steps, "clicks": clicks, "cost_usd": cost,
        "cost_per_priced_lodge": round(cost / len(priced), 2) if priced else None,
        "queue_s_total": round(sum(q), 1), "queue_s_avg": _r(statistics.mean(q)) if q else None,
        "queue_s_max": max(q) if q else None,
        "agent_s_total": round(sum(a), 1), "agent_s_avg": _r(statistics.mean(a)) if a else None,
        "agent_s_max": max(a) if a else None,
        "first_action_s_avg": _r(statistics.mean(first)) if first else None,
        "queue_share": round(sum(q) / occupied, 2) if occupied else None,
        "slot_use": round(occupied / (wall * conc), 2) if wall else None,
        "api_submit_ms_avg": round(statistics.mean(submits)) if submits else None,
        "api_poll_ms_avg": round(statistics.mean(polls)) if polls else None,
        "api_poll_ms_max": max(polls) if polls else None,
        "api_calls": len(polls) + len(submits),
        # what the same work would take with more slots, ignoring per-run start-up (rough guide)
        "est_wall_s_at": {n: round(occupied / n, 0) for n in (2, 4, 8)} if occupied else {},
    }
    settings = {
        "concurrency": conc, "poll_interval_s": meta.get("poll_interval"), "run_timeout_s": meta.get("run_timeout"),
        "requested_agent_config": meta.get("requested_agent_config"),
        "refused_by_account": meta.get("refused_by_account") or [],
        "output_schema_used": meta.get("output_schema_used"), "browser_profile": "lite",
        "price_per_step_usd": meta.get("price_per_step"), "mock": meta.get("mock", False),
    }
    return {"totals": totals, "by_engine": by_engine, "lodges": lodges, "settings": settings,
            "hints": search_hints(totals, settings, lodges, by_engine)}


def search_hints(t: dict, settings: dict, lodges: list[dict], by_engine: list[dict]) -> list[str]:
    h = []
    if settings["mock"]:
        h.append("MOCK MODE: these numbers are from fake runs, not TinyFish.")
    if t["queue_share"] is not None and t["queue_share"] >= 0.25:
        h.append(f"{int(t['queue_share'] * 100)}% of the time runs held a slot was spent waiting for TinyFish to start "
                 f"them (avg {t['queue_s_avg']}s, max {t['queue_s_max']}s per run). This is start-up time on TinyFish's "
                 "side; more concurrent runs hide it, fewer runs per search avoid it.")
    if t["est_wall_s_at"]:
        est = t["est_wall_s_at"]
        h.append(f"With the same runs, {settings['concurrency']} at a time took {t['wall_s']:.0f}s. Rough estimate: "
                 f"4 at a time ≈ {est.get(4, 0):.0f}s, 8 at a time ≈ {est.get(8, 0):.0f}s "
                 "(set TINYFISH_MAX_CONCURRENT to your plan's limit).")
    if t["slot_use"] is not None and t["slot_use"] < 0.7:
        h.append(f"Slots were busy {int(t['slot_use'] * 100)}% of the search — part of the time was spent polling "
                 f"(every {settings['poll_interval_s']}s) or waiting for the last run to finish.")
    if settings["refused_by_account"]:
        h.append("Settings your TinyFish account refused (dropped automatically): " +
                 ", ".join(settings["refused_by_account"]) + ".")
    if by_engine and len(by_engine) > 1 and by_engine[0]["avg_steps"] and by_engine[-1]["avg_steps"]:
        slow, fast = by_engine[0], by_engine[-1]
        if slow["avg_steps"] >= 2 * fast["avg_steps"]:
            h.append(f"Booking system '{slow['engine']}' averages {slow['avg_steps']} steps vs "
                     f"{fast['avg_steps']} for '{fast['engine']}' — the first place to look for savings.")
    for l in lodges:
        h.extend(l["hints"])
    return h
