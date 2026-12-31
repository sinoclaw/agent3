# Net revenue
- Only orders with status `paid` or `shipped` count; cancelled orders are excluded entirely (including their returns).
- Order revenue = sum(qty * price) over its item rows.
- Subtract each return amount from the order it references (only if that order counts). Note: returns belong to orders, but discounts are per customer.
- Per customer: subtotal = sum of net order revenues (can be negative). Apply coupon: if subtotal >= min_spend, discount = subtotal * discount_pct / 100 rounded HALF_UP to 2 decimals; else no discount. net = subtotal - discount, rounded HALF_UP 2.
- Output JSON customer_id -> net as two-decimal strings, sorted by customer id.
