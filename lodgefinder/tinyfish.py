"""Minimal TinyFish Agent API client (REST, no SDK) — kept small so every call is visible.

Endpoints used (docs.tinyfish.ai):
  POST /v1/automation/run-async   -> {"run_id": ..., "error": null}
  GET  /v1/runs/{id}              -> status PENDING|RUNNING|COMPLETED|FAILED|CANCELLED, result, error,
                                     num_of_steps, streaming_url, ...
  POST /v1/runs/{id}/cancel
All requests carry the X-API-Key header.
"""
from __future__ import annotations

import os
import time

import requests

BASE_URL = os.environ.get("TINYFISH_BASE_URL", "https://agent.tinyfish.ai")
TERMINAL = {"COMPLETED", "FAILED", "CANCELLED"}


class TinyFishError(Exception):
    def __init__(self, message: str, status: int | None = None, code: str | None = None):
        super().__init__(message)
        self.status = status
        self.code = code


class TinyFishClient:
    def __init__(self, api_key: str | None = None, base_url: str = BASE_URL, timeout: float = 30):
        self.api_key = api_key or os.environ.get("TINYFISH_API_KEY")
        if not self.api_key:
            raise TinyFishError("TINYFISH_API_KEY is not set. Create one at agent.tinyfish.ai/api-keys.")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({"X-API-Key": self.api_key, "Content-Type": "application/json"})

    def _request(self, method: str, path: str, **kwargs) -> dict:
        for attempt in range(4):
            resp = self.session.request(method, self.base_url + path, timeout=self.timeout, **kwargs)
            if resp.status_code == 429 and attempt < 3:  # RATE_LIMIT_EXCEEDED: back off and retry
                time.sleep(float(resp.headers.get("Retry-After", 2 * (attempt + 1))))
                continue
            break
        try:
            body = resp.json()
        except ValueError:
            body = {"raw": resp.text[:500]}
        if resp.status_code >= 400:
            err = body.get("error") if isinstance(body, dict) else None
            err = err if isinstance(err, dict) else {}
            raise TinyFishError(err.get("message") or str(body)[:300], resp.status_code, err.get("code"))
        return body

    def start_run(self, url: str, goal: str, *, output_schema: dict | None = None,
                  browser_profile: str = "lite", agent_config: dict | None = None) -> str:
        payload: dict = {"url": url, "goal": goal, "browser_profile": browser_profile,
                         "api_integration": "lodge-finder-demo"}
        if output_schema:
            payload["output_schema"] = output_schema
        if agent_config:  # e.g. {"max_steps": 30, "max_duration_seconds": 240}
            payload["agent_config"] = agent_config
        body = self._request("POST", "/v1/automation/run-async", json=payload)
        if body.get("error") or not body.get("run_id"):
            err = body.get("error") or {}
            raise TinyFishError(err.get("message", "no run_id returned"), code=err.get("code"))
        return body["run_id"]

    def get_run(self, run_id: str, screenshots: str = "none") -> dict:
        # screenshots/html=none keeps the polling response small; ask for screenshot URLs once at the end
        return self._request("GET", f"/v1/runs/{run_id}", params={"screenshots": screenshots, "html": "none"})

    def cancel_run(self, run_id: str) -> None:
        try:
            self._request("POST", f"/v1/runs/{run_id}/cancel")
        except TinyFishError:
            pass
