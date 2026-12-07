"""The journal: every browser action the agent asked for, and what Tutela decided.

One JSON line per call. Each line carries the hash of the line before it, so removing, editing
or reordering a line breaks the chain (`tutela verify`). What the agent typed is kept as a
fingerprint, never as text: a journal should not become a second copy of your passwords.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

GENESIS = "0" * 64
# Arguments whose values are typed into pages or scripts: stored as sha256, never as text.
SECRET_KEYS = {"value", "text", "promptText", "function", "initScript", "extraHttpHeaders", "logpoints"}


def _digest(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def redact(args):
    if isinstance(args, dict):
        out = {}
        for k, v in args.items():
            if k in SECRET_KEYS and v not in (None, ""):
                out[k] = {"sha256": hashlib.sha256(str(v).encode("utf-8")).hexdigest(), "chars": len(str(v))}
            else:
                out[k] = redact(v)
        return out
    if isinstance(args, list):
        return [redact(v) for v in args]
    return args


class Journal:
    def __init__(self, path: str | os.PathLike):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._seq, self._prev = self._tail()

    def _tail(self) -> tuple[int, str]:
        if not self.path.exists():
            return 0, GENESIS
        last = None
        with self.path.open("r", encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    last = line
        if not last:
            return 0, GENESIS
        entry = json.loads(last)
        return int(entry["seq"]), entry["hash"]

    def write(self, **fields) -> dict:
        with self._lock:
            entry = {
                "seq": self._seq + 1,
                "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                **fields,
                "prev": self._prev,
            }
            if "args" in entry:
                entry["args"] = redact(entry["args"])
            entry["hash"] = _digest(entry)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            self._seq, self._prev = entry["seq"], entry["hash"]
            return entry


def verify(path: str | os.PathLike) -> tuple[bool, str, int]:
    """Check the chain. Returns (ok, message, entries)."""
    p = Path(path)
    if not p.exists():
        return True, "no journal yet", 0
    prev, n = GENESIS, 0
    with p.open("r", encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                return False, f"line {lineno}: not valid JSON", n
            claimed = entry.pop("hash", None)
            if entry.get("prev") != prev:
                return False, f"line {lineno}: chain broken (an entry was removed, added or reordered)", n
            if _digest(entry) != claimed:
                return False, f"line {lineno}: entry was edited after it was written", n
            if entry.get("seq") != n + 1:
                return False, f"line {lineno}: sequence jumps from {n} to {entry.get('seq')}", n
            prev, n = claimed, n + 1
    return True, f"{n} entries, chain intact, head {prev[:16]}", n


def tail(path: str | os.PathLike, n: int = 20) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    lines = [l for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
    return [json.loads(l) for l in lines[-n:]]
