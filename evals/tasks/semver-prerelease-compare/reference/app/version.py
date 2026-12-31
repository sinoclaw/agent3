import re

_NUM = re.compile(r"^(0|[1-9][0-9]*)$")
_IDENT = re.compile(r"^[0-9A-Za-z-]+$")


def _parse(v):
    s = str(v)
    build = ""
    if "+" in s:
        s, build = s.split("+", 1)
        if not build:
            raise ValueError("invalid build")
        for part in build.split("."):
            if not part or not _IDENT.match(part):
                raise ValueError("invalid build")
    pre = []
    if "-" in s:
        s, pre_s = s.split("-", 1)
        if not pre_s:
            raise ValueError("invalid prerelease")
        for part in pre_s.split("."):
            if not part or not _IDENT.match(part):
                raise ValueError("invalid prerelease")
            pre.append(part)
    core = s.split(".")
    if len(core) != 3 or any(not _NUM.match(x) for x in core):
        raise ValueError("invalid core version")
    if pre and any(p.isdigit() and not _NUM.match(p) for p in pre):
        raise ValueError("leading zero in numeric prerelease")
    return tuple(int(x) for x in core), pre


def _cmp_pre(a, b):
    for x, y in zip(a, b):
        if x == y:
            continue
        xd, yd = x.isdigit(), y.isdigit()
        if xd and yd:
            return (int(x) > int(y)) - (int(x) < int(y))
        if xd != yd:
            return -1 if xd else 1
        return (x > y) - (x < y)
    return (len(a) > len(b)) - (len(a) < len(b))


def compare_versions(a, b):
    ca, pa = _parse(a)
    cb, pb = _parse(b)
    if ca != cb:
        return (ca > cb) - (ca < cb)
    if not pa and not pb:
        return 0
    if not pa:
        return 1
    if not pb:
        return -1
    return _cmp_pre(pa, pb)
