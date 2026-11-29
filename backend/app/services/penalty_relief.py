"""罚息减免领域服务：按尚欠罚息核准减免申请，核准后联动费用管理生成冲账待办。

办理口径（与费用管理共用一套余额规则）：
- 可核减余额 = 罚息单.罚息金额 − 罚息单.减免金额（累计已核准，含待入账占用）；
- 申请金额 ≤ 余额：全额核准，立即生成核准回执与费用冲账待办；
- 申请金额 > 余额 > 0：按余额部分核准，须原申请人「确认减免」后才生成回执与待办；
- 余额 ≤ 0：核准不通过；
- 两个经办并发提交同笔罚息的减免时，核准即占用额度，后核准的一笔只能拿到
  扣减后的余额，从规则上避免两份减免合计超过同笔罚息。
"""
from __future__ import annotations

import datetime as _dt
import re
from typing import Any

import app.store as _store_mod
from app.services.base import BaseModuleService


def _store():
    return _store_mod.store


def _num(value: Any) -> float:
    """把表单里字符串/数字混合的金额统一成两位小数的浮点数。"""
    try:
        return round(float(str(value).replace(",", "").strip()), 2)
    except (TypeError, ValueError):
        return 0.0


class PenaltyReliefService(BaseModuleService):
    MODULE = "penalty_relief"
    ENTITY = "减免申请单"
    OPERATION_TERM = "核准减免"
    LIST_FIELDS = ["关联罚息单", "关联合同", "申请人", "申请金额", "核准金额", "核准回执", "申请日期", "备注说明"]
    REQUIRED_FIELDS = ["关联罚息单", "申请人", "申请金额"]
    STATUS_ORDER = ["待核准", "待申请人确认", "已核准", "已入账", "已驳回"]
    ACTION_RULES = {"核准减免": "已核准", "确认减免": "已核准", "驳回减免": "已驳回"}
    NEGATIVE_ACTIONS = ["驳回减免"]

    # ------------------------------------------------------------------
    # 登记：按尚欠罚息提交减免申请（办理入口）
    # ------------------------------------------------------------------
    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, [f"缺少必填字段：{'、'.join(missing)}"]
        penalty, error = self._resolve_penalty(values.get("关联罚息单"))
        if error:
            return None, [error]
        applied = _num(values.get("申请金额"))
        if applied <= 0:
            return None, ["申请金额必须大于 0"]
        rows = _store().rows(self.MODULE)
        entry: dict[str, Any] = {
            "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
            "关联罚息单": f"罚息单#{penalty['id']}",
            "关联合同": penalty.get("关联合同", ""),
            "申请人": str(values.get("申请人", "")).strip(),
            "申请金额": applied,
            "核准金额": 0,
            "核准回执": "—",
            "申请日期": str(values.get("申请日期") or _dt.date.today().isoformat()),
            "备注说明": str(values.get("备注说明") or "按尚欠罚息申请减免"),
            "status": self.STATUS_ORDER[0],
            "pending": True,
            "abnormal": False,
            "罚息单id": penalty["id"],
        }
        rows.append(entry)
        return entry, []

    def _resolve_penalty(self, raw: Any) -> tuple[dict[str, Any] | None, str]:
        """把「关联罚息单」解析成罚息单记录；支持 5 / #5 / 罚息单#5 三种写法。"""
        text = str(raw or "").strip()
        match = re.fullmatch(r"(?:罚息单\s*#?|#)?(\d+)", text)
        if not match:
            return None, f"关联罚息单「{text}」无法识别，请填写罚息单编号（如 5 或 罚息单#5）"
        penalty = _store().find("overdue_penalty", int(match.group(1)))
        if penalty is None:
            return None, f"关联罚息单 {match.group(1)} 不存在或已归档"
        return penalty, ""

    # ------------------------------------------------------------------
    # 动作：核准 / 确认 / 驳回
    # ------------------------------------------------------------------
    def run_action(
        self, entry_id: int, action: str, operator: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        entry = _store().find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action == "核准减免":
            return self._approve(entry)
        if action == "确认减免":
            return self._confirm(entry, operator)
        if action == "驳回减免":
            return self._reject(entry)
        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

    def _approve(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        if entry.get("status") != "待核准":
            return None, f"减免申请当前状态为「{entry.get('status')}」，不能核准"
        penalty = _store().find("overdue_penalty", int(entry.get("罚息单id", 0)))
        if penalty is None:
            return None, "关联罚息单不存在，无法核准"
        total = _num(penalty.get("罚息金额"))
        held = _num(penalty.get("减免金额"))
        available = round(total - held, 2)
        if available <= 0:
            return None, (
                f"罚息单#{penalty['id']}尚欠罚息{total}元已全部被核准占用，"
                f"可核减余额为0，核准未通过"
            )
        applied = _num(entry.get("申请金额"))
        if applied <= available:
            # 全额核准：立即占用额度、签发回执并生成费用冲账待办
            entry["核准金额"] = applied
            self._occupy(penalty, applied)
            receipt = self._issue_receipt(entry, penalty)
            entry["status"] = "已核准"
            entry["pending"] = True
            from app.services.data_flow import flow_08_relief_approved_to_fee_todo
            flow_08_relief_approved_to_fee_todo(entry["id"])
            return entry, (
                f"已按申请金额全额核准{applied}元（核准前可核减余额{available}元），"
                f"核准回执{receipt}，已生成费用冲账待办"
            )
        # 部分核准：两份减免合计超过同笔罚息时，后核准的一笔只能拿到剩余额度，
        # 且批准金额少于原申请，须原申请人确认后才能按减少后的数额入账
        entry["核准金额"] = available
        self._occupy(penalty, available)
        entry["status"] = "待申请人确认"
        entry["pending"] = True
        return entry, (
            f"申请{applied}元超出尚欠罚息可核减余额，本轮最多可办{available}元；"
            f"已按{available}元部分核准，待原申请人{entry.get('申请人')}确认后生成冲账待办"
        )

    def _confirm(self, entry: dict[str, Any], operator: str | None) -> tuple[dict[str, Any] | None, str]:
        if entry.get("status") != "待申请人确认":
            return None, f"减免申请当前状态为「{entry.get('status')}」，无需确认"
        applicant = str(entry.get("申请人") or "")
        if operator and operator != applicant:
            return None, f"批准金额少于原申请，须由原申请人{applicant}确认，{operator}无权确认"
        penalty = _store().find("overdue_penalty", int(entry.get("罚息单id", 0)))
        if penalty is None:
            return None, "关联罚息单不存在，无法确认"
        receipt = self._issue_receipt(entry, penalty)
        entry["status"] = "已核准"
        entry["pending"] = True
        from app.services.data_flow import flow_08_relief_approved_to_fee_todo
        flow_08_relief_approved_to_fee_todo(entry["id"])
        approved = _num(entry.get("核准金额"))
        return entry, (
            f"原申请人已确认按核准金额{approved}元入账，核准回执{receipt}，已生成费用冲账待办"
        )

    def _reject(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        if entry.get("status") in ("已入账", "已驳回"):
            return None, f"减免申请当前状态为「{entry.get('status')}」，不能驳回"
        # 释放核准占用的额度，避免罚息余额被驳回的申请长期锁住
        approved = _num(entry.get("核准金额"))
        if approved > 0:
            penalty = _store().find("overdue_penalty", int(entry.get("罚息单id", 0)))
            if penalty is not None:
                penalty["减免金额"] = round(_num(penalty.get("减免金额")) - approved, 2)
            entry["核准金额"] = 0
        entry["status"] = "已驳回"
        entry["pending"] = False
        entry["abnormal"] = True
        return entry, "减免申请已驳回，已释放核准占用额度"

    # ------------------------------------------------------------------
    # 额度与回执
    # ------------------------------------------------------------------
    @staticmethod
    def _occupy(penalty: dict[str, Any], amount: float) -> None:
        """核准即占用罚息额度：减免金额累计含待入账部分。"""
        penalty["减免金额"] = round(_num(penalty.get("减免金额")) + amount, 2)

    @staticmethod
    def _issue_receipt(entry: dict[str, Any], penalty: dict[str, Any]) -> str:
        receipt = f"RCPT-{int(penalty['id']):04d}-{int(entry['id']):04d}"
        entry["核准回执"] = receipt
        return receipt

    # ------------------------------------------------------------------
    # 待办视图：申请人下一步能办什么
    # ------------------------------------------------------------------
    def applicant_todos(self, applicant: str) -> list[dict[str, Any]]:
        """申请人视角：部分核准后等待本人确认的减免申请。"""
        return [
            row for row in _store().rows(self.MODULE)
            if row.get("status") == "待申请人确认" and str(row.get("申请人")) == applicant
        ]
