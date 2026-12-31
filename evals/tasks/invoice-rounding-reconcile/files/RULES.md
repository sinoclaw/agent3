# Invoice reconciliation
- Only rows with `status` == `issued` count (ignore void/draft).
- Line discount first: `net = amount * (100 - discount_pct) / 100`, rounded HALF_UP to 2 decimals.
- Then region tax on the rounded net: north 8%, south 6%, east 5%; tax is rounded HALF_UP to 2 decimals.
- line_total = net + tax (both already rounded).
- Grand total = sum of line_total over included rows (HALF_UP 2 decimals).
- Write exactly `Total: <grand total>` with two decimals to `answer.txt`.
