"""罚息减免与费用冲账联动测试：按尚欠罚息核准减免、费用经办冲账入账。

场景覆盖：
1. 一笔合同还欠 80 元罚息，两个经办交叉提交 50 元和 40 元两份减免；
2. 核准处理两份减免超过同笔罚息的冲突，并说明第二笔可办金额（30 元）；
3. 已入账减免 + 本轮确认不得超过 80 元罚息；
4. 批准金额少于原申请时，须原申请人确认后才能按减少后的数额入账；
5. 同一核准回执在费用管理重复提交，只保留同一笔冲账记录；
6. 核准后生成冲账待办，费用待办同步采用核准金额；
7. 冲账成功回写罚息审批原件，下一笔减免用扣减后的余额；
8. 对称交叉：先核准 40 元再核准 50 元时，第二笔可办 40 元。
"""
from __future__ import annotations

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import importlib
import app.seed as seed_mod
import app.store as store_mod


def _reload_store():
    importlib.reload(seed_mod)
    importlib.reload(store_mod)
    from app.store import store
    return store


def _new_penalty_80(penalty_svc):
    """登记一笔尚欠 80 元罚息的罚息单。"""
    entry, missing = penalty_svc.create_entry({
        "关联合同": "CONT-0080",
        "逾期本金": "4000",
        "罚息天数": "30",
        "罚息利率": "18.25%",
        "罚息金额": 80.0,
        "计算日期": "2026-11-29",
        "减免金额": 0,
        "已入账减免": 0,
        "备注说明": "测试：尚欠80元罚息",
    })
    assert entry is not None, f"罚息单登记失败: {missing}"
    return entry


