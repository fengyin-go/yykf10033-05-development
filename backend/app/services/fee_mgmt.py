"""费用管理领域服务：在通用费用审核之上，补充罚息减免冲账入账规则。

冲账入账口径（按剩余款和限额判定）：
- 只有「待冲账」的减免冲账待办可以入账；
- 限额：冲账金额不得超过罚息减免的核准金额；
- 剩余款：已入账减免 + 本轮入账不得超过该笔罚息金额；
- 幂等：同一核准回执重复提交，只保留同一笔冲账记录，余额不重复扣减；
- 冲账成功后回写罚息审批原件（罚息单与减免申请），下一笔减免按扣减后的余额办理。
"""
from __future__ import annotations

from typing import Any

import app.store as _store_mod
from app.services.base import BaseModuleService


def _store():
    return _store_mod.store


def _num(value: Any) -> float:
    try:
        return round(float(str(value).replace(",", "").strip()), 2)
    except (TypeError, ValueError):
        return 0.0


class FeeMgmtService(BaseModuleService):
    MODULE = "fee_mgmt"
    ENTITY = "费用单"
    OPERATION_TERM = "审核费用"
    LIST_FIELDS = ["关联合同", "费用类型", "费用金额", "收费日期", "收费方式", "经办人员", "是否开票", "备注说明"]
    REQUIRED_FIELDS = ["关联合同", "费用类型", "费用金额"]
    STATUS_ORDER = ["草稿", "待审核", "待冲账", "已收取", "已退还", "已冲账"]
    ACTION_RULES = {"审核费用": "已收取", "退回费用": "草稿", "开票处理": "已收取", "冲账入账": "已冲账"}
    NEGATIVE_ACTIONS = []

    TERMINAL_STATUSES = {"已收取", "已退还", "已冲账"}

    def run_action(
        self, entry_id: int, action: str, operator: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        if action == "冲账入账":
            entry = _store().find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            return self._offset(entry)
        entry, msg = super().run_action(entry_id, action, operator=operator)
        if entry is not None:
            entry["pending"] = entry.get("status") not in self.TERMINAL_STATUSES
        return entry, msg

    def offset_todos(self) -> list[dict[str, Any]]:
        """费用经办视角：等待冲账入账的减免待办。"""
        return [row for row in _store().rows(self.MODULE) if row.get("status") == "待冲账"]

    # ------------------------------------------------------------------
    # 冲账入账：按剩余款和限额判定，同一核准回执幂等
    # ------------------------------------------------------------------
    def _offset(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        receipt = str(entry.get("核准回执") or "").strip()
        if not receipt:
            return None, "该费用单不是罚息减免冲账待办，缺少核准回执，不能冲账入账"
        if entry.get("status") == "已冲账":
            # 同一回执重复提交：直接返回原冲账记录，不再入账
            return entry, f"核准回执{receipt}已冲账入账，重复提交不再生成新的冲账记录"
        if entry.get("status") != "待冲账":
            return None, f"费用单当前状态为「{entry.get('status')}」，不能冲账入账"
        # 幂等兜底：同一回执已有冲账记录时，重复待办只标记、不重复入账
        for row in _store().rows(self.MODULE):
            if (
                row is not entry
                and str(row.get("核准回执") or "") == receipt
                and row.get("status") == "已冲账"
            ):
                entry["status"] = "已冲账"
                entry["pending"] = False
                entry["备注说明"] = f"{entry.get('备注说明', '')}（重复提交，冲账以首次记录为准）"
                return entry, f"核准回执{receipt}已冲账，本次为重复提交，仅保留原冲账记录"
        penalty = _store().find("overdue_penalty", int(entry.get("关联罚息单id") or 0))
        if penalty is None:
            return None, "冲账待办缺少关联罚息单，不能入账"
        relief = _store().find("penalty_relief", int(entry.get("减免申请id") or 0))
        if relief is None:
            return None, "找不到对应的减免核准记录，不能入账"
        # 限额判定：冲账金额不得超过核准金额
        approved = _num(relief.get("核准金额"))
        amount = _num(entry.get("费用金额"))
        if amount <= 0:
            return None, "冲账金额必须大于 0"
        if amount > approved:
            return None, f"冲账金额{amount}元超出核准限额{approved}元，冲账未通过"
        # 剩余款判定：已入账减免 + 本轮入账不得超过该笔罚息
        total = _num(penalty.get("罚息金额"))
        posted = _num(penalty.get("已入账减免"))
        if round(posted + amount, 2) > total:
            return None, (
                f"已入账减免{posted}元加本轮{amount}元将超过罚息{total}元，冲账未通过"
            )
        entry["status"] = "已冲账"
        entry["pending"] = False
        from app.services.data_flow import flow_09_fee_offset_writeback
        flow_09_fee_offset_writeback(entry["id"])
        remaining = round(total - _num(penalty.get("已入账减免")), 2)
        return entry, f"核准回执{receipt}冲账入账{amount}元成功，罚息单剩余未冲减{remaining}元"
