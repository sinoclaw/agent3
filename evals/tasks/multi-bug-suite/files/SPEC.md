# Modules

`app/textutil.py` — `normalize_key(s)`:
- Unicode NFKC normalize; lowercase; strip leading/trailing whitespace.
- Repeatedly strip trailing punctuation characters from the set `.,;:!?` (including any whitespace exposed by stripping punctuation).
- Collapse every internal whitespace run (spaces/tabs) to a single space.
- Empty/only-punctuation input -> "".

`app/cache.py` — `LRUCache(capacity)`:
- capacity is a positive int. `put(key, value)` inserts or updates; the key becomes most-recently-used (MRU).
- `get(key)` returns the value or None; a hit makes the key MRU.
- When len > capacity, evict the least-recently-used entry.
- `keys()` returns entries' keys from LRU to MRU.

`app/ledger.py` — `summarize(entries)`:
- `entries`: list of dicts {"vendor": str, "amount": str|number, "status": str}. Never mutate them.
- Ignore entries whose status != "ok".
- Group by `normalize_key(vendor)`; sum amounts with exact Decimal, round each group HALF_UP to 2 decimals.
- Return a dict {normalized_key: "x.xx"} sorted by key.
