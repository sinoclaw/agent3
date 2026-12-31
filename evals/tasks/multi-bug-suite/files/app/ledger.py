from .textutil import normalize_key


def summarize(entries):
    out = {}
    for e in entries:
        k = normalize_key(e["vendor"])
        out[k] = out.get(k, 0.0) + float(e["amount"])
    return {k: f"{round(v, 2):.2f}" for k, v in out.items()}
