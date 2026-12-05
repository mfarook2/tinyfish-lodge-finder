#!/usr/bin/env python3
"""Command-line version.

  python cli.py --checkin 2027-02-10 --checkout 2027-02-12 --adults 2
  python cli.py --checkin 2027-02-10 --checkout 2027-02-12 --lodges pondoro,garonga
  python cli.py --list
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import date

from lodgefinder.mock import make_client
from lodgefinder.diagnostics import search_diagnostics
from lodgefinder.report import save_report
from lodgefinder.search import (MAX_CONCURRENT, MAX_RUN_SECONDS, MAX_STEPS, Trip, cheapest_by_lodge, load_lodges,
                                run_search, summary, table_rows)
from lodgefinder.tinyfish import TinyFishError


def parse_args():
    p = argparse.ArgumentParser(description="Live lodge availability via TinyFish web agents")
    p.add_argument("--checkin", help="YYYY-MM-DD")
    p.add_argument("--checkout", help="YYYY-MM-DD")
    p.add_argument("--adults", type=int, default=2)
    p.add_argument("--lodges", help="comma-separated lodge ids (default: all). See --list")
    p.add_argument("--list", action="store_true", help="list lodges and exit")
    p.add_argument("--concurrency", type=int, default=None,
                   help="agents at once (default TINYFISH_MAX_CONCURRENT or 2; match your TinyFish account limit)")
    p.add_argument("--no-schema", action="store_true", help="don't send output_schema (JSON asked for in the goal only)")
    return p.parse_args()


def short(text, n):
    text = "" if text is None else str(text)
    return text if len(text) <= n else text[: n - 1] + "…"


def money(v):
    return "" if v is None else f"{v:,.0f}"


def print_table(results, trip):
    print(f"\nCHEAPEST PER LODGE — {trip.nights} nights, {trip.adults} adults (trip total worked out from the price shown)")
    for c in cheapest_by_lodge(results, trip):
        total = f"{c['currency']} {money(c['trip_total'])}".strip() if c["trip_total"] is not None else "—"
        print(f"  {short(c['lodge'], 26).ljust(26)}  {total.rjust(14)}  {short(c['room'], 28).ljust(28)}  {c['note']}")

    cols = [("lodge", 22), ("room", 24), ("rate", 14), ("price", 18), ("guests", 6), ("trip_total", 11), ("flag", 22), ("steps", 5)]
    print("\nALL ROOMS")
    print("  ".join(name.upper().replace("_", " ").ljust(w) for name, w in cols))
    print("  ".join("-" * w for _, w in cols))
    for row in table_rows(results, trip):
        row = {**row, "trip_total": money(row["trip_total"]), "flag": row["flag"] or ("" if row["room"] else row["outcome"])}
        print("  ".join(short(row.get(name), w).ljust(w) for name, w in cols))


def secs(v):
    return "—" if v is None else f"{v:.0f}s"


def print_performance(d):
    t = d["totals"]
    print(f"\nPERFORMANCE — {secs(t['wall_s'])} total · {t['steps']} steps · {t['clicks']} clicks · "
          f"${t['cost_usd']:.2f} · {t['priced_lodges']}/{t['lodges']} lodges priced")
    print(f"  queue wait avg {secs(t['queue_s_avg'])} (max {secs(t['queue_s_max'])}) · agent time avg "
          f"{secs(t['agent_s_avg'])} (max {secs(t['agent_s_max'])}) · first action avg {secs(t['first_action_s_avg'])} · "
          f"API status check avg {'—' if t['api_poll_ms_avg'] is None else t['api_poll_ms_avg']} ms")
    cols = [("lodge", 24), ("engine", 12), ("steps", 5), ("clicks", 6), ("repeat", 6), ("queue", 6), ("agent", 6),
            ("prices", 7), ("cost", 6)]
    print("  " + "  ".join(n.upper().ljust(w) for n, w in cols))
    for l in d["lodges"]:
        vals = {"lodge": l["lodge"], "engine": l["engine"], "steps": l["steps"]["total"] if l["steps"]["total"] is not None else "—",
                "clicks": l["steps"]["clicks"], "repeat": l["steps"]["repeated"], "queue": secs(l["latency"]["queue_s"]),
                "agent": secs(l["latency"]["agent_s"]), "prices": f"{l['quality']['comparable']}/{l['quality']['rooms']}",
                "cost": f"${l['cost']['usd']:.2f}" if l["cost"]["usd"] is not None else "—"}
        print("  " + "  ".join(short(vals[n], w).ljust(w) for n, w in cols))
    if d["hints"]:
        print("\nTUNING HINTS")
        for h in d["hints"]:
            print(f"  - {h}")


def main():
    args = parse_args()
    region, lodges = load_lodges()

    if args.list:
        print(f"Region: {region}")
        for l in lodges:
            print(f"  {l['id']:18} {l['name']:28} {l['area']:18} {l['engine']}")
        return 0

    if not (args.checkin and args.checkout):
        print("Give --checkin and --checkout (YYYY-MM-DD), or --list.", file=sys.stderr)
        return 2
    try:
        trip = Trip(date.fromisoformat(args.checkin), date.fromisoformat(args.checkout), args.adults)
    except ValueError:
        print("Dates must be YYYY-MM-DD.", file=sys.stderr)
        return 2
    if errors := trip.validate():
        print("\n".join(errors), file=sys.stderr)
        return 2

    if args.lodges:
        wanted = {x.strip() for x in args.lodges.split(",")}
        unknown = wanted - {l["id"] for l in lodges}
        if unknown:
            print(f"Unknown lodge ids: {', '.join(sorted(unknown))}. See --list.", file=sys.stderr)
            return 2
        lodges = [l for l in lodges if l["id"] in wanted]

    try:
        client = make_client()
    except TinyFishError as e:
        print(e, file=sys.stderr)
        return 2

    concurrency = args.concurrency or MAX_CONCURRENT
    print(f"{region}: {trip.checkin} → {trip.checkout} ({trip.nights} nights), {trip.adults} adults, "
          f"{len(lodges)} lodges — {concurrency} TinyFish agents at a time "
          f"(max {MAX_STEPS} steps / {MAX_RUN_SECONDS}s each)…")
    seen: dict[str, str] = {}
    t0 = time.time()

    def on_update(results):
        for r in results:
            key = f"{r.state}|{bool(r.streaming_url)}"
            if seen.get(r.lodge_id) == key:
                continue
            seen[r.lodge_id] = key
            elapsed = f"{time.time() - t0:5.0f}s"
            if r.state == "waiting":
                continue
            if r.state == "queued":
                print(f"{elapsed}  · {r.name}: sent, waiting in TinyFish queue")
            elif r.state == "running" and r.streaming_url:
                print(f"{elapsed}  ▶ {r.name}: agent running — live view {r.streaming_url}")
            elif r.state == "running":
                print(f"{elapsed}  ▶ {r.name}: agent running")
            elif r.state in ("done", "failed"):
                extra = f"{len(r.rooms)} room(s)" if r.rooms else (r.message or "")
                print(f"{elapsed}  ✓ {r.name}: {r.outcome} — {short(extra, 70)} [{r.steps or 0} steps]")

    meta: dict = {}
    results = run_search(trip, lodges, client, on_update=on_update, max_concurrent=concurrency,
                         use_schema=not args.no_schema, meta=meta)
    print_table(results, trip)
    s = summary(results)
    print(f"\n{s['available']} with rooms, {s['no_availability']} full, {s['date_restriction']} date rule, "
          f"{s['no_public_availability']} enquiry-only, {s['could_not_complete']} could not complete")
    print_performance(search_diagnostics(results, trip, meta))
    paths = save_report(trip, results, meta, region)
    print("\nSaved:")
    for label, key in (("Report (open in a browser)", "html"), ("Rooms CSV", "rooms_csv"),
                       ("Performance CSV", "performance_csv"), ("Full JSON", "json")):
        print(f"  {label:27} {paths[key]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
