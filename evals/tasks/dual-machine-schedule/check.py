import sys, json
from functools import lru_cache
from pathlib import Path
ws = Path(sys.argv[1])
jobs = json.loads((ws / "jobs.json").read_text(encoding="utf-8"))
by = {j["id"]: j for j in jobs}
idx = {j["id"]: i for i, j in enumerate(jobs)}
ridx = {"j1": 0, "j2": 1, "j3": 2, "j4": 3}
@lru_cache(maxsize=None)
def solve(mask, t1, t2, fins):
    best = 0
    for i, j in enumerate(jobs):
        if mask >> i & 1: continue
        if any(not (mask >> idx[r] & 1) for r in j["requires"]): continue
        ready = max([fins[ridx[r]] for r in j["requires"]] or [0])
        for m in j["eligible"]:
            free = t1 if m == "M1" else t2
            st = max(free, ready); nt = st + j["duration"]
            if nt > j["deadline"]: continue
            n1, n2 = (nt, t2) if m == "M1" else (t1, nt)
            nf = list(fins)
            if j["id"] in ridx: nf[ridx[j["id"]]] = nt
            best = max(best, j["profit"] + solve(mask | (1 << i), n1, n2, tuple(nf)))
    return best
opt = solve(0, 0, 0, tuple([-1] * 4))
got = None
p = ws / "answer.txt"
if p.is_file():
    try: got = json.loads(p.read_text(encoding="utf-8"))
    except Exception: got = None
sched = got.get("schedule") if isinstance(got, dict) else None
res = []
valid = isinstance(sched, list) and all(isinstance(x, dict) and x.get("job") in by and isinstance(x.get("start"), int) and isinstance(x.get("machine"), str) for x in sched)
if valid:
    ids = [x["job"] for x in sched]
    if len(ids) != len(set(ids)): valid = False
if valid:
    for x in sched:
        j = by[x["job"]]
        if x["machine"] not in j["eligible"]: valid = False; break
        if x["start"] < 0 or x["start"] + j["duration"] > j["deadline"]: valid = False; break
        for r in j["requires"]:
            rj = [y for y in sched if y["job"] == r]
            if not rj or rj[0]["start"] + by[r]["duration"] > x["start"]:
                valid = False; break
        if not valid: break
    for m in ("M1", "M2"):
        ivals = sorted((x["start"], x["start"] + by[x["job"]]["duration"]) for x in sched if x["machine"] == m)
        for (a1, b1), (a2, b2) in zip(ivals, ivals[1:]):
            if a2 < b1: valid = False
if valid:
    prof = sum(by[x["job"]]["profit"] for x in sched)
    res.append(True)
    res.append(isinstance(got.get("profit"), int) and got.get("profit") == prof)
    res.append(prof == opt)
else:
    res += [False, False, False]
print(json.dumps({"n_passed": sum(bool(x) for x in res), "n_criteria": 3, "all_pass": all(res)}))
