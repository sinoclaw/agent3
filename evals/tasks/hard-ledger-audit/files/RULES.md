# Multi-currency ledger audit
- Ignore rows whose `status` is not `posted` or `adjusted` (void/draft are excluded BEFORE dedupe).
- Duplicate `id`: keep the row with the highest numeric `seq` (file order is shuffled and NOT authoritative).
- Convert `amount * rate` to CNY using fixed rates: CNY=1, USD=7.20, EUR=7.85; round each converted row HALF_UP to 2 decimals.
- `charge` and `adjustment` rows add their converted amount to the total (amount may be negative).
- `reversal` rows: ignore their own amount/currency; instead add the NEGATIVE of the converted CNY amount of the kept row whose id equals this row's `ref`. If `ref` is not a kept included id, or the referenced kept row is itself a reversal, the reversal contributes 0. Reversal account is the reversal row's own `account`.
- Per-account net = signed sum of its counted rows; top_account = account with the largest absolute net CNY (tie -> lexicographically smallest account).
- posted_count = number of counted rows (charges + adjustments + effective reversals).
- Write JSON {"posted_count": int, "total_cny": "x.xx", "top_account": str} to `answer.txt`.
