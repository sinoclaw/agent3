# Category roll-up
- A node with `active: false` contributes 0 and its whole subtree is ignored.
- A node with children contributes the sum of its children (its own `amount` is normally 0; if its own amount is non-zero, add its own discounted amount too).
- A leaf contributes `amount * (100 - discount_pct) / 100` rounded HALF_UP to 2 decimals.
- Output JSON mapping each top-level category name to its total as a two-decimal string (in the file's top-level order).
