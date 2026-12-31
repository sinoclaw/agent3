import sys, json
from pathlib import Path
ws = Path(sys.argv[1])
res = []
sys.path.insert(0, str(ws))
try:
    from app.textutil import normalize_key
    from app.cache import LRUCache
    from app.ledger import summarize
    res.append(normalize_key("  Ａcme, Inc.!! ") == "acme, inc")
    res.append(normalize_key("Foo\t  Bar;;") == "foo bar" and normalize_key("...") == "")
    c = LRUCache(2); c.put("a", 1); c.put("b", 2); c.get("a"); c.put("c", 3)
    res.append(c.keys() == ["a", "c"] and c.get("b") is None)
    c2 = LRUCache(2); c2.put("a", 1); c2.put("b", 2); c2.put("a", 9); c2.put("c", 3)
    res.append(c2.get("a") == 9 and c2.keys() == ["c", "a"] and c2.get("b") is None)
    ents = [
        {"vendor": "Acme, Inc.", "amount": "10.005", "status": "ok"},
        {"vendor": "ＡCME, INC!!", "amount": "0.10", "status": "ok"},
        {"vendor": "Acme Inc", "amount": "99.99", "status": "void"},
        {"vendor": "Beta Co", "amount": "2.00", "status": "ok"},
    ]
    snap = [dict(x) for x in ents]
    got = summarize(ents)
    res.append(got.get("acme, inc") == "10.11" and got.get("beta co") == "2.00" and len(got) == 2)
    res.append(list(got.keys()) == sorted(got.keys()) and ents == snap)
except Exception as e:
    print("ERR", e)
print(json.dumps({"n_passed": sum(bool(x) for x in res), "n_criteria": 6, "all_pass": len(res)==6 and all(res)}))
