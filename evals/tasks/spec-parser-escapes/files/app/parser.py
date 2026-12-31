def parse_record(text):
    out = {}
    for part in text.split(";"):
        if not part.strip():
            continue
        k, v = part.split("=", 1)
        out[k.strip()] = v.strip()
    return out
