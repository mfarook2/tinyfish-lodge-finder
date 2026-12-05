"""Fake TinyFish client for testing the app without an API key (TINYFISH_MOCK=1).
Every result it returns is labelled MOCK DATA — never use it for a real demo."""
from __future__ import annotations

import hashlib
import time
import uuid

# (room, rate, price_text, amount, basis_type, priced_for_guests)
_PLANS = {  # lodge-url fragment -> fake outcome
    "11102": ("available", [("Honeymoon Suite", "Fullboard", "R22,700.00", 22700, "per_room_per_night", 2)]),
    "18139": ("no_availability", []),
    "11076": ("available", [("Standard Chalet", "Fullboard", "R27,890.00", 27890, "per_room_per_night", 2)]),
    "12470": ("date_restriction", []),
    "13279": ("available", [("Hardekool Family Chalet", "Fullboard", "R12,710.00", 12710, "per_room_per_night", 2)]),
    "18932": ("could_not_complete", []),
    "pondoro": ("available", [("Hardekool Chalet", "Standard Rate", "ZAR 49,200.00", 49200, "per_room_total_stay", 2)]),
    "b3aff386": ("available", [("MCH Camp", "Direct Rack", "38,450.00 ZAR", 38450, "per_room_per_night", 2),
                               ("Little Garonga", "", "FROM 18,230.00 ZAR / Night (lowest rate for 1 adult)", 18230,
                                "per_room_per_night", 1)]),
    "D61770C8": ("available", [("Explorer Suites", "", "77,460.00 ZAR / For 2 Nights", 77460, "not_stated", 1)]),
    "resnova": ("available", [("Classic Suite", "Standard", "ZAR 29,000", 29000, "per_room_per_night", 2)]),
}


class MockClient:
    def __init__(self, speed: float = 1.0, cap: int | None = None):
        import os
        self.runs: dict[str, dict] = {}
        self.speed = speed
        self.cap = cap or int(os.environ.get("MOCK_TINYFISH_CAP", "2"))  # pretend account concurrency limit

    def start_run(self, url, goal, *, output_schema=None, **_):
        run_id = "mock-" + uuid.uuid4().hex[:8]
        plan = next((v for k, v in _PLANS.items() if k in url), ("no_public_availability", []))
        seed = int(hashlib.md5(url.encode()).hexdigest(), 16)
        self.runs[run_id] = {"start": None, "created": time.time(), "duration": (4 + seed % 9) / self.speed,
                             "steps": 8 + seed % 18, "plan": plan}
        return run_id

    def _steps(self, r):
        """Fake step log so the diagnostics have something to show."""
        actions = ["Wait for the page to finish loading", "Click 'Reject all' on the cookie banner",
                   "Read the check-in and check-out dates shown", "Click 'View rates and book' for the first room",
                   "Read the daily rate for 2 Guests", "Scroll down to the next room",
                   "Click 'View rates and book' for the next room", "Read the daily rate for 2 Guests",
                   "Click 'View rates and book' for the next room", "Extract room names and prices"]
        out, t = [], r["start"]
        for i in range(r["steps"]):
            d = 1.0 + (i * 7 % 5) * 0.8
            t += d + 0.6
            out.append({"id": f"evt_{i}", "timestamp": self._iso(t), "status": "COMPLETED",
                        "action": actions[i % len(actions)], "duration": f"{d:.1f}s", "screenshot": None, "html": None})
        return out

    @staticmethod
    def _iso(ts):
        from datetime import datetime, timezone
        return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")

    def get_run(self, run_id, screenshots="none"):
        now = time.time()
        r = self.runs[run_id]
        base = {"run_id": run_id, "streaming_url": None, "num_of_steps": None, "error": None, "result": None,
                "created_at": self._iso(r["created"]), "started_at": None, "finished_at": None, "steps": []}
        if r["start"] is None:  # like TinyFish: queue beyond the account's concurrency cap
            busy = sum(1 for x in self.runs.values() if x["start"] and now - x["start"] < x["duration"])
            if busy >= self.cap:
                return {**base, "status": "PENDING"}
            r["start"] = now
        base["started_at"] = self._iso(r["start"])
        if now - r["start"] < r["duration"]:
            return {**base, "status": "RUNNING"}
        base["finished_at"] = self._iso(r["start"] + r["duration"])
        base["steps"] = self._steps(r)
        outcome, rooms = r["plan"]
        if outcome == "could_not_complete":
            return {**base, "status": "COMPLETED", "num_of_steps": r["steps"],
                    "result": {"status": "failure", "reason": "MOCK DATA: date picker did not respond"}}
        if outcome == "date_restriction":
            return {**base, "status": "COMPLETED", "num_of_steps": r["steps"], "result": {
                "status": outcome, "rooms": [], "notes": "MOCK DATA: Minimum stay of 3 nights applies"}}
        currency = "ZAR"
        return {**base, "status": "COMPLETED", "num_of_steps": r["steps"], "result": {
            "status": outcome, "currency": currency, "dates_shown": "MOCK",
            "rooms": [{"room_name": n, "rate_name": rt, "price_text": p, "price_amount": amt, "basis_type": bt,
                       "price_basis": bt.replace("_", " "), "priced_for_guests": g, "notes": "MOCK DATA"}
                      for n, rt, p, amt, bt, g in rooms],
            "notes": "MOCK DATA"}}

    def cancel_run(self, run_id):
        self.runs.pop(run_id, None)


def make_client():
    """Real client unless TINYFISH_MOCK=1."""
    import os
    if os.environ.get("TINYFISH_MOCK") == "1":
        return MockClient()
    from .tinyfish import TinyFishClient
    return TinyFishClient()
