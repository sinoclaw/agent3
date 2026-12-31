# Two-machine scheduling
- Machines: M1 and M2. Each job may run on one of its `eligible` machines, non-preemptive, duration integer, start time integer >= 0.
- Each machine runs at most one job at a time; jobs on a machine do not overlap; idle gaps allowed.
- A job must finish at or before its `deadline`; every job in `requires` must be selected and finish before this job starts (strictly earlier: finish <= start).
- Maximise total profit of selected jobs. Output a valid optimal schedule: JSON {"profit": int, "schedule": [{"job": id, "machine": "M1"|"M2", "start": int}, ...]} (any order).
