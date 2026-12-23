import json

from scripts.common.doudian_cli import AuthError, DoudianCli, DoudianError, error_text


def _cli(handler):
    calls = []

    def ex(argv):
        calls.append(list(argv))
        return handler(argv)

    return DoudianCli(exec=ex), calls


def test_api_unwraps_data_and_passes_data_file():
    seen = {}

    def h(argv):
        i = argv.index("--data")
        with open(argv[i + 1][1:], encoding="utf-8") as f:
            seen["body"] = f.read()
        return 0, json.dumps({"ok": True, "dry_run": False, "data": {"product_id": "1"}, "meta": {}}), ""

    cli, calls = _cli(h)
    assert cli.api("POST", "/product/detail", {"product_id": "1"}) == {"product_id": "1"}
    assert json.loads(seen["body"]) == {"product_id": "1"}
    assert calls[0][:3] == ["doudian-open-cli", "api", "POST"] and "--path" in calls[0]


def test_dry_run_flag_only_when_true():
    cli, calls = _cli(lambda a: (0, json.dumps({"ok": True, "dry_run": True, "data": None}), ""))
    cli.api("POST", "/product/editV2", {}, dry_run=True)
    cli.api("POST", "/product/editV2", {})
    assert "--dry-run" in calls[0] and "--dry-run" not in calls[1]


def test_exit_3_is_auth_error():
    cli, _ = _cli(lambda a: (3, "", json.dumps({"code": "auth.expired", "message": "授权过期"})))
    try:
        cli.api("POST", "/product/detail", {})
    except AuthError as exc:
        assert exc.exit_code == 3 and isinstance(exc, DoudianError)
    else:
        raise AssertionError("应抛 AuthError")


def test_ok_false_with_permission_denied():
    cli, _ = _cli(lambda a: (1, "", json.dumps({"code": "isv.app-permissions-insufficient", "message": "无权限"})))
    try:
        cli.api("POST", "/product/getComponentTemplate", {})
    except DoudianError as exc:
        assert exc.is_permission_denied
    else:
        raise AssertionError("应抛 DoudianError")


def test_auth_status_normalizes():
    payload = {"ok": True, "identity": {"kind": "authorized", "app_key": "k", "expires_at": "2026-12-24T14:18:11Z"},
               "data": {"authenticated": True}}
    cli, _ = _cli(lambda a: (0, json.dumps(payload), ""))
    assert cli.auth_status() == {"authorized": True, "kind": "authorized", "expires_at": "2026-12-24T14:18:11Z"}
    cli2, _ = _cli(lambda a: (0, json.dumps({"ok": True, "identity": {"kind": "generic"}, "data": {"authenticated": True}}), ""))
    assert cli2.auth_status()["authorized"] is False


def test_error_text_masks_tokens():
    exc = DoudianError("失败 access_token=abc123 app_secret: s3cr3t\n第二行")
    out = error_text(exc)
    assert "abc123" not in out and "s3cr3t" not in out and "\n" not in out
