# Store Operations Agent — Express Analytics take-home

A small Python CLI for the supplied Mock Store API. It investigates a revenue decline, computes evidence in Python, proposes limited actions, and only mutates the mock store after explicit interactive approval. Developed with AI coding assistance, as permitted by the assignment instructions.

## Run locally

Python 3.11+; from this directory:
```bash
uv sync --extra dev
uv run store-api
```
Alternatively, create a virtual environment, activate it, then run `pip install -e ".[dev]"` and `store-api`.

In a second terminal:
```bash
uv run python -m store_agent.cli --read-only
uv run python -m store_agent.cli
uv run pytest -q
```
In interactive mode type the exact displayed `approve N` for each action. Anything else declines it. Non-interactive input cannot approve writes. Run against the supplied local mock only. To restore the seed between demonstrations, use `curl -X POST http://127.0.0.1:8000/admin/reset` (this discards mock state). The agent itself never resets the server. The original API and tests are unchanged.

### Optional model-guided read tools
Set `OPENAI_API_KEY` in your environment (never commit it); optionally set `OPENAI_MODEL` to an available tool-capable model (default `gpt-4.1-mini`). Then run:
```bash
uv run python -m store_agent.cli --llm --read-only
```
The model chooses typed read tools; its outputs cannot invent actions or change data. The loop permits at most six model turns and only four recognized parameterless tools. The Python layer completes missing reads and calculates the diagnosis. The CLI explicitly reports which tools required fallback; a fallback is not a verified live model run. Offline mode runs the same tools directly without credentials or cost. The model path was tested with a mocked HTTP response, not a paid live call; the model selects tools rather than interpreting raw data.

## Actual example results

Seed dates: November 1–19 (baseline), November 21–30 (recent); November 20 is held out as the transition day. Compare daily averages because window lengths differ.

- Revenue per day fell from $16,225.37 to $13,173.40 (-18.81%); views/day fell from 3,924.58 to 3,865.00 (-1.52%).
- SKU-001: price rose from $99 to $139 on November 20; order/view conversion fell from 7.68% to 1.66%. Daily revenue loss was $2,200.21. Propose reverting to $99 (28.78% decrease, $42 cost).
- SKU-014: hidden November 22, zero orders from that date. Daily revenue loss was $1,577.91. Propose restoring visibility.
- SKU-008: 105 units, 35 orders/day over last seven days, 3 days of cover, no open order. Propose 385 units: ceil(14 × 35 − 105), capped by supplier limit. This is a planning heuristic, not a forecast or confirmed delivery.
- SKU-019: out of stock but open order RO-002 for 300 units; monitor rather than duplicate.

The two main losses sum to $3,778.12/day, larger than the net store loss of $3,051.97/day because other product changes offset them. These are associations supported by the observed change history, not a causal experiment or guaranteed recovery.

See [sample-run.txt](examples/sample-run.txt) for the actual CLI output generated using scripted approval in an isolated mock server demonstration. These approvals were test inputs, not user authorization for external operations. [sample-trace.json](examples/sample-trace.json) contains HTTP requests/responses, policy decisions, approval, retries, verification and latency. The trace records mock data; raw traces may need redaction with production data.

## Design choices

- `client.py`: Pydantic response types from the starter; bounded 429 retries with Retry-After and backoff; no automatic retry after ambiguous transport errors.
- `analysis.py`: validates completeness of product/day dataset, computes daily averages and conversion (orders divided by page views), detects recent price/visibility associations, and calculates stock coverage. Detection is not tied to SKU IDs; thresholds are simple documented heuristics.
- `agent.py`: deterministic tool loop by default; optional bounded model tool selection, no write tools exposed to LLM.
- `safety.py`: fresh reads after approval; strict price rules using Decimal, stale-state checks, no existing open restock, verification after write. An accepted HTTP response alone is not success. First silent price failure gets one retry; status polls for up to 3 seconds of requested sleep plus HTTP/backoff time; restock orders are verified by ID and product is read back. An open restock does not increase inventory until received.
- `cli.py`: interactive explicit approval; record a JSON trace even if execution fails. No UI/persistence.

## Tests and limitations

`pytest -q` discovers all 19 tests (6 provided, 13 new). Tests use reset/fault endpoints, mocked model responses and an injected clock. The local execution environment could not install pytest, but the exact same fixture-free functions were executed via `python examples/run_tests_without_pytest.py`: **19 passed, 0 failed**. See [test-results.txt](examples/test-results.txt). The CLI was independently exercised against a local HTTP mock.

With more time: validate live model credentials and behavior; configurable report windows/thresholds; robust event-date matching when history extends beyond the sample; atomic version checks/idempotency keys to avoid concurrent manager edits and duplicate ambiguous restock submissions; add cost ceilings/lead times and a real budget approval workflow; redact and secure production logs. The mock API cannot atomically compare state and write, so a fresh read reduces but does not eliminate race conditions. Status may still propagate after a timeout, so unverified never means safe to retry. Revenue events and stock risk are not guaranteed causes or recoveries.
