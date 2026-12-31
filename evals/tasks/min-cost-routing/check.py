import sys, json, heapq
from pathlib import Path
ws = Path(sys.argv[1])
g = json.loads((ws / "graph.json").read_text(encoding="utf-8"))
adj = {n: [] for n in g["nodes"]}
for a, b, w in g["edges"]:
    adj[a].append((b, w))
def best():
    pq = [(0, g["start"], False)]; seen = {}
    while pq:
        c, u, has = heapq.heappop(pq)
        if u == g["target"] and has: return c
        st = (u, has)
        if st in seen: continue
        seen[st] = c
        for v, w in adj[u]:
            heapq.heappush(pq, (c + w, v, has or v == g["required"]))
    return None
opt = best()
got = None
p = ws / "answer.txt"
if p.is_file():
    try: got = json.loads(p.read_text(encoding="utf-8"))
    except Exception: got = None
res = []
path = got.get("path") if isinstance(got, dict) else None
valid = isinstance(path, list) and path and path[0] == g["start"] and path[-1] == g["target"]
edges = {(a, b): w for a, b, w in g["edges"]}
cost = 0
if valid:
    for a, b in zip(path, path[1:]):
        if (a, b) not in edges:
            valid = False; break
        cost += edges[(a, b)]
res.append(bool(valid))
res.append(bool(valid) and g["required"] in path)
res.append(bool(valid) and isinstance(got.get("cost"), int) and got.get("cost") == cost == opt)
print(json.dumps({"n_passed": sum(bool(x) for x in res), "n_criteria": 3, "all_pass": all(res)}))
