"""端到端演示：同一份提案 PO8 在两个工作站接力，两条审批路线分别落链什么。

运行：python -m multisig_wallet.demo
数据：fixtures/ 下的教学合同（政策、提案、发票、迟到变更、贷项通知）。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

from .canonical import short
from .ledger import Ledger
from .models import AllowOp, PayOp
from .policy import PolicyBook
from .replay import (
    final_verdict,
    replay_member_balances,
    supplier_receipt_replay,
    verify_confirmation_chain,
)
from .signing import KeyStore
from .supplier import SupplierPortal
from .workstation import Workstation

ROOT = Path(__file__).resolve().parent.parent
FX = ROOT / "fixtures"
OUT = ROOT / "outbox"
IN = ROOT / "inbox"
OUT.mkdir(exist_ok=True)
IN.mkdir(exist_ok=True)


def show(title: str, body: object) -> None:
    print(f"\n{'=' * 72}\n{title}\n{'=' * 72}")
    if isinstance(body, str):
        print(body)
    else:
        print(json.dumps(body, ensure_ascii=False, indent=2))


def h2(title: str) -> None:
    print(f"\n── {title} " + "─" * max(0, 66 - len(title)))


def main() -> None:
    book = PolicyBook.from_fixture(FX / "wallet" / "policy.json")
    proposal_data = json.loads((FX / "wallet" / "proposals.json").read_text("utf-8"))
    late = json.loads((FX / "supplier" / "late-orders.json").read_text("utf-8"))

    # 两条路线各用一份独立账本，创始资金相同，便于并排复演
    ledger_sealed = Ledger(funds=dict(book.funds), height=0)
    ledger_scoped = Ledger(funds=dict(book.funds), height=0)

    keys_all = KeyStore.teaching_keystore(["A", "B", "C", "D"])
    keys_a = KeyStore.for_member("A")
    keys_b = KeyStore.for_member("B")
    keys_d = KeyStore.for_member("D")

    # 工作站只持有本成员钥匙；同一路线的两个工作站共享同一条模拟链视图。
    # verify_book 是全员验签簿，只用于核验他人跨站带来的确认。
    ws1 = Workstation("工作站1（发起人/A 钥匙）", "A", book, ledger_sealed,
                      keys_a, verify_book=keys_all)
    ws2 = Workstation("工作站2（B 钥匙/操作员）", "B", book, ledger_sealed,
                      keys_b, verify_book=keys_all)
    ws1s = Workstation("工作站1（范围路线/A 钥匙）", "A", book, ledger_scoped,
                       keys_a, verify_book=keys_all)
    ws2s = Workstation("工作站2（范围路线/B 钥匙）", "B", book, ledger_scoped,
                       keys_b, verify_book=keys_all)

    # ==================================================================
    # 0. 政策与身份预览
    # ==================================================================
    show(
        "0. 政策册（两版并存，按高度生效）与创始资金",
        {
            "versions": [p.snapshot() for p in book.all_versions()],
            "funds": book.funds,
            "identity_preview_A_at_height4": book.preview_identity("A", 4),
            "identity_preview_D_at_height4": book.preview_identity("D", 4),
            "identity_preview_C_at_height6": book.preview_identity("C", 6),
        },
    )

    base_ops = proposal_data["ops"]
    execute_height = proposal_data["ordinary_execute_height"]

    # ==================================================================
    # 1. 路线一：封存整批（第一份批准即封存+冻结，离线交接执行）
    # ==================================================================
    h2("路线一 · 封存整批")
    proposal_sealed = ws1.draft_proposal(
        proposal_data["batch"], base_ops, proposal_data["at"]
    )
    show(
        "1.1 发起人在工作站1起草 PO8，前置条件锁定创始状态摘要",
        {
            "proposal": proposal_sealed.body(),
            "seal": short(proposal_sealed.seal_hash()),
            "preview_balances": ws1.preview_balances(),
        },
    )

    c1 = ws1.sign_sealed(proposal_sealed, height=2)
    show(
        "1.2 A 的第一份批准：封存整批、冻结 pay 预算、锁定 v1",
        {
            "confirmation": c1.record(),
            "route_preview": ws1.preview_route("sealed", "PO8", 2),
            "ledger_after_first_consent": ws1.ledger.money_view(),
        },
    )

    bundle_path = OUT / "PO8-sealed-bundle.json"
    try:
        ws1.handoff("PO8", bundle_path)
    except PermissionError as exc:
        h2(f"1.3 未到齐即导出执行包被拒绝：{exc}")

    # 离线接力：A 把封存草稿放到 outbox；工作站2 从 inbox 接收、验签、建批
    draft_path = ws1.export_draft("PO8", OUT / "PO8-sealed-draft.json")
    inbox_draft = IN / "PO8-sealed-draft.json"
    inbox_draft.write_text(draft_path.read_text(encoding="utf-8"), encoding="utf-8")
    ws2.receive_draft(inbox_draft)
    c2 = ws2.sign_sealed(proposal_sealed, height=3)

    # 到齐后工作站2 导出完整执行包，再由操作员视角独立验包执行
    bundle_path = ws2.handoff("PO8", OUT / "PO8-sealed-bundle.json")
    inbox_bundle = IN / "PO8-sealed-bundle.json"
    inbox_bundle.write_text(bundle_path.read_text(encoding="utf-8"), encoding="utf-8")
    fingerprint_ws1 = ws1.bundle_fingerprint(inbox_draft)
    fingerprint_ws2 = ws2.bundle_fingerprint(inbox_bundle)
    show(
        "1.3 B 在工作站2 验签草稿后批准（权重 1），阈值 3 到齐；完整包跨站搬运",
        {
            "confirmation_B": c2.record(),
            "draft_fingerprint_ws1": short(fingerprint_ws1),
            "bundle_fingerprint_ws2": short(fingerprint_ws2),
            "same_seal_across_stations":
                ws1.sealed.batches["PO8"].seal == ws2.sealed.batches["PO8"].seal,
            "route_preview": ws2.preview_route("sealed", "PO8", 3),
        },
    )

    # 操作员在工作站2 独立验包后执行（高度 4，仍在 v1 期内）
    receipt = ws2.sealed.execute_bundle(inbox_bundle, height=execute_height)
    show(
        "1.4 操作员独立验封/验链/验标签后，在高度 4 原样落链",
        {"receipt": receipt.to_dict(), "ledger": ws2.ledger.money_view()},
    )

    # 批号幂等：再交一次同一离线包，只能拿回原收据
    retry_receipt = ws2.sealed.execute_bundle(inbox_bundle, height=4)
    show(
        "1.5 批号 PO8 独立可重试：重复提交返回原收据，绝不二次落账",
        {"same_receipt": retry_receipt.state_after == receipt.state_after,
         "receipt_count_for_batch": list(ws2.ledger.receipts)},
    )

    # 迟到变更对封存路线无效
    late_allow = AllowOp(
        "repair", "USDx", late["scope_example"]["new_allow"]
    )
    tampered = copy.deepcopy(proposal_sealed)
    object.__setattr__(tampered, "ops", [late_allow])
    try:
        ws2.sealed.confirm(tampered, member="B", height=4)
    except ValueError as exc:
        seal_reject = str(exc)
    show(
        "1.6 柜员迟到的 11 补单撞上封存哈希：整批封存后不得改动",
        {"late_order": late_allow.to_tuple(), "rejected": seal_reject},
    )

    # 前置条件漂移 -> 整批不动账；刷新状态后用同一批号重试成功
    retry_ledger = Ledger(dict(book.funds))
    ws_retry = Workstation("重试工作站(A)", "A", book, retry_ledger,
                           keys_a, verify_book=keys_all)
    prop_retry = ws_retry.draft_proposal("PO-RETRY", [["pay", "ship", "USDx", 1]], 2)
    clean_snapshot = retry_ledger.clone()          # 提案时刻的干净状态
    retry_ledger.apply_batch(
        "NOISE", [PayOp("misc", "USDx", 4)], "v1", "sealed"
    )
    try:
        ws_retry.sign_sealed(prop_retry, height=3)
    except Exception as exc:  # 教学上预期 RetryableError
        drift_note = str(exc)
    # 操作员把链重放到提案预期状态后，用同一批号重试
    retry_ledger.balances = copy.deepcopy(clean_snapshot.balances)
    retry_ledger.allowances = copy.deepcopy(clean_snapshot.allowances)
    retry_ledger.drawn = copy.deepcopy(clean_snapshot.drawn)
    retry_ledger.receipts.pop("NOISE", None)
    retry_receipt = ws_retry.sealed.confirm(prop_retry, "A", 3, first_seal=True)
    show(
        "1.7 批号可独立重试：前置条件漂移时不动账，恢复后同批号首签成功",
        {
            "drift_rejected": drift_note,
            "retried_batch": retry_receipt.batch,
            "state_hash_restored":
                retry_ledger.state_hash() == prop_retry.precondition,
        },
    )

    # ==================================================================
    # 2. 路线二：范围批准（共同区间内可办、越界补单只退提案）
    # ==================================================================
    h2("路线二 · 范围批准")
    proposal_scoped = ws1s.draft_proposal("PO8", base_ops, at_height=2)
    ws1s.sign_scoped(
        batch="PO8", payee="repair", currency="USDx",
        allow_band=tuple(proposal_data["scoped_confirmations"][0]["allow"]),
        height=2,
        also_pay=proposal_data["scoped_confirmations"][0]["also_pay"],
        # 有界替代收款单为空：成员只批准 USDx，异币补单必被退回
        alternatives=(),
    )
    # A 的同意离线交给工作站2，B 再签
    a_consent_file = OUT / "PO8-consent-A.json"
    ws1s.write_json(
        ws1s.scoped.consents["PO8"][0].record(), a_consent_file
    )
    imported = ws2s.scoped.import_consent(ws2s.read_json(a_consent_file))
    ws2s.sign_scoped(
        batch="PO8", payee="repair", currency="USDx",
        allow_band=tuple(proposal_data["scoped_confirmations"][1]["allow"]),
        height=3,
        also_pay=proposal_data["scoped_confirmations"][1]["also_pay"],
        alternatives=(),
    )
    show(
        "2.1 A、B 的范围同意跨站接力（原始区间 A[10,12] B[12,12]）",
        {
            "imported_A_consent_verified": imported.member,
            "preview_before_late_orders": ws2s.preview_route("scoped", "PO8", 3),
        },
    )

    # 柜员签名后送来两项变更，两位成员在自己的工作站把区间换绑为题给新范围
    updated = late["two_replacements"]["updated_both_scopes"]
    ws1s.scoped.rebind_band("A", tuple(updated["A"]), height=4)
    ws2s.scoped.rebind_band("B", tuple(updated["B"]), height=4)
    s11 = AllowOp("repair", "USDx", late["scope_example"]["new_allow"])
    s14 = AllowOp("repair", "USDx", late["two_replacements"]["out_of_range_allow"])
    eurx_alt = AllowOp("repair", "EURx", 12)
    ship_pay = PayOp("ship", "USDx", 2)

    candidates = [
        ("PO8/S11", s11),
        ("PO8/S14", s14),
        ("PO8/ALT-EURx", eurx_alt),
        ("PO8/base-pay", ship_pay),
    ]
    plan = ws2s.scoped.evaluate(proposal_scoped, candidates, height=execute_height)
    show(
        "2.2 执行高度按当前政策与每项批准重核：11 可办、14 越界、异币补单退回",
        plan.explain(),
    )
    assert [op.to_tuple() for op in plan.executable] == [
        ["allow", "repair", "USDx", 11],
        ["pay", "ship", "USDx", 2],
    ]
    assert [r.ref for r in plan.returned] == ["PO8/S14", "PO8/ALT-EURx"]
    scoped_receipt = ws2s.scoped.execute(proposal_scoped, plan)
    show(
        "2.3 可办部分落链；越界补单只退回相应提案，链上没有它们的痕迹",
        {
            "receipt": scoped_receipt.to_dict(),
            "returned_only": [r.to_dict() for r in plan.returned],
            "ledger": ws2s.ledger.money_view(),
        },
    )

    # ==================================================================
    # 3. 中途换成员、改阈值：高度 5 切到 v2 后的独立追查
    # ==================================================================
    h2("政策切换 · v2（高度 5 起：A1/B1/D2，阈值 3，C 除名）")
    while ledger_sealed.height < 6:
        ledger_sealed.tick()
    while ledger_scoped.height < 6:
        ledger_scoped.tick()
    show(
        "3.1 身份预览按版本独立追查：C 在 v2 失权，D 在 v2 获权重 2",
        {
            "C_at_6": book.preview_identity("C", 6),
            "D_at_6": book.preview_identity("D", 6),
            "sealed_route_PO8_locked_policy":
                ws2.sealed.batches["PO8"].locked_policy,
            "note": "已封存批次继续按第一份批准时的 v1 记账，不受 v2 影响",
        },
    )

    # v2 范围批准示例：D(2)+A(1)=3，附余额区间与替代收款单
    proposal_v2 = ws1s.draft_proposal("PO9-EUR", [["pay", "trainer", "EURx", 3]], 6)
    ws1s.sign_scoped(
        batch="PO9-EUR", payee="trainer", currency="EURx",
        allow_band=(0, 0), height=6,
        also_pay=PayOp("trainer", "EURx", 3),
        balance_band=(10, 20),
    )
    wsd_scoped = Workstation("工作站3（v2/D）", "D", book, ledger_scoped,
                             keys_d, verify_book=keys_all)
    wsd_scoped.sign_scoped(
        batch="PO9-EUR", payee="trainer", currency="EURx",
        allow_band=(0, 0), height=6,
        also_pay=PayOp("trainer", "EURx", 3),
        balance_band=(10, 20),
    )
    # D 的同意离线交回工作站1 验签接力
    d_consent = OUT / "PO9-consent-D.json"
    wsd_scoped.write_json(
        wsd_scoped.scoped.consents["PO9-EUR"][0].record(), d_consent
    )
    ws1s.scoped.import_consent(ws1s.read_json(d_consent))
    plan_v2 = ws1s.scoped.evaluate(
        proposal_v2,
        [("PO9-EUR/pay", PayOp("trainer", "EURx", 3))],
        height=7,
    )
    receipt_v2 = ws1s.scoped.execute(proposal_v2, plan_v2)
    show(
        "3.2 v2 下的范围批准：D(2)+A(1) 到齐阈值 3，余额区间复演通过后落链",
        {"plan": plan_v2.explain(), "receipt": receipt_v2.to_dict()},
    )

    # ==================================================================
    # 4. 供应方门户：只认实际落链授权，按发票/贷项/分次上限提款
    # ==================================================================
    h2("供应方 repair · 发票、贷项与分次提款")

    def run_supplier(ledger: Ledger, label: str) -> SupplierPortal:
        portal = SupplierPortal("repair", ledger)
        portal.load_invoices(FX / "supplier" / "invoices.csv")
        portal.load_credit(FX / "supplier" / "credit.json")
        h2(f"供应方场景（{label}）")
        show(
            "4.1 供应方只读到链上实际授权（提案意向不可见）",
            portal.onchain_authorization("USDx"),
        )
        attempts = [
            ("I1", 3, "P1"),   # 在上限内
            ("I1", 1, "P2"),   # I1 净应付 4，收齐
            ("I2", 3, "P3"),   # I2 净应付 3（毛 6 - 贷项 3），收齐
            ("I2", 4, "P4"),   # 超 I2 净应付（已收齐），拒
            ("I2", 3, "P5"),   # 已收齐再提，拒
            ("I1", 5, "P6"),   # 超分次提款上限 3，拒
        ]
        rows = []
        for inv_id, amount, ref in attempts:
            rows.append(portal.draw(inv_id, amount, ref).row())
        show("4.2 分次提款（含被拒尝试，链上只留下成功的 pull）", rows)
        return portal

    portal_sealed = run_supplier(ledger_sealed, "封存路线账本：授权 12")
    portal_scoped = run_supplier(ledger_scoped, "范围路线账本：授权 11")
    # 缩量改单前的净应付快照（题面口径：4 + (6-3) = 7）
    net_before_amendment = {
        "sealed": portal_sealed.total_net_payable("USDx"),
        "scoped": portal_scoped.total_net_payable("USDx"),
    }

    # 两种补单核法（先只核异币补单；缩量改单放到复算断言之后，避免污染净应付）
    currency_check = portal_sealed.review_replacement("I1", "EURx", same_total=4)
    show(
        "4.3 补单核法之一：总价未变但币种不同的补单，供应方拒收",
        {"currency_change": currency_check},
    )

    # ==================================================================
    # 5. v2 封存批次：撤销剩余额度（D 2 + B 1 = 3）
    # ==================================================================
    h2("v2 封存批次 · 撤销剩余额度")
    # 封存路线账本：D 的工作站临时切到该账本视图（同一教学钥匙）
    wsd_on_sealed = Workstation(
        "工作站3（v2/D · 封存账本视图）", "D", book, ledger_sealed,
        keys_d, verify_book=keys_all,
    )
    for ledger, d_owner, b_owner, tag in (
        (ledger_sealed, wsd_on_sealed, ws2, "REV-S"),
        (ledger_scoped, wsd_scoped, ws2s, "REV-R"),
    ):
        prop = d_owner.draft_proposal(
            tag, [["revoke", "repair", "USDx"]], at_height=7
        )
        d_owner.sign_sealed(prop, height=7)                 # D 权重 2，首签封存
        draft = d_owner.export_draft(tag, OUT / f"{tag}-draft.json")
        inbox = IN / f"{tag}-draft.json"
        inbox.write_text(draft.read_text(encoding="utf-8"), encoding="utf-8")
        b_owner.receive_draft(inbox)                        # B 站验签接批
        b_owner.sealed.confirm(prop, member="B", height=7)  # B 权重 1，到齐 3
        rec = b_owner.sealed.execute_local(tag, height=8)
        show(
            f"5.x 撤销批次 {tag}（D2+B1=3，v2 阈值到齐，跨站草稿接力）",
            {"receipt": rec.to_dict(), "ledger": ledger.money_view()},
        )

    # ==================================================================
    # 6. 独立复演：成员余额、确认链、供应方到款
    # ==================================================================
    h2("独立复演与追查")
    replay_sealed = replay_member_balances(book.funds, ledger_sealed.log)
    replay_scoped = replay_member_balances(book.funds, ledger_scoped.log)
    bundle = json.loads(inbox_bundle.read_text(encoding="utf-8"))
    chain_audit = verify_confirmation_chain(bundle["confirmations"], book, keys_all)
    show(
        "6.1 成员从提案+事件日志复演余额（封存路线，首尾状态摘要）",
        {
            "first": replay_sealed[0],
            "last": replay_sealed[-1],
            "matches_live_hash":
                replay_sealed[-1]["state_hash"] == ledger_sealed.state_hash(),
        },
    )
    show("6.2 PO8 确认链独立追查（prev_hash 链 + HMAC 标签）", chain_audit)
    show(
        "6.3 供应方从发票与真实提款复算到款（封存路线）",
        supplier_receipt_replay(portal_sealed, "USDx"),
    )
    show(
        "6.4 供应方从发票与真实提款复算到款（范围路线）",
        supplier_receipt_replay(portal_scoped, "USDx"),
    )
    shrink = portal_sealed.reduce_received("I2", new_received=1)
    show(
        "6.5 补单核法之二：同一授权上仅缩小一笔货实收数量（I2: 2→1）",
        {
            "amendment": shrink,
            "recomputed_net_payable":
                portal_sealed.total_net_payable("USDx"),
            "cash_unchanged":
                portal_sealed.reconciliation("USDx")["total_cash_received"],
            "note": "缩量只改净应付口径，已落链提款与授权上限均不动",
        },
    )

    # ==================================================================
    # 7. 最终裁决
    # ==================================================================
    verdict = final_verdict(
        ledgers={"sealed_ledger": ledger_sealed, "scoped_ledger": ledger_scoped},
        plans={"scoped_ledger": plan, "sealed_ledger": None},
        bundles={"sealed_ledger": fingerprint_ws1},
    )
    show("7. 最终裁决：两份账本各自实际落链的操作组与执行后余额", verdict)

    # ==================================================================
    # 断言：把题面所有硬要求钉死
    # ==================================================================
    _assertions(
        ledger_sealed, ledger_scoped, plan, chain_audit,
        portal_sealed, portal_scoped, receipt, scoped_receipt,
        replay_sealed, replay_scoped, net_before_amendment,
    )
    print("\n全部断言通过 ✔")


def _assertions(
    ledger_sealed, ledger_scoped, plan, chain_audit,
    portal_sealed, portal_scoped, receipt, scoped_receipt,
    replay_sealed, replay_scoped, net_before_amendment,
):
    # 封存路线：原始两笔原样落链
    assert receipt.ops == [
        ["allow", "repair", "USDx", 12],
        ["pay", "ship", "USDx", 2],
    ]
    assert receipt.source == "sealed" and receipt.policy == "v1"
    # 范围路线：11 补单 + ship 付款落链，14 与 EURx 只退回
    assert scoped_receipt.ops == [
        ["allow", "repair", "USDx", 11],
        ["pay", "ship", "USDx", 2],
    ]
    assert scoped_receipt.source == "scoped" and scoped_receipt.policy == "v1"
    returned_refs = {r.ref for r in plan.returned}
    assert returned_refs == {"PO8/S14", "PO8/ALT-EURx"}
    # 确认链完整
    assert chain_audit["all_intact"]
    # 供应方净应付（缩量前口径）：4 + (6-3) = 7
    assert net_before_amendment == {"sealed": 7, "scoped": 7}
    # 真实到款 7，且都没有超链上授权
    assert portal_sealed.reconciliation("USDx")["total_cash_received"] == 7
    assert portal_scoped.reconciliation("USDx")["total_cash_received"] == 7
    # 缩量改单后 I2 毛额 3、退货贷项 3 恰好占住保留名额，净应付 0；
    # I1 净应付 4；总净应付 7→4，已落链现金 7 不动（3 元在途，待折返抵下笔）
    assert portal_sealed.total_net_payable("USDx") == 4
    assert portal_sealed.reconciliation("USDx")["total_cash_received"] == 7
    assert portal_sealed.credits[0].reversed_amount == 0
    assert ledger_sealed.remaining_allowance("repair", "USDx") == 0
    assert ledger_scoped.remaining_allowance("repair", "USDx") == 0
    # 撤销后授权上限贴齐已提款
    assert ledger_sealed.allowance("repair", "USDx") == 7
    assert ledger_scoped.allowance("repair", "USDx") == 7
    # 冻结预算已全部释放
    assert ledger_sealed.frozen == {} and ledger_scoped.frozen == {}
    # 复演摘要与实时账本一致
    assert replay_sealed[-1]["state_hash"] == ledger_sealed.state_hash()
    assert replay_scoped[-1]["state_hash"] == ledger_scoped.state_hash()
    # 最终余额：USDx 两账本均为 20-2(ship)-7(提款)=11；
    # EURx 仅范围路线账本执行了 PO9-EUR 的 3 元付款 -> 17，封存账本仍为 20
    assert ledger_sealed.balances == {"USDx": 11, "EURx": 20}
    assert ledger_scoped.balances == {"USDx": 11, "EURx": 17}
    # 同价异币补单被拒
    assert portal_sealed.amendments[0]["accepted"] is False
    assert portal_sealed.amendments[1]["accepted"] is True


if __name__ == "__main__":
    main()
