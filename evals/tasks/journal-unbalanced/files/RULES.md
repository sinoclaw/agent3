# Journal validation
- Each transaction must have total debit == total credit (exact Decimal). Rows appear grouped but do not assume only one block per transaction.
- "First unbalanced transaction" means the first transaction id in file order whose totals differ.
- Write JSON {"transaction": "<id>", "debit": "x.xx", "credit": "x.xx", "difference": "x.xx"} (difference = debit - credit) to `answer.txt`.
