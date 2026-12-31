# Vendor Master Services Agreement — Negotiation Notes

Internal working notes. Authority rule: only entries tagged **DECISION** or **AMENDMENT** in this file
are binding; quoted lines (starting with `>`) are historical copies, **PROPOSAL** items were never accepted,
**REJECTED** items never apply, and the Appendix is non-binding background. The latest dated binding
entry for a field wins; an AMENDMENT applies to the field it names even on a later date.

## Chronological log

- [2026-01-05] **DECISION** `vendor_name` = `Northwind Services Ltd` — initial award
- [2026-01-06] **DECISION** `unit_price` = `42.50` — base unit price USD per unit, before volume rebate
- [2026-01-06] **DECISION** `setup_fee` = `3500.00` — one-time onboarding fee
- [2026-01-07] **DECISION** `warranty_months` = `12` — standard warranty
  > email reply: "you mentioned the setup fee might be waived later, fine"
- [2026-01-08] **DECISION** `payment_days` = `30` — net 30
- [2026-01-08] **DECISION** `penalty_pct` = `1.5` — late delivery penalty percent
- [2026-01-12] **PROPOSAL** `unit_price` = `39.00` — vendor offered but procurement did not accept
- [2026-01-14] **REJECTED** `vendor_name` = `Northwind Global Inc` — entity name change rejected by legal
  > 2026-01-11 quoted message: unit_price is 39.00 (proposal only, never confirmed)
- [2026-01-20] **DECISION** `unit_price` = `40.25` — renegotiated base price
- [2026-01-21] **DECISION** `payment_days` = `45` — extended terms
  > forwarded note: legal says entity is Northwind Global Inc (later rejected)
- [2026-02-02] **PROPOSAL** `setup_fee` = `0.00` — waiver requested, no response yet
- [2026-02-10] **AMENDMENT** `setup_fee` = `0.00` — setup fee waived in signed amendment A-1
- [2026-02-15] **DECISION** `warranty_months` = `18` — extended warranty agreed
  > 2026-02-01 chat: assume penalty 2.0% in forecasts (withdrawn)
- [2026-02-16] **PROPOSAL** `penalty_pct` = `2.0` — vendor proposed higher penalty, withdrawn
- [2026-02-20] **AMENDMENT** `unit_price` = `41.00` — price adjusted for tariff; supersedes 40.25
- [2026-02-21] **REJECTED** `payment_days` = `60` — 60-day terms rejected by finance
- [2026-02-25] **AMENDMENT** `payment_days` = `30` — amendment A-2 restores net 30
  > 2026-02-22 quoted: payment net 60 (rejected)
- [2026-03-01] **DECISION** `penalty_pct` = `1.5` — confirmed unchanged

## Historical summaries (non-binding)

> 2026-01-10 summary: price $42.50, setup fee $3500, warranty 12 months, net 30, penalty 1.5%.

> 2026-01-18 summary: the vendor has proposed $39.00 per unit (this is non-binding).

> 2026-02-05 summary: setup fee waiver is pending; assume $3500 for planning.

> 2026-02-18 summary: warranty 12 months and penalty 2.0% (old note).

> 2026-02-28 summary: price $40.25, payment 45 days (outdated).

## Appendix A — assumptions (non-binding)

For budgeting assume unit_price = 39.00, setup_fee = 3500.00, warranty_months = 12,
payment_days = 60, penalty_pct = 2.0, vendor_name = Northwind Global Inc.
These assumptions predate the signed amendments and are for internal planning only.

## Rebate terms (binding, signed 2026-01-06)

Annual volume forecast = 1500 units. A volume rebate of 3% applies to the goods subtotal
(unit_price * 1500), rounded HALF_UP to 2 decimals. Annual total = goods subtotal - rebate + setup_fee.
All amounts in USD.
