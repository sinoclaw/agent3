import sys, json
from pathlib import Path
ws = Path(sys.argv[1])
ref = ws / "answer.txt"
want = json.loads("{\"posted_count\": 60, \"total_cny\": \"3795.34\", \"top_account\": \"acct-sales\"}")
got = None
if ref.is_file():
    try: got = json.loads(ref.read_text(encoding="utf-8"))
    except Exception: got = None
res = [isinstance(got, dict) and str(got.get("posted_count")) == str(want["posted_count"]),
       isinstance(got, dict) and str(got.get("total_cny")) == want["total_cny"],
       isinstance(got, dict) and str(got.get("top_account")) == want["top_account"]]
print(json.dumps({"n_passed": sum(bool(x) for x in res), "n_criteria": 3, "all_pass": all(res)}))
