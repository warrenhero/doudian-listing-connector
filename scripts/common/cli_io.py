"""脚本公共出口：成功 stdout 单行 JSON；失败 stderr 单行 JSON 且非 0 退出。"""
from __future__ import annotations

import json
import sys
from typing import Callable


class UsageError(ValueError):
    pass


def emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _err(exc: BaseException) -> None:
    from scripts.common.doudian_cli import mask_text
    message = mask_text(str(exc))[:500]
    body = {"ok": False, "error": {"type": type(exc).__name__, "message": message}}
    sys.stderr.write(json.dumps(body, ensure_ascii=False) + "\n")
    sys.stderr.flush()


def run_cli(fn: Callable[[list[str] | None], dict], argv: list[str] | None = None) -> int:
    try:
        payload = fn(argv)
    except UsageError as exc:
        _err(exc)
        return 2
    except Exception as exc:  # noqa: BLE001 - 统一出口
        _err(exc)
        return getattr(exc, "exit_code", None) or 1
    emit(payload)
    if payload.get("ok", True):
        return 0
    return 3 if payload.get("error_code") == "auth_error" else 1
