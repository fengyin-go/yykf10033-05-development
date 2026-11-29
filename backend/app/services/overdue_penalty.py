"""罚息管理领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

罚息单的减免口径由罚息减免(penalty_relief)与费用管理(fee_mgmt)联动维护：
- 减免金额：累计已核准减免（含待入账占用），核准即占用额度；
- 已入账减免：费用冲账已入账累计，冲账成功后回写；
- 可核减余额 = 罚息金额 − 减免金额，下一笔减免按扣减后的余额办理。
"""
from __future__ import annotations

from app.services.base import BaseModuleService


class OverduePenaltyService(BaseModuleService):
    MODULE = "overdue_penalty"
    ENTITY = "罚息单"
    OPERATION_TERM = "审批减免"
    LIST_FIELDS = ["关联合同", "逾期本金", "罚息天数", "罚息利率", "罚息金额", "计算日期", "减免金额", "已入账减免", "备注说明"]
    REQUIRED_FIELDS = ["关联合同", "逾期本金", "罚息天数"]
    STATUS_ORDER = ["草稿", "待审批", "已执行", "已减免"]
    ACTION_RULES = {"审批减免": "已执行", "退回重算": "草稿", "执行罚息": "已减免"}
    NEGATIVE_ACTIONS = []
