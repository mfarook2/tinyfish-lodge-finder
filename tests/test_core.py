"""Offline tests: no API key, no network. Run with:  pytest -q"""
from datetime import date, timedelta
from pathlib import Path

import pytest

from lodgefinder.diagnostics import classify, parse_duration, search_diagnostics
from lodgefinder.mock import MockClient
from lodgefinder.report import save_report
from lodgefinder.search import (Trip, build_task, cheapest_by_lodge, extract_payload, load_lodges,
                                normalize_currency, run_search, trip_total)
from lodgefinder.tinyfish import TinyFishError

CHECKIN = date.today() + timedelta(days=60)
TRIP = Trip(CHECKIN, CHECKIN + timedelta(days=2), 2)


def test_every_lodge_url_and_goal_are_filled_in():
    _, lodges = load_lodges()
    assert len(lodges) == 9
    for lodge in lodges:
        url, goal = build_task(lodge, TRIP)
        assert "{" not in url and "{" not in goal, lodge["id"]
        assert TRIP.checkin.strftime("%d %b %Y") in goal
        assert "Do NOT log in" in goal


def test_dates_are_in_every_booking_link():
    _, lodges = load_lodges()
    for lodge in lodges:
        url, _ = build_task(lodge, TRIP)
        assert TRIP.checkin.isoformat() in url or TRIP.checkin.strftime("%d-%m-%Y") in url, lodge["id"]


@pytest.mark.parametrize("raw, rooms, expected", [
    ("ZAR (R)", [], "ZAR"), ("R", [], "ZAR"), ("zar", [], "ZAR"), (None, [{"price_text": "From R12,710.00"}], "ZAR"),
    (None, [{"price_text": "38,450.00 ZAR / Night"}], "ZAR"), ("US$", [], "USD"),
])
def test_currency_is_normalised(raw, rooms, expected):
    assert normalize_currency(raw, rooms) == expected


@pytest.mark.parametrize("room, expected", [
    ({"price_amount": 12710, "basis_type": "per_room_per_night", "priced_for_guests": 2}, 25420),
    ({"price_amount": 49200, "basis_type": "per_room_total_stay", "priced_for_guests": 2}, 49200),
    ({"price_amount": 9000, "basis_type": "per_person_per_night", "priced_for_guests": 1}, 36000),
    ({"price_amount": 18230, "basis_type": "per_room_per_night", "priced_for_guests": 1}, None),  # wrong guest count
    ({"price_amount": 77460, "basis_type": "not_stated", "priced_for_guests": 1}, None),
    ({"price_text": "From R22,700.00", "basis_type": "per_room_per_night", "priced_for_guests": 2}, 45400),
])
def test_trip_total_only_when_basis_and_guests_are_clear(room, expected):
    total, _ = trip_total(room, TRIP)
    assert total == expected


def test_payload_is_found_wherever_the_agent_put_it():
    obj = {"status": "available", "rooms": [{"room_name": "A", "price_text": "R1"}]}
    assert extract_payload(obj) == obj
    assert extract_payload({"result": {"output": obj}}) == obj
    assert extract_payload('```json\n{"status": "no_availability", "rooms": []}\n```')["status"] == "no_availability"
    assert extract_payload("no json here") is None


def test_step_actions_are_classified():
    assert classify("Click 'View rates and book' for the first room") == "click"
    assert classify("Type 2 into the adults box") == "type"
    assert classify("Scroll down to the next room") == "scroll"
    assert classify("Wait for the page to finish loading") == "wait"
    assert classify("Extract room names and prices") == "read"
    assert parse_duration("1.2s") == 1.2 and parse_duration("1500ms") == 1.5


def _fast_search(client, lodges=None, cap=2):
    _, all_lodges = load_lodges()
    meta = {}
    results = run_search(TRIP, lodges or all_lodges, client, poll_interval=0.05, max_concurrent=cap, meta=meta)
    return results, meta


def test_mock_search_end_to_end(tmp_path: Path):
    results, meta = _fast_search(MockClient(speed=40, cap=2))
    assert {r.state for r in results} <= {"done", "failed"}
    assert any(r.outcome == "available" for r in results)
    assert any(r.outcome == "date_restriction" for r in results)
    # never more than `cap` lodges were sent before the first finished
    sent_order = sorted(r.submitted for r in results)
    assert sent_order[0] <= sent_order[1] < sent_order[2]

    d = search_diagnostics(results, TRIP, meta)
    assert d["totals"]["lodges"] == 9 and d["totals"]["steps"] > 0 and d["totals"]["clicks"] > 0
    assert d["hints"][0].startswith("MOCK MODE")
    assert cheapest_by_lodge(results, TRIP)[0]["trip_total"] is not None

    files = save_report(TRIP, results, meta, "Greater Kruger", out_dir=tmp_path)
    for path in files.values():
        assert Path(path).exists() and Path(path).stat().st_size > 0
    html = Path(files["html"]).read_text()
    for section in ("Agents", "Cheapest per lodge", "All rooms", "Search performance", "Run details"):
        assert section in html, section


def test_slowest_booking_systems_are_sent_first():
    results, _ = _fast_search(MockClient(speed=40, cap=2))
    first_two = sorted(results, key=lambda r: r.submitted)[:2]
    assert {r.engine for r in first_two} == {"benson"}


def test_setting_refused_by_account_is_dropped_and_retried():
    class Picky(MockClient):
        def start_run(self, url, goal, *, output_schema=None, agent_config=None, **kw):
            if agent_config and "max_steps" in agent_config:
                raise TinyFishError("Your account is not enabled for custom max steps yet.", 403)
            return super().start_run(url, goal)

    _, lodges = load_lodges()
    results, meta = _fast_search(Picky(speed=40), lodges[:3])
    assert all(r.run_id for r in results)
    assert meta["refused_by_account"] == ["custom max steps"]
    assert all("max_steps" not in r.settings["agent_config"] for r in results)


def test_web_pages_render_every_section(monkeypatch):
    import time
    monkeypatch.setenv("TINYFISH_MOCK", "1")
    import app
    monkeypatch.setattr(app, "MOCK", True)
    import lodgefinder.search as search
    real = search.run_search
    monkeypatch.setattr(app, "run_search", lambda *a, **k: real(*a, **{**k, "poll_interval": 0.05}))
    monkeypatch.setattr(app, "make_client", lambda: MockClient(speed=40))
    c = app.app.test_client()
    r = c.post("/search", data={"checkin": TRIP.checkin.isoformat(), "checkout": TRIP.checkout.isoformat(),
                                "adults": "2", "lodge": ["pondoro", "garonga", "elephant-plains"]})
    job = r.headers["Location"]
    for _ in range(200):
        if c.get(job + ".json").get_json()["done"]:
            break
        time.sleep(0.05)
    results_page = c.get(job).data.decode()
    for section in ("Agents", "Cheapest per lodge", "All rooms", "Pondoro Game Lodge"):
        assert section in results_page, section
    perf_page = c.get(job + "/performance").data.decode()
    for section in ("Search performance", "Timeline", "By booking system", "Run details"):
        assert section in perf_page, section
    assert c.get("/history").status_code == 200
