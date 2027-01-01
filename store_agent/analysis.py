"""Deterministic diagnosis: aggregate actual observations, not LLM estimates."""
from collections import defaultdict
from datetime import date, timedelta
from math import ceil, isfinite
from typing import Literal

from pydantic import BaseModel, ConfigDict


class Proposal(BaseModel):
    model_config = ConfigDict(frozen=True)
    kind: Literal["price", "status", "restock"]
    sku: str
    target: float | int | str
    expected: float | int | str
    reason: str


def average(rows, days):
    views = sum(r.page_views for r in rows)
    orders = sum(r.orders for r in rows)
    return {"revenue": sum(r.revenue for r in rows) / days,
            "views": views / days, "orders": orders / days,
            "conversion": orders / views if views else 0.0}


def diagnose(products, metrics, changes, orders):
    dates = sorted({date.fromisoformat(m.date) for m in metrics})
    ids = {p.id for p in products}
    pairs = {(m.product_id, date.fromisoformat(m.date)) for m in metrics}
    if (len(dates) < 21 or len(ids) != len(products)
            or len(pairs) != len(metrics) or len(pairs) != len(ids)*len(dates)
            or {p[0] for p in pairs} != ids
            or (dates[-1]-dates[0]).days != len(dates)-1):
        raise ValueError("Missing, duplicate, or non-contiguous product/day records")
    if any(min(m.page_views, m.orders, m.revenue) < 0 or not isfinite(m.revenue)
           for m in metrics):
        raise ValueError("Invalid metrics: negative or non-finite")
    # Last 10 days vs all prior days, excluding a one-day transition gap.
    baseline, recent = set(dates[:-11]), set(dates[-10:])
    by_sku = defaultdict(list)
    for m in metrics:
        by_sku[m.product_id].append(m)

    def stats(rows, window):
        return average([m for m in rows if date.fromisoformat(m.date) in window], len(window))

    old, new = stats(metrics, baseline), stats(metrics, recent)
    if old["revenue"] <= 0 or old["views"] <= 0:
        raise ValueError("Cannot calculate changes from zero baseline")
    loss = old["revenue"] - new["revenue"]
    headline = {
        "baseline": [str(min(baseline)), str(max(baseline))],
        "recent": [str(min(recent)), str(max(recent))],
        "before": old, "after": new,
        "revenue_change_pct": (new["revenue"]/old["revenue"]-1)*100,
        "traffic_change_pct": (new["views"]/old["views"]-1)*100,
        "daily_revenue_loss": loss,
    }
    findings, proposals = [], []
    for p in products:
        rows = by_sku[p.id]
        before, after = stats(rows, baseline), stats(rows, recent)
        events = sorted((e for e in changes if e.product_id == p.id),
                        key=lambda e: e.timestamp)
        evidence = {"sku": p.id, "product": p.name, "before": before, "after": after,
                    "daily_revenue_loss": before["revenue"] - after["revenue"]}
        price_events = [e for e in events if e.field == "price"]
        visibility_events = [e for e in events if e.field == "status"]

        if price_events:
            e = price_events[-1]
            original, raised = float(e.old_value), float(e.new_value)
            if (original > 0 and raised > original*1.1 and p.price == raised
                    and p.status == "active" and before["conversion"] > 0
                    and after["conversion"] < before["conversion"] * 0.7
                    and evidence["daily_revenue_loss"] > 0):
                findings.append({**evidence, "type": "price_increase",
                                 "event": e.model_dump(), "price": p.price})
                proposals.append(Proposal(kind="price", sku=p.id, target=original,
                                          expected=p.price,
                                          reason="Restore previous price after conversion collapse"))

        if p.status == "hidden" and visibility_events:
            e = visibility_events[-1]
            if e.new_value == "hidden" and before["revenue"] > 0:
                since = date.fromisoformat(e.timestamp[:10])
                post = [m for m in rows if date.fromisoformat(m.date) >= since]
                if post and sum(m.orders for m in post) == 0:
                    findings.append({**evidence, "type": "hidden",
                                     "event": e.model_dump(),
                                     "orders_since_hidden": sum(m.orders for m in post)})
                    if p.stock > 0:
                        proposals.append(Proposal(kind="status", sku=p.id, target="active",
                                                  expected=p.status,
                                                  reason="Restore visibility of stocked product with no post-hide orders"))
        open_orders = [o for o in orders if o.product_id == p.id and o.status == "open"]
        demand = stats(rows, set(dates[-7:]))["orders"]
        if p.stock == 0:
            findings.append({**evidence, "type": "out_of_stock", "stock": p.stock,
                             "open_orders": [o.model_dump() for o in open_orders]})
        elif p.status == "active" and demand > 0 and p.stock/demand <= 4:
            findings.append({**evidence, "type": "low_stock", "stock": p.stock,
                             "daily_orders": demand, "days_cover": p.stock/demand,
                             "open_orders": [o.model_dump() for o in open_orders]})
        else:
            continue
        if not open_orders and demand > 0 and p.status == "active":
            qty = min(p.supplier_max_restock, max(0, ceil(14*demand-p.stock)))
            if qty > 0:
                proposals.append(Proposal(kind="restock", sku=p.id, target=qty,
                                          expected=p.stock,
                                          reason="Target 14 days of demand, bounded by supplier limit"))
    return headline, findings, proposals
