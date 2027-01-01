"""Run against the supplied mock API. No automatic approval."""
import argparse
from datetime import UTC, datetime
import os
from pathlib import Path
import sys

import httpx

from .agent import investigate
from .client import StoreClient, Trace
from .safety import execute


def show(headline, findings):
    print(f"Baseline {headline['baseline'][0]} to {headline['baseline'][1]}; "
          f"recent {headline['recent'][0]} to {headline['recent'][1]}")
    b, a = headline["before"], headline["after"]
    print(f"Revenue/day: ${b['revenue']:,.2f} -> ${a['revenue']:,.2f} "
          f"({headline['revenue_change_pct']:+.2f}%)")
    print(f"Views/day: {b['views']:,.2f} -> {a['views']:,.2f} "
          f"({headline['traffic_change_pct']:+.2f}%)")
    print("Findings (observational evidence, not guaranteed causality):")
    for f in findings:
        sku, kind = f["sku"], f["type"]
        if kind == "price_increase":
            e = f["event"]
            print(f"  {sku}: price ${e['old_value']} -> ${e['new_value']} on {e['timestamp'][:10]}; "
                  f"conversion {f['before']['conversion']:.2%} -> {f['after']['conversion']:.2%}; "
                  f"revenue/day lost ${f['daily_revenue_loss']:,.2f}")
        elif kind == "hidden":
            print(f"  {sku}: hidden on {f['event']['timestamp'][:10]}; "
                  f"{f['orders_since_hidden']} orders since hiding; "
                  f"revenue/day lost ${f['daily_revenue_loss']:,.2f}")
        elif kind == "low_stock":
            print(f"  {sku}: {f['stock']} units, {f['daily_orders']:.1f} orders/day, "
                  f"{f['days_cover']:.1f} days cover, {len(f['open_orders'])} open orders")
        else:
            open_orders = ", ".join(f"{o['id']} ({o['quantity']} units)" for o in f["open_orders"]) or "none"
            print(f"  {sku}: stock=0; open restock: {open_orders}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--llm", action="store_true", help="Use OpenAI for read-tool selection")
    parser.add_argument("--read-only", action="store_true")
    parser.add_argument("--trace", default=None)
    args = parser.parse_args()
    if args.llm and not os.getenv("OPENAI_API_KEY"):
        parser.error("--llm requires OPENAI_API_KEY")
    trace = Trace()
    path = args.trace or Path("traces") / (datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ") + ".json")
    try:
        with httpx.Client(base_url=args.base_url, timeout=10, trust_env=False) as http:
            client = StoreClient(http, trace)
            headline, findings, proposals = investigate(client, llm=args.llm)
            if args.llm:
                model_status = next(e for e in trace.events if e["kind"] == "model_read_status")
                missing = model_status["fallback_tools"]
                if missing:
                    print("MODEL FALLBACK: Python completed " + ", ".join(missing))
                else:
                    print("MODEL: all four read tools selected successfully")
            show(headline, findings)
            for i, p in enumerate(proposals, 1):
                print(f"\nProposal {i}: {p.sku} {p.kind} {p.expected} -> {p.target}: {p.reason}")
                # Non-interactive input is intentionally not an approval channel.
                approved = False
                if not args.read_only and sys.stdin.isatty():
                    approved = input(f"Type 'approve {i}' to apply, anything else to skip: ").strip() == f"approve {i}"
                state, detail = execute(client, p, approved)
                print(f"  {state.upper()}: {detail}")
    except Exception as exc:
        trace.add("run_error", error_type=type(exc).__name__, error=str(exc))
        print(f"Run stopped: {exc}", file=sys.stderr)
        return 1
    finally:
        trace.save(path)
        print(f"Trace: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
