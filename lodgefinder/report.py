"""Saving a search: rooms CSV, performance CSV, full JSON (with diagnostics) and a self-contained HTML report."""
from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .diagnostics import search_diagnostics
from .search import ROOT, LodgeResult, Trip, cheapest_by_lodge, summary, table_rows

REPORTS = ROOT / "reports"
TEMPLATES = ROOT / "templates"


def page_context(trip: Trip, results: list[LodgeResult], meta: dict, region: str, *, done: bool,
                 status_text: str, error: str | None = None) -> dict:
    """Everything the Results and Performance templates need."""
    return {
        "region": region, "trip": trip, "results": results, "s": summary(results), "done": done,
        "rows": table_rows(results, trip) if done else [],
        "cheapest": cheapest_by_lodge(results, trip) if done else [],
        "d": search_diagnostics(results, trip, meta),
        "concurrency": meta.get("max_concurrent"), "status_text": status_text, "error": error,
        "mock": meta.get("mock", False),
    }


def render_report_html(ctx: dict) -> str:
    env = Environment(loader=FileSystemLoader(str(TEMPLATES)), autoescape=select_autoescape(["html"]))
    return env.get_template("report.html").render(**ctx, static_report=True, tabs=None, show_new_search=False,
                                                  downloads=None)


def save_report(trip: Trip, results: list[LodgeResult], meta: dict, region: str = "",
                out_dir: Path | str = REPORTS) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    base = out_dir / f"search-{trip.checkin.isoformat()}-{stamp}"
    diag = search_diagnostics(results, trip, meta)

    rows = table_rows(results, trip)
    rooms_csv = base.with_name(base.name + "-rooms.csv")
    with rooms_csv.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()) if rows else ["lodge"])
        w.writeheader()
        w.writerows(rows)

    perf_csv = base.with_name(base.name + "-performance.csv")
    with perf_csv.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["lodge", "engine", "outcome", "steps", "clicks", "type", "scroll", "navigate", "wait", "read",
                    "other", "repeated", "failed_steps", "queue_s", "agent_s", "first_action_s", "step_time_s",
                    "between_steps_s", "submit_ms", "polls", "poll_ms_avg", "rooms", "comparable", "dates_match",
                    "cost_usd", "run_id", "error_category", "error_message"])
        for l in diag["lodges"]:
            bt, lat = l["steps"]["by_type"], l["latency"]
            w.writerow([l["lodge"], l["engine"], l["outcome"], l["steps"]["total"], bt["click"], bt["type"],
                        bt["scroll"], bt["navigate"], bt["wait"], bt["read"], bt["other"], l["steps"]["repeated"],
                        l["steps"]["failed"], lat["queue_s"], lat["agent_s"], lat["first_action_s"],
                        lat["step_time_s"], lat["between_steps_s"], lat["submit_ms"], lat["polls"],
                        lat["poll_ms_avg"], l["quality"]["rooms"], l["quality"]["comparable"],
                        l["quality"]["dates_match"], l["cost"]["usd"], l["run_id"],
                        (l["error"] or {}).get("category"), (l["error"] or {}).get("message")])

    json_path = base.with_suffix(".json")
    json_path.write_text(json.dumps({
        "saved": datetime.now().isoformat(timespec="seconds"), "region": region,
        "trip": {"checkin": trip.checkin.isoformat(), "checkout": trip.checkout.isoformat(),
                 "nights": trip.nights, "adults": trip.adults},
        "summary": summary(results),
        "cheapest_by_lodge": cheapest_by_lodge(results, trip),
        "rooms": rows,
        "diagnostics": diag,
        "lodges": [r.to_dict() for r in results],
    }, indent=2, default=str))

    html_path = base.with_suffix(".html")
    ctx = page_context(trip, results, meta, region, done=True,
                       status_text=f"finished in {diag['totals']['wall_s']:.0f}s" if diag["totals"]["wall_s"] else "finished")
    ctx["generated"] = datetime.now().strftime("%d %b %Y %H:%M")
    html_path.write_text(render_report_html(ctx))
    return {"rooms_csv": str(rooms_csv), "performance_csv": str(perf_csv), "json": str(json_path), "html": str(html_path)}


def load_history(out_dir: Path | str = REPORTS, limit: int = 50) -> list[dict]:
    out = []
    for p in sorted(Path(out_dir).glob("search-*.json"), reverse=True)[:limit]:
        try:
            data = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        t = (data.get("diagnostics") or {}).get("totals") or {}
        st = (data.get("diagnostics") or {}).get("settings") or {}
        html = p.with_suffix(".html")
        trip = data.get("trip") or {}
        out.append({
            "saved": data.get("saved", p.stem[-15:]), "dates": f"{trip.get('checkin', '')} → {trip.get('checkout', '')}",
            "lodges": t.get("lodges", len(data.get("lodges", []))), "priced": t.get("priced_lodges", "—"),
            "steps": t.get("steps", (data.get("summary") or {}).get("steps", "—")), "clicks": t.get("clicks", "—"),
            "cost": t.get("cost_usd", (data.get("summary") or {}).get("cost_usd", 0)) or 0,
            "wall": f"{t['wall_s']:.0f}s" if t.get("wall_s") else "—",
            "queue": f"{t['queue_s_avg']}s" if t.get("queue_s_avg") is not None else "—",
            "agent": f"{t['agent_s_avg']}s" if t.get("agent_s_avg") is not None else "—",
            "concurrency": st.get("concurrency", "—"), "html": html.name if html.exists() else None,
        })
    return out
