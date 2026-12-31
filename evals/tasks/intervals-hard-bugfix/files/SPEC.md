# Intervals
`merge_intervals(intervals)`:
- Input is a list of closed `[start, end]` pairs (ints), in any order.
- Invalid entries where `start > end` are silently ignored.
- Merge overlapping OR touching intervals ([1,3] and [3,5] -> [1,5]).
- Return sorted list of `[start, end]` lists; never mutate the input list or its inner lists.

`covered_length(intervals)`:
- Total length covered by the merged intervals (touching intervals merge, length of [a,b] is b-a).
- Empty / all-invalid input -> 0.
