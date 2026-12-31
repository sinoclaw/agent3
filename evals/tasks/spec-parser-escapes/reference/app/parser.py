def _split_fields(text):
    parts, buf = [], []
    in_quote = False
    esc = False
    for ch in text:
        if in_quote:
            buf.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_quote = False
            continue
        if ch == '"':
            in_quote = True
            buf.append(ch)
        elif ch == ";":
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    if in_quote:
        raise ValueError("unterminated quote")
    parts.append("".join(buf))
    return parts


def _decode_quoted(v):
    out = []
    i = 0
    while i < len(v):
        ch = v[i]
        if ch == "\\" and i + 1 < len(v) and v[i + 1] in ('"', "\\", ";"):
            out.append(v[i + 1])
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def parse_record(text):
    text = str(text or "")
    if not text.strip():
        return {}
    out = {}
    for part in _split_fields(text):
        if not part.strip():
            continue
        if "=" not in part:
            raise ValueError("malformed field")
        k, v = part.split("=", 1)
        key = k.strip()
        val = v.strip()
        if not key or not val:
            raise ValueError("malformed field")
        if key in out:
            raise ValueError(f"duplicate key: {key}")
        if val.startswith('"'):
            if len(val) < 2 or not val.endswith('"') or val.endswith('\\"'):
                raise ValueError("unterminated quote")
            out[key] = _decode_quoted(val[1:-1])
        else:
            out[key] = val
    return out
