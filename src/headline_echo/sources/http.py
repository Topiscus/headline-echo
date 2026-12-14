"""Shared HTTP helper: timeouts, retries with backoff, polite pacing."""

from __future__ import annotations

import time

import httpx

RETRY_STATUS = {429, 500, 502, 503, 504}


def get_json(client: httpx.Client, url: str, params: dict | None = None, retries: int = 4) -> dict:
    delay = 2.0
    for attempt in range(retries + 1):
        response = client.get(url, params=params, timeout=30)
        if response.status_code == 404:
            return {}
        if response.status_code in RETRY_STATUS and attempt < retries:
            wait = float(response.headers.get("Retry-After", delay))
            time.sleep(wait)
            delay *= 2
            continue
        response.raise_for_status()
        return response.json()
    return {}
