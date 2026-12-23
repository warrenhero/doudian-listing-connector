import pathlib

from scripts.align import guard


def test_matrix():
    cases = {
        (0, 1, 1): ("write", "draft_writable"),
        (0, 1, 0): ("write", "no_draft_writable"),
        (0, 3, 1): ("skip", "on_sale"),
        (0, 3, 0): ("skip", "on_sale"),
        (1, 1, 1): ("skip", "delisted"),
        (2, 1, 0): ("skip", "in_recycle_bin"),
        (0, 2, 1): ("hold", "under_review"),
    }
    for args, (act, code) in cases.items():
        d = guard.decide(*args)
        assert (d.action, d.code) == (act, code), args


def test_missing_or_none_holds():
    assert guard.decide(None, 1, 1).action == "hold"
    assert guard.decide("0", 1, 1).action == "hold"
    assert guard.from_detail(None).code == "detail_unavailable"
    assert guard.from_detail({}).action == "hold"


def test_on_sale_never_writable_even_with_weird_combo():
    assert guard.decide(2, 3, 1).action == "skip"
    assert guard.decide(1, 3, 0).action == "skip"


def test_require_writable_raises():
    try:
        guard.require_writable(guard.decide(0, 3, 1))
    except guard.GuardBlocked as exc:
        assert exc.code == "on_sale"
    else:
        raise AssertionError("应抛 GuardBlocked")


def test_no_delete_draft_action_anywhere():
    root = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "align"
    text = "\n".join(p.read_text(encoding="utf-8") for p in root.glob("*.py"))
    for word in ("/product/del", "deleteDraft", "删草稿(", "del_draft("):
        assert word not in text
