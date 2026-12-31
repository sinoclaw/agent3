# Invoice line extraction
- Data rows have: qty, description, unit price, amount. Skip header/separator rows, the VOID/cancelled line, and the SUBTOTAL/TAX/TOTAL footer (those footer numbers are intentionally wrong).
- `lines` = number of active line items; `subtotal` = sum(qty * unit price) over active lines, 2 decimals.
- Write JSON {"lines": int, "subtotal": "x.xx"} to `answer.txt`.
