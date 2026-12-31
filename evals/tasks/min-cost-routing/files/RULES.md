# Constrained shortest path
- Graph is directed; edge weights are positive integers; `start`, `target`, `required` are in `graph.json`.
- Find the minimum total cost walk from start to target that visits `required` at least once.
- Write {"cost": <int>, "path": [<nodes in order>]} to `answer.txt`; path must start at start, end at target, use existing edges, contain required, and cost = sum of edge weights.
