"""doudian-open-cli 封装（商家授权模式）：不签名、不落密钥、日志脱敏。"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from typing import Any

EXE = "doudian-open-cli"
_MASK_RE = re.compile(
    r"(?i)(app_secret|access_token|authorization|cookie|token|verification_url)\s*[=:]\s*\S+"
)
_URL_SECRET_RE = re.compile(
    r"(?i)https?://\S*(?:verification_url|[?&](?:token|access_token|app_secret|secret)=)[^\s]*"
)


def mask_text(text: str) -> str:
    s = _MASK_RE.sub(r"\1=***", str(text))
    return _URL_SECRET_RE.sub("https://***", s)


class DoudianError(RuntimeError):
    def __init__(self, message: str, *, exit_code: int | None = None, code: str | None = None,
                 body: dict | None = None, raw: str | None = None):
        super().__init__(message)
        self.exit_code = exit_code
        self.code = code
        self.body = body if isinstance(body, dict) else {}
        self.raw = raw

    @property
    def is_permission_denied(self) -> bool:
        sub = self.body.get("sub_code") or self.body.get("code")
        return self.code == "isv.app-permissions-insufficient" or sub == "isv.app-permissions-insufficient"


class AuthError(DoudianError):
    pass


def _exec(argv: list[str]) -> tuple[int, str, str]:
    exe = shutil.which(argv[0])
    if exe:
        argv = [exe, *argv[1:]]
    try:
        p = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    except subprocess.TimeoutExpired:
        return 124, "", "doudian-open-cli timeout"
    except OSError as exc:
        return 127, "", str(exc)
    return p.returncode, p.stdout or "", p.stderr or ""


def _load_json(text: str, code: int) -> Any:
    try:
        return json.loads(text)
    except (ValueError, TypeError) as exc:
        raise DoudianError(f"doudian-open-cli 输出不是 JSON: {(text or '')[:200]}", exit_code=code, raw=text) from exc


def _parse_error(code: int, out: str, err: str) -> DoudianError:
    raw = (err or "").strip() or (out or "").strip()
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        data = None
    if isinstance(data, dict):
        message = data.get("message") or data.get("msg") or data.get("sub_msg") or raw
        body = data.get("body") if isinstance(data.get("body"), dict) else data
        exc_code = data.get("code") or data.get("sub_code")
        cls = AuthError if code == 3 else DoudianError
        return cls(f"doudian-open-cli 失败({code}): {message}", exit_code=code, code=exc_code, body=body, raw=raw)
    cls = AuthError if code == 3 else DoudianError
    return cls(f"doudian-open-cli 失败({code}): {(raw or '无输出')[:500]}", exit_code=code, raw=raw)


class DoudianCli:
    def __init__(self, exec=_exec, exe: str = EXE, timer: Any = None):
        self._exec = exec
        self.exe = exe
        self.timer = timer

    def _count(self, key: str) -> None:
        if self.timer is not None:
            self.timer.count("doudian_cli")
            self.timer.count(f"doudian_cli:{key}")

    def api(self, method: str, path: str, data: dict | None = None, *, dry_run: bool = False) -> Any:
        method = str(method).upper()
        if method not in ("GET", "POST"):
            raise ValueError(f"不支持的 method: {method}")
        if not str(path).startswith("/"):
            raise ValueError(f"path 必须以 / 开头: {path}")
        self._count(path)
        argv = [self.exe, "api", method, "--path", path, "--output", "json"]
        tmp = None
        if data is not None:
            fd, tmp = tempfile.mkstemp(prefix="doudian-api-", suffix=".json")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            argv += ["--data", "@" + tmp.replace("\\", "/")]
        if dry_run:
            argv.append("--dry-run")
        try:
            code, out, err = self._exec(argv)
        finally:
            if tmp:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        if code != 0:
            raise _parse_error(code, out, err)
        # doudian-open-cli 业务报错时可能仍返回退出码 0：stdout 为空、错误 JSON 写在 stderr
        if not (out or "").strip() and (err or "").strip():
            raise _parse_error(code, out, err)
        try:
            result = _load_json(out, code)
        except DoudianError:
            if (err or "").strip():
                raise _parse_error(code, out, err)
            raise
        if isinstance(result, dict) and result.get("ok") is not True:
            raise _parse_error(code, out, err)
        if isinstance(result, dict) and "data" in result:
            return result["data"]
        return result

    def auth_status(self) -> dict:
        self._count("auth_status")
        code, out, err = self._exec([self.exe, "auth", "status", "--output", "json"])
        if code != 0:
            raise _parse_error(code, out, err)
        result = _load_json(out, code)
        if isinstance(result, dict) and result.get("ok") is False:
            raise AuthError("doudian-open-cli 未授权", exit_code=code, raw=json.dumps(result, ensure_ascii=False))
        identity = result.get("identity") if isinstance(result, dict) else None
        identity = identity if isinstance(identity, dict) else {}
        data = result.get("data") if isinstance(result, dict) else None
        data = data if isinstance(data, dict) else {}
        return {
            "authorized": bool(data.get("authenticated")) and identity.get("kind") == "authorized",
            "kind": identity.get("kind"),
            "expires_at": identity.get("expires_at"),
        }


def error_text(exc: BaseException) -> str:
    raw = getattr(exc, "raw", None)
    text = raw if isinstance(raw, str) and raw.strip() else str(exc)
    text = mask_text(text).strip()
    return text.splitlines()[0][:300] if text else type(exc).__name__
