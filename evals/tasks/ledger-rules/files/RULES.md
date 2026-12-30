# Reconciliation rules
1. Duplicate ids: keep only the row with the latest timestamp.
2. Only rows with status == settled count.
3. Amounts may be negative (refunds) and must be included as-is.
4. Net total = sum of kept rows, rounded to 2 decimals (ROUND_HALF_UP).
