# Single-machine scheduling
Each job has id, profit, duration, deadline, requires (ids that must finish before it starts).
- There is one machine; jobs run one at a time without idle time between selected jobs (you may skip jobs).
- A selected job must finish at or before its `deadline`; all its `requires` must be selected and finish earlier.
- Maximise total profit of the selected set.
- Write JSON {"profit": <int>, "jobs": [ids sorted alphabetically]} to `answer.txt`.
