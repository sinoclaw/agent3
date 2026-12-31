# summarize(rows)
`rows` is a list of dicts with keys `sku`, `status`, `qty`, `price`.
- Only rows with `status == "sold"` count (ignore other statuses).
- `qty` may be a positive or negative int/str/None (None -> 0).
- `price` may be a decimal string, number, or None (None -> 0).
- Return `{"units": int, "revenue": "<two decimals HALF_UP>"}` where units = sum of qty and revenue = sum(qty * price), rounded HALF_UP to 2 decimals.
- Must use exact Decimal arithmetic (accept float-like strings like "0.1" exactly as written via str()).
- Never mutate the input rows.
