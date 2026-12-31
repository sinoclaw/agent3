def merge_intervals(intervals):
    """Merge overlapping/touching closed intervals; ignores start > end; does not mutate input."""
    out = []
    for start, end in sorted(([s, e] for s, e in intervals if s <= e), key=lambda x: (x[0], x[1])):
        if out and start <= out[-1][1]:
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return out


def covered_length(intervals):
    """Total length covered by merged intervals: sum(end - start)."""
    return sum(b - a for a, b in merge_intervals(intervals))
