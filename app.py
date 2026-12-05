#!/usr/bin/env python3
"""Local web form. Run:  python app.py   then open http://localhost:8000"""
from __future__ import annotations

import os
import threading
import time
import uuid
from datetime import date, timedelta
from pathlib import Path

from flask import Flask, abort, jsonify, redirect, render_template, request, send_file, url_for

from lodgefinder.mock import make_client
from lodgefinder.report import REPORTS, load_history, page_context, save_report
from lodgefinder.search import MAX_CONCURRENT, Trip, load_lodges, run_search, summary
from lodgefinder.tinyfish import TinyFishError

app = Flask(__name__)
JOBS: dict[str, dict] = {}
MOCK = os.environ.get("TINYFISH_MOCK") == "1"


def _run_job(job_id: str, trip: Trip, lodges: list[dict]) -> None:
    job = JOBS[job_id]
    try:
        client = make_client()
        job["results"] = run_search(trip, lodges, client, meta=job["meta"],
                                    on_update=lambda r: job.__setitem__("results", r))
        job["files"] = save_report(trip, job["results"], job["meta"], job["region"])
    except TinyFishError as e:
        job["error"] = str(e)
    except Exception as e:  # keep the page alive and show what went wrong
        job["error"] = f"{type(e).__name__}: {e}"
    job["done"], job["finished"] = True, time.time()


@app.get("/")
def index():
    region, lodges = load_lodges()
    start = date.today() + timedelta(days=60)
    return render_template("index.html", region=region, lodges=lodges, mock=MOCK,
                           checkin=start.isoformat(), checkout=(start + timedelta(days=2)).isoformat(),
                           adults=2, selected={l["id"] for l in lodges}, errors=[])


@app.post("/search")
def search():
    region, lodges = load_lodges()
    form = request.form
    selected = set(form.getlist("lodge"))
    errors = []
    try:
        trip = Trip(date.fromisoformat(form["checkin"]), date.fromisoformat(form["checkout"]), int(form["adults"]))
        errors += trip.validate()
    except (KeyError, ValueError):
        trip, errors = None, ["Enter valid dates and a number of adults."]
    if not selected:
        errors.append("Pick at least one lodge.")
    if not MOCK and not os.environ.get("TINYFISH_API_KEY"):
        errors.append("TINYFISH_API_KEY is not set in the terminal that started the app.")
    if errors:
        return render_template("index.html", region=region, lodges=lodges, mock=MOCK, errors=errors,
                               checkin=form.get("checkin"), checkout=form.get("checkout"),
                               adults=form.get("adults", 2), selected=selected), 400

    chosen = [l for l in lodges if l["id"] in selected]
    job_id = uuid.uuid4().hex[:10]
    JOBS[job_id] = {"trip": trip, "region": region, "results": [], "done": False, "error": None,
                    "files": None, "started": time.time(), "finished": None,
                    "meta": {"max_concurrent": MAX_CONCURRENT, "mock": MOCK}}
    threading.Thread(target=_run_job, args=(job_id, trip, chosen), daemon=True).start()
    return redirect(url_for("job_page", job_id=job_id))


def _job(job_id: str) -> dict:
    job = JOBS.get(job_id)
    if not job:
        abort(404)
    return job


def _context(job_id: str, tab: str) -> dict:
    job = _job(job_id)
    elapsed = int((job["finished"] or time.time()) - job["started"])
    status = f"finished in {elapsed}s" if job["done"] else f"running for {elapsed}s"
    ctx = page_context(job["trip"], job["results"], job["meta"], job["region"], done=job["done"],
                       status_text=status, error=job["error"])
    ctx.update(mock=MOCK, show_new_search=True, job_id=job_id,
               tabs=[("Results", url_for("job_page", job_id=job_id), tab == "results"),
                     ("Performance & diagnostics", url_for("performance_page", job_id=job_id), tab == "performance")])
    files = job["files"] or {}
    ctx["downloads"] = [(label, url_for("download", job_id=job_id, kind=kind))
                        for label, kind in (("Report (HTML)", "html"), ("Rooms CSV", "rooms_csv"),
                                            ("Performance CSV", "performance_csv"), ("JSON", "json"))
                        if kind in files]
    return ctx


@app.get("/jobs/<job_id>")
def job_page(job_id):
    return render_template("job.html", **_context(job_id, "results"))


@app.get("/jobs/<job_id>/performance")
def performance_page(job_id):
    return render_template("performance.html", **_context(job_id, "performance"))


@app.get("/jobs/<job_id>.json")
def job_json(job_id):
    job = _job(job_id)
    return jsonify({"done": job["done"], "error": job["error"], "summary": summary(job["results"]),
                    "lodges": [r.to_dict() for r in job["results"]]})


@app.get("/jobs/<job_id>/download/<kind>")
def download(job_id, kind):
    job = _job(job_id)
    if not job["files"] or kind not in job["files"]:
        abort(404)
    return send_file(Path(job["files"][kind]), as_attachment=kind != "html")


@app.get("/history")
def history():
    return render_template("history.html", history=load_history(), mock=MOCK)


@app.get("/reports/<name>")
def saved_report(name):
    path = (REPORTS / name).resolve()
    if path.parent != REPORTS.resolve() or not path.name.endswith(".html") or not path.exists():
        abort(404)
    return send_file(path)


if __name__ == "__main__":
    print("Lodge Finder running at http://localhost:8000" + ("  (MOCK MODE — fake data)" if MOCK else ""))
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 8000)), debug=False)
