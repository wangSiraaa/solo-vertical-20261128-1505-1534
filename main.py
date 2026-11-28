"""离线教学汇总链批次争议台 · 端到端演示。

用法：python3 main.py
依次跑通：
  1. 虚拟机重放与承诺核对（对齐 fixtures 里的 SHA-256）；
  2. 即时柜全量托管：存储款门槛、源带离线当场核对具名一步；
  3. 节约柜承诺托管：三次询问内二分锁定分歧、锁定短段重算、返件时限与待办；
  4. 两柜在资料齐备时交同一份正常裁决，侧支 Z 不被顺手作废；
  5. 计算市场按裁决逐段结算（公共前缀 / 错误父态重做 / 侧支自费）；
  6. 换中间账户验证归属；移动接力开始位置，看费用实际判给谁。
"""

from __future__ import annotations

import json
import os

from rollup import adjudicator, executor, market, side_branch, storage, vm

ROOT = os.path.dirname(os.path.abspath(__file__))
FX = os.path.join(ROOT, "fixtures", "rollup")
MK = os.path.join(ROOT, "fixtures", "market")


def load_json(path: str):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def banner(title: str) -> None:
    print("\n" + "=" * 72)
    print(title)
    print("=" * 72)


def main() -> None:
    tape = load_json(os.path.join(FX, "tape.json"))
    claims_doc = load_json(os.path.join(FX, "claims.json"))
    parents = load_json(os.path.join(FX, "parent_receipts.json"))
    orders = load_json(os.path.join(MK, "dispute_orders.json"))
    order = claims_doc["order"]

    genesis = tape["accounts"]
    program = tape["program"]
    canonical = vm.canonical_states(genesis, program)

    banner("1. 虚拟机重放与承诺核对")
    print("规范逐步状态：")
    for step, state in enumerate(canonical, start=1):
        print(f"  step {step}: {vm.serialize_state(state, order)}")
    eco_x = load_json(os.path.join(FX, "economy", "X.json"))
    eco_y = load_json(os.path.join(FX, "economy", "Y.json"))
    for step, commitment in zip(eco_x["steps"], eco_x["commitments"]):
        actual = vm.state_commitment(canonical[step - 1], order)
        print(f"  X 第 {step} 步承诺核对: {'通过' if actual == commitment else '不符'}")
    y_step2 = vm.state_from_vector(claims_doc["Y"][1], order)
    print(
        "  Y 第 2 步承诺核对:",
        "通过" if vm.state_commitment(y_step2, order) == eco_y["commitments"][0] else "不符",
    )

    submissions = executor.load_claims(
        os.path.join(FX, "claims.json"), parents, tape
    )

    banner("2. 即时柜：全量托管与源带离线当场核对")
    basis = orders["basis"]
    immediate = storage.ImmediateCounter(balance_cell_fee=basis["balance_cell_fee"])
    needed = immediate.required_credit(basis["accounts"], basis["steps"])
    print(f"全量托管需要 {basis['accounts']} 账户 x {basis['steps']} 步 = {needed} 个存储单元")
    for name in ("X", "Y"):
        immediate.admit(submissions[name], program, orders["immediate"]["storage_credit"])
        print(f"  {name} 的全量历史已签存（存储款 {orders['immediate']['storage_credit']}）")
    try:
        immediate.admit(submissions["X"], program, needed - 1)
    except storage.StorageCreditTooLow as exc:
        print(f"  低费托管单被拒: {exc}")
    question_step = 2
    print(f"源带已离线，问题：{orders['immediate']['question']}")
    for name in ("X", "Y"):
        history = immediate.hosted[name]
        ok = history.verify_named_step(question_step)
        answer = history.named_step(question_step)
        verdict_word = "当场核对通过" if ok else "当场核对失败：无法由签存前态与指令片头产生"
        print(f"  {name} 签存的第 {question_step} 步: {vm.serialize_state(answer, order)}（{verdict_word}）")

    banner("3. 节约柜：承诺托管、三次询问与短段重算")
    economy = storage.EconomyCounter(
        midpoints=basis["midpoints"],
        commitment_fee=basis["commitment_fee"],
        max_steps_replay=orders["economy"]["max_steps_replay_after_lookup"],
    )
    print(f"承诺托管需要 {economy.required_credit()} 个存储单元（中点 {basis['midpoints']}）")
    for name in ("X", "Y"):
        economy.admit(submissions[name], orders["economy"]["storage_credit"])
        print(f"  {name} 仅封存中点与批尾承诺（主档不含完整历史）")
    clock = storage.Clock(query_budget=orders["economy"]["query_budget"])
    verdict_economy, inquiry = adjudicator.adjudicate_economy(
        "B42", submissions, genesis, program, economy, clock, tape_available=True
    )
    for idx, answer in enumerate(inquiry.answers, start=1):
        print(
            f"  第 {idx} 次询问 -> step {answer.step}，"
            f"返件时限内={answer.on_time}，承诺一致={answer.matching}"
        )
    print(f"  共询问 {inquiry.queries_used} 次（上限 {orders['economy']['query_budget']}），待办={inquiry.backlogged}")

    banner("4. 两柜同一份裁决，侧支 Z 不被顺手作废")
    verdict = adjudicator.adjudicate(
        "B42", submissions, genesis, program, sibling_branches=["Z"], mode="immediate"
    )
    print(verdict.summary())
    print("  " + verdict.witness.explain(order))
    same_verdict = (
        verdict_economy is not None
        and verdict_economy.divergence_step == verdict.divergence_step
        and verdict_economy.honest == verdict.honest
        and verdict_economy.faulty == verdict.faulty
        and verdict_economy.tail_equal == verdict.tail_equal
    )
    print(f"  两柜裁决一致: {same_verdict}")
    branches = side_branch.load_side_branch(os.path.join(FX, "parent_receipts.json"))
    z = branches["Z"]
    print(
        f"  侧支 Z 从父状态 {z.parent}（{vm.serialize_state(z.parent_state, order)}）"
        f"出发，独立重放确认={z.verify()}，不属本裁决范围"
    )

    # 窗外缺料且无原件：申诉转待办而不是误判。
    clock_missing = storage.Clock(query_budget=orders["economy"]["query_budget"])
    none_verdict, missing_inquiry = adjudicator.adjudicate_economy(
        "B42", submissions, genesis, program,
        storage.EconomyCounter(basis["midpoints"], basis["commitment_fee"],
                               orders["economy"]["max_steps_replay_after_lookup"],
                               accepted_program=program),
        clock_missing, tape_available=False,
    )
    print(f"  原带消失且无原件: 裁决={none_verdict}，待办原因='{missing_inquiry.reason}'")

    # 窗外但申请者带来锁定段（step 1..2）的指令原件：以吻合中点为基底离线重放。
    clock_originals = storage.Clock(query_budget=orders["economy"]["query_budget"])
    originals = {step: program[step - 1] for step in (1, 2)}
    offline_verdict, offline_inquiry = adjudicator.adjudicate_economy(
        "B42", submissions, genesis, program,
        storage.EconomyCounter(basis["midpoints"], basis["commitment_fee"],
                               orders["economy"]["max_steps_replay_after_lookup"],
                               accepted_program=program),
        clock_originals, tape_available=False, step_originals=originals,
    )
    print(
        f"  原带消失但带齐 step1..2 原件: 模式={offline_verdict.mode}，"
        f"最早分歧 step{offline_verdict.divergence_step}，"
        f"诚实方={offline_verdict.honest}，离线确认步={offline_verdict.confirmed_steps}"
    )
    print("  " + offline_verdict.witness.explain(order))

    banner("5. 计算市场逐段结算（拿到裁决后才拆报价与接力合同）")
    jobs = market.load_jobs(os.path.join(MK, "jobs.csv"))
    settlement = market.settle(
        jobs,
        submissions,
        verdict,
        branch_confirmed={"Z": z.confirmed_steps()},
        branch_fees={"Z": z.fees()},
    )
    print(f"{'承包人':<6}{'申报':<5}{'步':<4}{'归属':<14}{'工作量':<7}{'单价':<6}{'金额':<6}说明")
    for row in settlement.as_rows():
        print(
            f"{row['provider']:<7}{row['claim']:<6}{row['step']:<5}{row['category']:<15}"
            f"{row['work_units']:<8}{row['unit_price']:<7}{row['amount']:<7}{row['note']}"
        )
    print(f"  客户实付总额: {settlement.paid_by_customer}")
    print(f"  未确认段预付款退回: {settlement.prepaid_unconfirmed_refund}")
    print(f"  承包人自担重做工作量价值: {settlement.redo_borne_by_contractor}")
    print(f"  各承包人到账: {settlement.totals_by_provider()}")

    banner("6a. 最终总余额相同但换一个中间账户：归属验证")
    swapped = json.loads(json.dumps(tape))
    # 把第 2 步 half 的入账账户从 r 换成 q，重排后总余额不变，中间路径不同。
    swapped["program"][1] = ["half", "p", "q"]
    swapped_canonical = vm.canonical_states(swapped["accounts"], swapped["program"])
    total_original = sum(canonical[-1].values())
    total_swapped = sum(swapped_canonical[-1].values())
    print(
        f"  原链批尾 {vm.serialize_state(canonical[-1], order)} 合计 {total_original}；"
        f"换账户后批尾 {vm.serialize_state(swapped_canonical[-1], order)} 合计 {total_swapped}"
    )
    swapped_subs = {
        name: executor.submission_from_claims(
            name, "root", "tape.json", order,
            [vm.vector(state, order) for state in swapped_canonical],
            tape["valid_fees"],
        )
        for name in ("X", "Y")
    }
    # Y 仍在第 2 步记错账户（把折半的两个单位记到 r 而非新指令的 q），制造同样位置的分歧。
    swapped_subs["Y"].checkpoints[2] = vm.state_from_vector([3, 3, 2], order)
    swapped_subs["Y"].checkpoints[3] = vm.state_from_vector([3, 4, 2], order)
    swapped_verdict = adjudicator.adjudicate(
        "B42'", swapped_subs, swapped["accounts"], swapped["program"], sibling_branches=["Z"]
    )
    print("  " + swapped_verdict.summary())
    print("  " + swapped_verdict.witness.explain(order))
    swapped_settlement = market.settle(jobs, swapped_subs, swapped_verdict)
    print(f"  换账户后各承包人到账: {swapped_settlement.totals_by_provider()}")
    print(
        f"  原链争议批客户实付 {settlement.paid_by_customer - 8}（不含侧支 Z 的 8）；"
        f"换账户后争议批实付 {swapped_settlement.paid_by_customer}，金额相同，"
        f"费用仍归诚实方 {swapped_verdict.honest}"
    )

    banner("6b. 恢复同一裁决，只移动接力开始位置")
    shifted_jobs = [
        market.Job("N", "X", 1, 1, 2),
        market.Job("S", "X", 2, 4, 3),   # 接力点从 step 3 前移到 step 2
        market.Job("R", "Y", 2, 4, 2),
        market.Job("F", "Z", 1, 1, 4),
    ]
    shifted = market.settle(
        shifted_jobs, submissions, verdict,
        branch_confirmed={"Z": z.confirmed_steps()},
        branch_fees={"Z": z.fees()},
    )
    print("接力合同改为 N 只做 step1，S 从 step2 接手（原合同 S 从 step3 接手）：")
    for row in shifted.as_rows():
        if row["amount"] > 0:
            print(
                f"  {row['provider']} 领到 {row['claim']} step{row['step']} "
                f"({row['category']}): {row['amount']}"
            )
    print(f"  移动后各承包人到账: {shifted.totals_by_provider()}")
    before = settlement.totals_by_provider()
    after = shifted.totals_by_provider()
    # 只比较争议批（X/Y 合同）；侧支 Z 的 8 元在两份合同里都独立存在。
    disputed_lines = lambda s: [  # noqa: E731
        (line.claim, line.step, line.category)
        for line in s.lines if line.claim in ("X", "Y")
    ]
    # 同一份裁决：逐段的确认/作废关系完全一致，变的只是承接的承包人。
    assert disputed_lines(settlement) == disputed_lines(shifted)
    assert shifted.totals_by_provider().get("R", 0) == 0
    moved_step2 = next(line for line in shifted.lines if line.claim == "X" and line.step == 2)
    print(
        f"  step2 的费用原在 N 名下、现随接力点归 {moved_step2.provider}；"
        f"N: {before.get('N', 0)} -> {after.get('N', 0)}，"
        f"S: {before.get('S', 0)} -> {after.get('S', 0)}（单价不同，金额随合同走），"
        f"R 仍为 {after.get('R', 0)}，逐段确认关系不变"
    )


if __name__ == "__main__":
    main()
