"""--timing：阶段耗时与外部调用计数（日志写 stderr，stdout 保持纯 JSON）。"""
from __future__ import annotations

import json
import sys
import time
from contextlib import contextmanager
from typing import Any, TextIO


class Timer:
    def __init__(self, enabled: bool = False, stream: TextIO | None = None):
        self.enabled = bool(enabled)
        self._stream = stream
        self.t0 = time.perf_counter()
        self.stages: list[dict] = []
        self.counts: dict[str, int] = {}

    @property
    def stream(self) -> TextIO:
        return self._stream if self._stream is not None else sys.stderr

    def count(self, key: str, n: int = 1) -> None:
        if not self.enabled:
            return
        self.counts[key] = self.counts.get(key, 0) + int(n)

    def merge_counts(self, counts: dict[str, int] | None) -> None:
        if not self.enabled or not counts:
            return
        for key, n in counts.items():
            self.count(key, n)

    def record(self, stage: str, sec: float, **meta: Any) -> None:
        if not self.enabled:
            return
        rec = {"stage": stage, "sec": round(float(sec), 3), **meta}
        self.stages.append(rec)
        self.stream.write(json.dumps({"timing": rec}, ensure_ascii=False) + "\n")
        self.stream.flush()

    @contextmanager
    def stage(self, name: str, **meta: Any):
        if not self.enabled:
            yield
            return
        t = time.perf_counter()
        try:
            yield
        finally:
            self.record(name, time.perf_counter() - t, **meta)

    def summary(self) -> dict:
        return {
            "enabled": self.enabled,
            "total_sec": round(time.perf_counter() - self.t0, 3),
            "calls": dict(self.counts),
            "stages": list(self.stages),
        }

    def emit_summary(self) -> None:
        if not self.enabled:
            return
        self.stream.write(json.dumps({
            "timing_summary": {"total_sec": round(time.perf_counter() - self.t0, 3), "calls": dict(self.counts)},
        }, ensure_ascii=False) + "\n")
        self.stream.flush()


def log_line(prefix: str, message: str, stream: TextIO | None = None) -> None:
    """进度日志（段 0/段 3 等长流程）：始终写 stderr，不污染 stdout JSON。"""
    out = stream if stream is not None else sys.stderr
    out.write(f"{prefix} {message}\n")
    out.flush()