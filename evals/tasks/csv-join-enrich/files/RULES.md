# Enrichment rules
- Include an order only if its customer exists, the customer is `active: true`, and `status` is `paid` or `shipped`.
- Net = amount * (1 - tier discount from tiers.json), rounded HALF_UP to 2 decimals.
- Sum nets per customer tier for included orders; output exactly the JSON object {"gold": "<x.xx>", "silver": "<x.xx>", "none": "<x.xx>"} (strings, 2 decimals, all three keys always present).