def _run_tests():
    results = {"pass": 0, "fail": 0, "errors": []}

    def check(condition, msg):
        if condition:
            results["pass"] += 1
        else:
            results["fail"] += 1
            results["errors"].append(msg)
            print(f"  FAIL: {msg}")

    from app.services import service_for

    # ---------- 1. 交叉提交：50 元和 40 元两份减免申请 ----------
    print("=== Test 1: 两个经办交叉提交 50/40 减免申请 ===")
    store = _reload_store()
    penalty_svc = service_for("overdue_penalty")
    relief_svc = service_for("penalty_relief")
    fee_svc = service_for("fee_mgmt")

    penalty = _new_penalty_80(penalty_svc)
    pid = penalty["id"]

    r1, miss1 = relief_svc.create_entry({"关联罚息单": str(pid), "申请人": "经办A", "申请金额": 50.0})
    r2, miss2 = relief_svc.create_entry({"关联罚息单": f"罚息单#{pid}", "申请人": "经办B", "申请金额": 40.0})
    check(r1 is not None and r2 is not None, f"Test1: 两份减免申请应登记成功 ({miss1} {miss2})")
    check(r1["status"] == "待核准" and r2["status"] == "待核准", "Test1: 两份申请初始状态应为待核准")
    check(r1["关联合同"] == "CONT-0080", "Test1: 申请应自动带出关联合同")

    # ---------- 2. 核准第一笔 50 元：全额核准并生成费用待办 ----------
    print("=== Test 2: 核准第一笔 50 元，生成冲账待办 ===")
    fee_before = len(store.rows("fee_mgmt"))
    e1, m1 = relief_svc.run_action(r1["id"], "核准减免")
    check(e1 is not None and e1["status"] == "已核准", f"Test2: 第一笔应全额核准 (msg={m1})")
    check(e1["核准金额"] == 50.0, f"Test2: 核准金额应为50 (got {e1['核准金额']})")
    check(e1["核准回执"].startswith("RCPT-"), f"Test2: 应签发核准回执 (got {e1['核准回执']})")
    check(penalty["减免金额"] == 50.0, f"Test2: 罚息单核准占用应为50 (got {penalty['减免金额']})")
    fee_rows = store.rows("fee_mgmt")
    check(len(fee_rows) == fee_before + 1, "Test2: 核准后应生成一条费用冲账待办")
    todo50 = fee_rows[-1]
    check(todo50["status"] == "待冲账", f"Test2: 待办状态应为待冲账 (got {todo50['status']})")
    check(todo50["费用金额"] == 50.0, f"Test2: 费用待办应同步核准金额50 (got {todo50['费用金额']})")
    check(todo50["核准回执"] == e1["核准回执"], "Test2: 待办应携带核准回执")

    # ---------- 3. 核准第二笔 40 元：冲突，可办 30 元，待申请人确认 ----------
    print("=== Test 3: 核准第二笔 40 元，冲突按余额 30 元部分核准 ===")
    fee_before = len(store.rows("fee_mgmt"))
    e2, m2 = relief_svc.run_action(r2["id"], "核准减免")
    check(e2 is not None and e2["status"] == "待申请人确认", f"Test3: 第二笔应部分核准待确认 (msg={m2})")
    check(e2["核准金额"] == 30.0, f"Test3: 第二笔可办金额应为30 (got {e2['核准金额']})")
    check("可办30" in m2.replace(" ", ""), f"Test3: 消息应说明第二笔可办30元 (msg={m2})")
    check(penalty["减免金额"] == 80.0, f"Test3: 两笔核准占用应封顶80 (got {penalty['减免金额']})")
    check(len(store.rows("fee_mgmt")) == fee_before, "Test3: 未确认前不应生成费用待办")

    # ---------- 4. 各自下一步：申请人有待确认，费用经办有待冲账 ----------
    print("=== Test 4: 申请人和费用经办各自下一步能办什么 ===")
    todos_b = relief_svc.applicant_todos("经办B")
    todos_a = relief_svc.applicant_todos("经办A")
    check(len(todos_b) == 1 and todos_b[0]["id"] == r2["id"], "Test4: 经办B 下一步应确认 30 元部分核准")
    check(len(todos_a) == 0, "Test4: 经办A 的申请已全额核准，无待确认事项")
    fee_todos = fee_svc.offset_todos()
    check(len(fee_todos) == 1 and fee_todos[0]["费用金额"] == 50.0,
          f"Test4: 费用经办下一步应冲账 50 元待办 (got {[(t['id'], t['费用金额']) for t in fee_todos]})")

    # ---------- 5. 部分核准须原申请人确认 ----------
    print("=== Test 5: 非原申请人确认被拒，原申请人确认后生成待办 ===")
    bad, mbad = relief_svc.run_action(r2["id"], "确认减免", operator="经办A")
    check(bad is None and "经办B" in mbad, f"Test5: 非原申请人确认应被拒 (msg={mbad})")
    fee_before = len(store.rows("fee_mgmt"))
    e2c, m2c = relief_svc.run_action(r2["id"], "确认减免", operator="经办B")
    check(e2c is not None and e2c["status"] == "已核准", f"Test5: 原申请人确认应成功 (msg={m2c})")
    check(e2c["核准回执"].startswith("RCPT-"), "Test5: 确认后应签发核准回执")
    fee_rows = store.rows("fee_mgmt")
    check(len(fee_rows) == fee_before + 1, "Test5: 确认后应生成 30 元费用待办")
    todo30 = fee_rows[-1]
    check(todo30["费用金额"] == 30.0 and todo30["status"] == "待冲账",
          f"Test5: 费用待办应同步核准金额30 (got {todo30['费用金额']})")

    # ---------- 6. 费用经办冲账 50 元：回写罚息审批原件 ----------
    print("=== Test 6: 冲账 50 元成功并回写罚息单 ===")
    f1, mf1 = fee_svc.run_action(todo50["id"], "冲账入账")
    check(f1 is not None and f1["status"] == "已冲账", f"Test6: 50 元冲账应成功 (msg={mf1})")
    check(penalty["已入账减免"] == 50.0, f"Test6: 罚息单已入账减免应为50 (got {penalty['已入账减免']})")
    check(r1["status"] == "已入账", f"Test6: 减免申请应回到已入账 (got {r1['status']})")
    check(penalty["status"] != "已减免", "Test6: 尚有30元未冲减，罚息单不应结清")

    # ---------- 7. 同一 50 元回执重复提交：只留一笔冲账 ----------
    print("=== Test 7: 已核准的 50 元回执提交两次，余额只减少 50 ===")
    receipt50 = todo50["核准回执"]
    f1b, mf1b = fee_svc.run_action(todo50["id"], "冲账入账")
    check(f1b is not None, f"Test7: 重复提交应幂等返回原记录 (msg={mf1b})")
    check("重复" in mf1b, f"Test7: 重复提交应提示已冲账 (msg={mf1b})")
    check(penalty["已入账减免"] == 50.0,
          f"Test7: 余额只应减少一次50 (got {penalty['已入账减免']})")
    posted_rows = [r for r in store.rows("fee_mgmt")
                   if r.get("核准回执") == receipt50 and r.get("status") == "已冲账"]
    check(len(posted_rows) == 1, f"Test7: 同一回执只应留下一笔冲账记录 (got {len(posted_rows)})")

    # ---------- 8. 冲账 30 元：已入账合计 80，罚息单结清 ----------
    print("=== Test 8: 冲账 30 元后已入账减免合计 80 ===")
    f2, mf2 = fee_svc.run_action(todo30["id"], "冲账入账")
    check(f2 is not None and f2["status"] == "已冲账", f"Test8: 30 元冲账应成功 (msg={mf2})")
    check(penalty["已入账减免"] == 80.0, f"Test8: 已入账减免应合计80 (got {penalty['已入账减免']})")
    check(penalty["status"] == "已减免", f"Test8: 罚息单应结清为已减免 (got {penalty['status']})")
    check(r2["status"] == "已入账", f"Test8: 第二笔申请应回到已入账 (got {r2['status']})")

    # ---------- 9. 余额用尽：下一笔减免按扣减后的余额办理 ----------
    print("=== Test 9: 余额用尽后新减免核准不通过 ===")
    r3, _ = relief_svc.create_entry({"关联罚息单": str(pid), "申请人": "经办A", "申请金额": 10.0})
    e3, m3 = relief_svc.run_action(r3["id"], "核准减免")
    check(e3 is None and "余额为0" in m3.replace(" ", ""), f"Test9: 余额为0应核准失败 (msg={m3})")

    # ---------- 10. 入账上限：已入账 + 本轮不得超过 80 元罚息 ----------
    print("=== Test 10: 已入账减免与本轮入账相加不得超过罚息 ===")
    store10 = _reload_store()
    penalty_svc = service_for("overdue_penalty")
    relief_svc = service_for("penalty_relief")
    fee_svc = service_for("fee_mgmt")
    p10 = _new_penalty_80(penalty_svc)
    p10["已入账减免"] = 80.0  # 已全额入账
    p10["减免金额"] = 50.0    # 历史核准占用口径不影响入账校验
    r10, _ = relief_svc.create_entry({"关联罚息单": str(p10["id"]), "申请人": "经办C", "申请金额": 20.0})
    # 手工放行一笔待办，验证入账环节的剩余款判定兜底
    r10["核准金额"] = 20.0
    r10["核准回执"] = "RCPT-T10-0001"
    r10["status"] = "已核准"
    fee10 = {
        "id": max(r["id"] for r in store10.rows("fee_mgmt")) + 1,
        "status": "待冲账", "pending": True, "abnormal": False,
        "关联合同": "CONT-0080", "费用类型": "罚息减免冲账", "费用金额": 20.0,
        "收费日期": "2026-11-29", "收费方式": "减免冲账", "经办人员": "费用经办",
        "是否开票": "无需开票", "备注说明": "测试超额入账",
        "核准回执": "RCPT-T10-0001", "关联罚息单id": p10["id"], "减免申请id": r10["id"],
    }
    store10.rows("fee_mgmt").append(fee10)
    f10, mf10 = fee_svc.run_action(fee10["id"], "冲账入账")
    check(f10 is None and "将超过罚息" in mf10, f"Test10: 已入账80+本轮20 应被拒 (msg={mf10})")
    check(p10["已入账减免"] == 80.0, "Test10: 拒绝后已入账减免不应变化")

    # ---------- 11. 限额：冲账金额不得超过核准金额 ----------
    print("=== Test 11: 冲账金额超出核准限额被拒 ===")
    store11 = _reload_store()
    penalty_svc = service_for("overdue_penalty")
    relief_svc = service_for("penalty_relief")
    fee_svc = service_for("fee_mgmt")
    p11 = _new_penalty_80(penalty_svc)
    r11, _ = relief_svc.create_entry({"关联罚息单": str(p11["id"]), "申请人": "经办D", "申请金额": 50.0})
    relief_svc.run_action(r11["id"], "核准减免")
    todo11 = fee_svc.offset_todos()[-1]
    todo11["费用金额"] = 60.0  # 待办金额被改大，超出核准限额50
    f11, mf11 = fee_svc.run_action(todo11["id"], "冲账入账")
    check(f11 is None and "超出核准限额" in mf11, f"Test11: 超限冲账应被拒 (msg={mf11})")
    check(p11["已入账减免"] == 0, "Test11: 拒绝后已入账减免不应变化")

    # ---------- 12. 对称交叉：先核准 40 再核准 50，第二笔可办 40 ----------
    print("=== Test 12: 对称交叉提交，先核准40后核准50 ===")
    store12 = _reload_store()
    penalty_svc = service_for("overdue_penalty")
    relief_svc = service_for("penalty_relief")
    p12 = _new_penalty_80(penalty_svc)
    ra, _ = relief_svc.create_entry({"关联罚息单": str(p12["id"]), "申请人": "经办A", "申请金额": 50.0})
    rb, _ = relief_svc.create_entry({"关联罚息单": str(p12["id"]), "申请人": "经办B", "申请金额": 40.0})
    eb, mb = relief_svc.run_action(rb["id"], "核准减免")
    check(eb is not None and eb["核准金额"] == 40.0 and eb["status"] == "已核准",
          f"Test12: 先核准的40应全额通过 (msg={mb})")
    ea, ma = relief_svc.run_action(ra["id"], "核准减免")
    check(ea is not None and ea["核准金额"] == 40.0 and ea["status"] == "待申请人确认",
          f"Test12: 后核准的50应部分核准40 (msg={ma})")
    check("可办40" in ma.replace(" ", ""), f"Test12: 消息应说明第二笔可办40元 (msg={ma})")

    # ---------- 汇总 ----------
    print(f"\n{'='*50}")
    print(f"罚息减免联动测试结果: {results['pass']} 通过, {results['fail']} 失败")
    if results["errors"]:
        for e in results["errors"]:
            print(f"  - {e}")
    return results


if __name__ == "__main__":
    results = _run_tests()
    if results["fail"]:
        sys.exit(1)
    else:
        print("所有罚息减免联动测试通过！")
        sys.exit(0)
