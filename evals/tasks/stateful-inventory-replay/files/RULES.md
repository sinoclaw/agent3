# Inventory replay (process events in ascending `seq`; dates are chronological)
Maintain per-SKU FIFO lots (qty, unit_cost, expiry, buy seq), and a per-SKU reserved pool.
1. BEFORE each event: remove every lot of that SKU whose `expiry` is strictly before the event date; add removed qty * unit_cost to spoilage.
2. `buy` / `return`: add a new lot (qty, cost, expiry); lots are consumed FIFO by earliest `expiry`, then earliest seq.
3. `reserve`: reserved[sku] += qty. `release`: reserved[sku] = max(0, reserved[sku] - qty). (Reservations do not move lots.)
4. `sell`: available = max(0, total on-hand qty - reserved[sku]); take = min(qty, available). Consume `take` from FIFO lots: add consumed_qty * unit_cost to cogs and consumed_qty * price to revenue. unmet_units += qty - take.
5. No expiry processing after the last event.
All money sums are exact Decimal; output each aggregate rounded HALF_UP to 2 decimals.
Write JSON {"revenue": "x.xx", "cogs": "x.xx", "spoilage": "x.xx", "ending_units": int, "ending_value": "x.xx", "unmet_units": int} to `answer.txt`.
