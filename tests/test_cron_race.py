"""Two processes writing the cron store at once must not lose jobs or crash.

Regression: ``save()`` used a fixed ``cron.tmp`` name, so a concurrent scheduler loop
and a CLI/agent ``cron_add`` collided and one of them died with
``FileNotFoundError: 'cron.tmp' -> 'cron.json'`` (observed in gateway events 2026-12-31).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from agent3.tools.cron import CronStore

_WRITER = """
import sys
from agent3.tools.cron import CronStore

path, worker, count = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
store = CronStore(path)
for i in range(count):
    store.add("every 1h", f"from worker {worker}", f"sess:{worker}:{i}")
print("ok", worker)
"""


def test_concurrent_processes_keep_every_job(tmp_path: Path) -> None:
    store_path = tmp_path / "cron.json"
    workers, per_worker = 8, 20
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", _WRITER, str(store_path), str(w), str(per_worker)],
            cwd=Path(__file__).resolve().parents[1],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for w in range(workers)
    ]
    failures = []
    for p in procs:
        _out, err = p.communicate(timeout=120)
        if p.returncode != 0:
            failures.append(err[-800:])
    assert not failures, "\n".join(failures)

    data = json.loads(store_path.read_text(encoding="utf-8"))
    assert len(data["jobs"]) == workers * per_worker, f"lost jobs: {len(data['jobs'])}"
    # no leftover temp files from the unique-name save path
    assert list(tmp_path.glob("cron.json.*.tmp")) == []


def test_refresh_before_mutate_picks_up_other_writer(tmp_path: Path) -> None:
    """A long-lived store must not clobber a job another process just added."""
    path = tmp_path / "cron.json"
    a = CronStore(path)
    a.add("every 1h", "first", "s1")
    b = CronStore(path)  # separate process view
    b.add("every 2h", "second", "s2")
    a.remove(a.list()[0].id)  # a still has the stale snapshot
    fresh = CronStore(path)
    assert [j.prompt for j in fresh.list()] == ["second"]
