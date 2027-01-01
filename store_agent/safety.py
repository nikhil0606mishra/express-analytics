"""Every mutation must pass human approval and a fresh deterministic policy."""
from decimal import Decimal
from math import isfinite


def policy(action, product, open_orders=()):
    if action.sku != product.id:
        return "Product mismatch"
    value = action.target
    if action.kind == "price":
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not isfinite(value):
            return "Invalid price"
        old, new, cost = map(lambda v: Decimal(str(v)), (product.price, value, product.unit_cost))
        if not old.is_finite() or not cost.is_finite() or old <= 0 or new <= 0:
            return "Invalid current or requested price"
        if new != new.quantize(Decimal("0.01")):
            return "Price must use at most two decimal places"
        if new < cost:
            return "Below unit cost"
        if abs(new-old)/old > Decimal("0.30"):
            return "Change exceeds 30%"
        if product.stock == 0 and new < old:
            return "Cannot discount out-of-stock product"
        if product.price != action.expected:
            return "Price changed since proposal"
    elif action.kind == "status":
        if value not in ("active", "hidden") or product.status != action.expected:
            return "Invalid or stale status"
        if value == "active" and product.stock <= 0:
            return "Cannot restore visibility without stock"
    elif action.kind == "restock":
        if type(value) is not int or not 0 < value <= product.supplier_max_restock:
            return "Invalid restock quantity"
        if product.stock != action.expected:
            return "Stock changed since proposal"
        if open_orders:
            return "An open restock order already exists"
    return None


def execute(client, action, approved=False):
    trace = client.trace
    trace.add("approval", proposal=action.model_dump(), approved=approved is True)

    def finish(state, detail):
        trace.add("execution_result", sku=action.sku, state=state, detail=detail)
        return state, detail

    if approved is not True:
        return finish("declined", "No explicit approval")

    def check(product):
        open_orders = ([o for o in client.orders() if o.product_id == action.sku
                        and o.status == "open"] if action.kind == "restock" else [])
        reason = policy(action, product, open_orders)
        trace.add("policy", proposal=action.model_dump(), allowed=reason is None, reason=reason)
        return reason

    try:
        current = client.product(action.sku)
        reason = check(current)
        if reason:
            return finish("blocked", reason)
        if action.kind == "price":
            for attempt in range(2):
                response = client.price(action.sku, action.target, action.reason)
                if not response.accepted:
                    return finish("failed", "API rejected price")
                current = client.product(action.sku)
                if current.price == action.target:
                    return finish("verified", f"Price read back: ${current.price:.2f}")
                trace.add("verification_mismatch", field="price", observed=current.price,
                          expected=action.target, attempt=attempt+1)
                if attempt == 0:
                    reason = check(current)
                    if reason:
                        return finish("blocked", reason)
            return finish("failed", "Price unchanged after two writes")
        if action.kind == "status":
            response = client.status(action.sku, action.target, action.reason)
            if not response.accepted:
                return finish("failed", "API rejected status")
            for attempt in range(7):
                if attempt:
                    client.sleep(0.5)
                current = client.product(action.sku)
                if current.status == action.target:
                    return finish("verified", f"Status read back: {current.status}")
            return finish("unverified", "Status not propagated within verification window")
        created = client.restock(action.sku, action.target, action.reason)
        observed = next((o for o in client.orders() if o.id == created.id), None)
        product = client.product(action.sku)
        if (observed and observed.product_id == action.sku
                and observed.quantity == action.target and observed.status == "open"):
            return finish("verified", f"Open order {observed.id}: {observed.quantity} units; "
                          f"product stock {product.stock} (receipt not yet recorded)")
        return finish("unverified", "Restock order could not be confirmed")
    except Exception as exc:
        # Do not retry an ambiguous write or label an unknown outcome successful.
        return finish("unverified", f"{type(exc).__name__}: {exc}")
