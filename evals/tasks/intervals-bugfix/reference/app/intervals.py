def merge_intervals(intervals):
    """Merge overlapping closed intervals [start, end]. Returns sorted [start, end] lists."""
    out = []
    for start, end in sorted(([s, e] for s, e in intervals), key=lambda x: (x[0], x[1])):
        if out and start <= out[-1][1]:
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return out
