# Shipment facts
Find the final shipped order's id, its total (items actually shipped + charged shipping, exclude cancelled lines and cancelled orders' refunds), and the actual ship date.
Later messages supersede earlier ones; quoted chains contain stale numbers/claims.
Write JSON {"order_id": "SO-...", "total": "x.xx", "ship_date": "YYYY-MM-DD"} to `answer.txt`.
