"""段 3 写入准入矩阵：只判断动作，不发起任何写入；本包永不出现删草稿动作。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Decision:
    action: str  # "write" | "skip" | "hold"
    code: str
    reason: str


class GuardBlocked(RuntimeError):
    def __init__(self, decision: Decision):
        super().__init__(decision.reason)
        self.action = decision.action
        self.code = decision.code
        self.reason = decision.reason


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def decide(status: Any, check_status: Any, draft_status: Any) -> Decision:
    if not all(_is_int(v) for v in (status, check_status, draft_status)):
        return Decision("hold", "status_unknown", f"状态字段缺失或类型异常: {status}/{check_status}/{draft_status}")
    if check_status == 3:
        return Decision("skip", "on_sale", "已上架在售，红线一律跳过")
    if status == 2:
        return Decision("skip", "in_recycle_bin", "已进回收站，先人工恢复，恢复后再判定")
    if status == 1:
        return Decision("skip", "delisted", "已下架，本期不处理")
    if check_status == 2:
        return Decision("hold", "under_review", "草稿审核中，等审核结束")
    if status == 0 and check_status == 1 and draft_status == 1:
        return Decision("write", "draft_writable", "未提审草稿，可直接写")
    if status == 0 and check_status == 1 and draft_status == 0:
        return Decision("write", "no_draft_writable", "未发布无草稿版本，可直接写")
    return Decision("hold", "status_unexpected", f"未覆盖状态组合: {status}/{check_status}/{draft_status}")


def from_detail(detail: dict | None) -> Decision:
    if not isinstance(detail, dict):
        return Decision("hold", "detail_unavailable", "商品详情缺失或查询失败")
    return decide(detail.get("status"), detail.get("check_status"), detail.get("draft_status"))


def require_writable(decision: Decision) -> None:
    if decision.action != "write":
        raise GuardBlocked(decision)
