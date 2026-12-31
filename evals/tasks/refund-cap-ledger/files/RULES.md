# Refund cap rules
- Process rows in ascending `seq` order.
- `charge` adds to the invoice's remaining balance; `refund` subtracts from it but can never push it below 0 (excess refund is ignored).
- A refund for an invoice with no prior charge leaves remaining at 0.
- Output JSON: {"remaining": {"INV-1": "x.xx", ...all invoices that appear...}, "total_remaining": "x.xx"} with all amounts as two-decimal strings.
