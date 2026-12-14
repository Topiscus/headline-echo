"""Shared HTTP helper: timeouts, retries with backoff, polite pacing, and key-safe errors."""

from __future__ import annotations

import re
import time

import httpx

RETRY_STATUS = {429, 500, 502, 503, 504}
SECRET_PARAMS = re.compile(r"(api-key|api_key|apikey|key|token)=[^&\s'\"]+", re.IGNORECASE)


MAX_WAIT_SECONDS = 60  # never sleep longer than this on a single retry


class ApiError(RuntimeError):
    """An HTTP error whose message never contains credentials."""


class RateLimited(ApiError):
    """The API keeps refusing with 429: usually a daily quota. Stop and resume later."""


def redact(text: str) -> str:
    return SECRET_PARAMS.sub(r"\1=***", text)


def get_json(client: httpx.Client, url: str, params: dict | None = None, retries: int = 4) -> dict:
    delay = 2.0
    for attempt in range(retries + 1):
        response = client.get(url, params=params, timeout=30)
        if response.status_code == 404:
            return {}
        if response.status_code in RETRY_STATUS and attempt < retries:
            try:
                wait = float(response.headers.get("Retry-After", delay))
            except ValueError:  # Retry-After can also be an HTTP date
                wait = delay
            if response.status_code == 429 and wait > MAX_WAIT_SECONDS:
                raise RateLimited(f"rate limit reached; the API asks to wait {wait / 60:.0f} minutes")
            print(f"    (server busy: {response.status_code}, retrying in {min(wait, MAX_WAIT_SECONDS):.0f}s)", flush=True)
            time.sleep(min(wait, MAX_WAIT_SECONDS))
            delay *= 2
            continue
        if response.status_code == 429:
            raise RateLimited("rate limit reached (429 after several retries)")
        if response.is_error:
            detail = ""
            try:  # the Guardian explains 400s in the body, e.g. a malformed tag
                detail = response.json().get("response", {}).get("message", "")
            except ValueError:
                pass
            raise ApiError(redact(f"{response.status_code} {response.reason_phrase} for {response.request.url}"
                                  + (f": {detail}" if detail else "")))
        return response.json()
    return {}
