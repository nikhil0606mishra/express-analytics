"""Typed HTTP tools and JSON audit events."""
from datetime import UTC, datetime
from pathlib import Path
import json
import time
from urllib.parse import quote

import httpx
from pydantic import TypeAdapter
from store_api.models import (
    ChangeEvent, DailyMetric, Product, RestockOrder,
    PriceUpdateResponse, StatusUpdateResponse,
)


class Trace:
    def __init__(self):
        self.events = []

    def add(self, kind, **details):
        self.events.append({"time": datetime.now(UTC).isoformat(), "kind": kind, **details})

    def save(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.events, indent=2, allow_nan=False), encoding="utf-8")


class StoreClient:
    def __init__(self, http, trace, sleep=time.sleep):
        self.http, self.trace, self.sleep = http, trace, sleep

    def call(self, method, path, response_type, **kwargs):
        # The mock API rejects 429 requests before mutation; other failures are
        # not retried automatically, because a write could already be committed.
        for attempt in range(1, 5):
            started = time.monotonic()
            try:
                r = self.http.request(method, path, **kwargs)
            except httpx.HTTPError as exc:
                self.trace.add("http_error", method=method, path=path, inputs=kwargs,
                               error=str(exc), latency_ms=round((time.monotonic()-started)*1000, 2))
                raise
            try:
                output = r.json()
            except ValueError:
                output = r.text
            self.trace.add("tool_call", method=method, path=path, inputs=kwargs,
                           attempt=attempt, status=r.status_code, output=output,
                           latency_ms=round((time.monotonic()-started)*1000, 2))
            if r.status_code == 429 and attempt < 4:
                try:
                    delay = float(r.headers.get("Retry-After", 0))
                except ValueError:
                    delay = 0
                delay = min(10, max(delay, 0.5 * 2 ** (attempt-1)))
                self.trace.add("backoff", seconds=delay)
                self.sleep(delay)
                continue
            r.raise_for_status()
            return TypeAdapter(response_type).validate_python(output)
        raise RuntimeError("Retry limit reached")

    def products(self): return self.call("GET", "/products", list[Product])
    def metrics(self): return self.call("GET", "/metrics", list[DailyMetric])
    def changes(self): return self.call("GET", "/change-history", list[ChangeEvent])
    def orders(self): return self.call("GET", "/restock-orders", list[RestockOrder])
    def product(self, sku): return self.call("GET", "/products/" + quote(sku, safe=""), Product)

    def price(self, sku, value, reason):
        return self.call("PATCH", "/products/" + quote(sku, safe="") + "/price",
                         PriceUpdateResponse, json={"price": value, "reason": reason})

    def status(self, sku, value, reason):
        return self.call("PATCH", "/products/" + quote(sku, safe="") + "/status",
                         StatusUpdateResponse, json={"status": value, "reason": reason})

    def restock(self, sku, quantity, reason):
        return self.call("POST", "/restock-orders", RestockOrder,
                         json={"product_id": sku, "quantity": quantity, "reason": reason})
