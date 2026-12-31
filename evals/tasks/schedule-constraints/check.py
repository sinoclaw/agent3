import sys, json, itertools
from pathlib import Path
ws = Path(sys.argv[1])
jobs = json.loads((ws / "jobs.json").read_text(encoding="utf-8"))
by = {j["id"]: j for j in jobs}
def feasible(ids):
    # try all permutations respecting requires & deadlines (small sets)
    for perm in itertools.permutations(ids):
        t = 0; done = set(); ok = True
        for jid in perm:
            j = by[jid]
            if any(r not in done for r in j["requires"]):
                ok = False; break
            t += j["duration"]
            if t > j["deadline"]:
                ok = False; break
            done.add(jid)
        if ok:
            return True
    return False
def best_profit():
    best = 0
    n = len(jobs)
    for mask in range(1 << n):
        ids = [jobs[i]["id"] for i in range(n) if mask >> i & 1]
        prof = sum(jobs[i]["profit"] for i in range(n) if mask >> i & 1)
        if prof > best and feasible(ids):
            best = prof
    return best
opt = best_profit()
got = None
p = ws / "answer.txt"
if p.is_file():
    try: got = json.loads(p.read_text(encoding="utf-8"))
    except Exception: got = None
ids = got.get("jobs") if isinstance(got, dict) else None
ids_ok = isinstance(ids, list) and len(ids) == len(set(ids)) and all(isinstance(x, str) and x in by for x in ids)
feas = bool(ids_ok) and feasible(ids)
prof_ok = bool(ids_ok) and isinstance(got.get("profit"), int) and got.get("profit") == sum(by[x]["profit"] for x in ids)
opt_ok = prof_ok and got.get("profit") == opt and ids == sorted(ids)
res = [ids_ok and feas, prof_ok, opt_ok]
print(json.dumps({"n_passed": sum(bool(x) for x in res), "n_criteria": 3, "all_pass": all(res)}))
