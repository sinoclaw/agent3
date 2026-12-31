"""Cross-process graph-state checkpoints for a running turn.

The turn itself is already crash-visible (``inflight.json`` + transcript notice), but
the *work* inside the turn was lost: restarting meant re-sending the message and
re-paying for every model/tool call the agent had already made.

This module persists what langgraph's checkpointer persists — the graph state after
every super-step (model call, tool call, middleware hook) — to
``<session_dir>/graph_state.pkl``.  After a crash/restart the same thread can be
resumed with ``agent.invoke(None, config)``: completed steps are not re-executed, only
the interrupted one runs again.

The file is per session and only lives while a turn is in flight (the turn engine
drops it when the turn finishes), so disk use stays bounded.  Everything is
best-effort: a broken or oversized checkpoint file is discarded, never fatal.
"""

from __future__ import annotations

import logging
import os
import pickle  # our own file, bytes are serde-encoded graph state
import threading
from pathlib import Path
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver

log = logging.getLogger("agent3.checkpoint")

STATE_FILE = "graph_state.pkl"

#: hard cap on one checkpoint file: a runaway state (huge tool output in messages)
#: drops the checkpoint instead of filling the disk
MAX_BYTES = 64 * 1024 * 1024

_STATE_ATTRS = ("storage", "writes", "blobs", "transcripts", "transcript_entries")


def state_path(session_dir: Path | str) -> Path:
    return Path(session_dir) / STATE_FILE


class FileCheckpointSaver(InMemorySaver):
    """``InMemorySaver`` that mirrors every write to a pickle file on disk.

    Reading a file written by an earlier process gives you the graph state of the
    interrupted turn: invoke the same ``thread_id`` with ``None`` as input and
    langgraph continues from the last completed super-step.
    """

    def __init__(self, path: Path | str, *, max_bytes: int = MAX_BYTES) -> None:
        super().__init__()
        self.path = Path(path)
        self.max_bytes = int(max_bytes)
        self._file_lock = threading.RLock()
        self._load()

    # -- disk sync ---------------------------------------------------------------
    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            with self.path.open("rb") as fh:
                doc = pickle.load(fh)  # noqa: S301
            if not isinstance(doc, dict):
                raise ValueError("checkpoint file is not a mapping")
            for attr in _STATE_ATTRS:
                saved = doc.get(attr)
                if saved is None:
                    continue
                target = getattr(self, attr)
                for k, v in saved.items():
                    target[k] = v
            log.info("checkpoint loaded path=%s", self.path)
        except Exception as exc:  # corrupt file: start clean, never crash the boot
            log.warning("checkpoint discard path=%s: %s", self.path, exc)
            self._reset()

    def _reset(self) -> None:
        for attr in _STATE_ATTRS:
            getattr(self, attr).clear()

    def _dump(self) -> bytes:
        doc = {attr: dict(getattr(self, attr)) for attr in _STATE_ATTRS}
        return pickle.dumps(doc, protocol=pickle.HIGHEST_PROTOCOL)

    def _flush(self) -> None:
        """Persist the current state (atomic replace); never raises."""
        with self._file_lock:
            try:
                blob = self._dump()
                if len(blob) > self.max_bytes:
                    log.warning(
                        "checkpoint too large (%d bytes > %d): dropped path=%s",
                        len(blob),
                        self.max_bytes,
                        self.path,
                    )
                    self._reset()
                    self.path.unlink(missing_ok=True)
                    return
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(self.path.suffix + ".tmp")
                tmp.write_bytes(blob)
                os.replace(tmp, self.path)
            except Exception as exc:
                log.warning("checkpoint flush failed path=%s: %s", self.path, exc)

    # -- BaseCheckpointSaver -----------------------------------------------------
    def put(self, config, checkpoint, metadata, new_versions):  # type: ignore[no-untyped-def]
        result = super().put(config, checkpoint, metadata, new_versions)
        self._flush()
        return result

    def put_writes(self, config, writes, task_id, task_path: str = ""):  # type: ignore[no-untyped-def]
        result = super().put_writes(config, writes, task_id, task_path)
        self._flush()
        return result

    def delete_thread(self, thread_id: str) -> None:  # type: ignore[override]
        super().delete_thread(thread_id)
        self._flush()

    # -- lifecycle ---------------------------------------------------------------
    def discard(self) -> None:
        """Drop the checkpoint from memory and disk (turn finished or abandoned)."""
        with self._file_lock:
            self._reset()
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                pass

    def has_state(self, thread_id: str) -> bool:
        """True when ``thread_id`` has at least one checkpoint to resume from."""
        with self._file_lock:
            return bool(_thread_checkpoints(self, thread_id))


def _thread_checkpoints(saver: InMemorySaver, thread_id: str) -> list[str]:
    out: list[str] = []
    for ns_map in saver.storage.get(thread_id, {}).values():
        out.extend(ns_map.keys())
    return out


def has_resume_state(session_dir: Path | str, thread_id: str | None = None) -> bool:
    """Cheap on-disk probe: is there a checkpoint file (for ``thread_id``) to resume?"""
    path = state_path(session_dir)
    if not path.is_file():
        return False
    if thread_id is None:
        return path.stat().st_size > 0
    try:
        with path.open("rb") as fh:
            doc: dict[str, Any] = pickle.load(fh)  # noqa: S301
        return thread_id in doc.get("storage", {})
    except Exception:
        return False
