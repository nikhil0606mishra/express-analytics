# Candidate review before submission

The assignment permits AI coding tools, but Express Analytics expects you to explain the code and modify it live. Review in this order; do not claim you personally implemented or tested something you have not reviewed.

1. Run the mock server and read-only CLI. Open the trace and find the four GET tools.
2. In analysis.py explain why we compare revenue/day, not total revenue, and why conversion is orders/views. Calculate SKU-001's price reduction as (139−99)/139 = 28.78%.
3. In safety.py explain why 99 is allowed: above $42 cost, below 30% reduction, stock is positive. Try a 200 target in the unit test; check no PATCH was sent.
4. In the interactive demo approve the price change. Inspect the trace: first PATCH accepted, GET still 139; second PATCH, GET 99. Explain what changes if every write silently fails.
5. Explain why the stock request is 385 (14×35−105) and why SKU-019 is not ordered twice.
6. Make one practice change yourself: reduce target cover from 14 to 10 days in analysis.py, update expected restock quantity in test_agent.py (245), rerun tests, then revert if you prefer the 14-day policy.
7. Optional model mode: inspect tool schemas and the bounded loop. Explain why the LLM is unable to mutate the database. If you choose to test with your own key, that call may cost money.
8. Decide final repository visibility and review every committed file (no keys or personal data) before submitting.

No email, GitHub publication, or employer submission has been performed.
