"""计算市场：三类费用拆分、预付款对账与接力点移动。"""

from rollup import market


def _settle(submissions, verdict, z_branch):
    jobs = market.load_jobs("fixtures/market/jobs.csv")
    return market.settle(
        jobs, submissions, verdict,
        branch_confirmed={"Z": z_branch.confirmed_steps()},
        branch_fees={"Z": z_branch.fees()},
    )


def test_three_fee_categories_split(submissions, genesis, program, z_branch):
    from rollup import adjudicator

    verdict = adjudicator.adjudicate("B42", submissions, genesis, program)
    settlement = _settle(submissions, verdict, z_branch)
    categories = {line.category for line in settlement.lines}
    assert categories == {"valid_prefix", "wrong_parent", "solo_branch"}


def test_honest_prefix_paid_faulty_redo_unpaid(submissions, genesis, program, z_branch):
    from rollup import adjudicator

    verdict = adjudicator.adjudicate("B42", submissions, genesis, program)
    settlement = _settle(submissions, verdict, z_branch)
    paid = {
        (line.provider, line.step): line.amount
        for line in settlement.lines if line.category == "valid_prefix"
    }
    # N 承接 X 的 step1..2：1*2 + 3*2 = 8
    assert paid[("N", 1)] == 2 and paid[("N", 2)] == 6
    # S 承接 X 的 step3..4：2*3 + 1*3 = 9
    assert paid[("S", 3)] == 6 and paid[("S", 4)] == 3
    # R 承接 Y 的 step2..4 全部因错误父态作废，一分不付。
    assert all(
        line.amount == 0
        for line in settlement.lines if line.provider == "R"
    )
    assert settlement.redo_borne_by_contractor == 12  # (3+2+1)*2


def test_solo_branch_settled_independently(submissions, genesis, program, z_branch):
    from rollup import adjudicator

    verdict = adjudicator.adjudicate(
        "B42", submissions, genesis, program, sibling_branches=["Z"]
    )
    settlement = _settle(submissions, verdict, z_branch)
    z_line = next(line for line in settlement.lines if line.claim == "Z")
    assert z_line.category == "solo_branch" and z_line.amount == 8  # 2*4
    assert settlement.totals_by_provider()["F"] == 8


def test_prepaid_identity_refund_and_payment(submissions, genesis, program, z_branch):
    from rollup import adjudicator

    verdict = adjudicator.adjudicate("B42", submissions, genesis, program)
    settlement = _settle(submissions, verdict, z_branch)
    # 预付款总额 37 = 实付 25 + 未确认退回 12
    assert settlement.prepaid_total == 37
    assert settlement.paid_by_customer == 25
    assert settlement.prepaid_unconfirmed_refund == 12


def test_relay_shift_moves_payment_but_not_confirmation(
    submissions, genesis, program, z_branch
):
    from rollup import adjudicator

    verdict = adjudicator.adjudicate("B42", submissions, genesis, program)
    original = _settle(submissions, verdict, z_branch)
    shifted_jobs = [
        market.Job("N", "X", 1, 1, 2),
        market.Job("S", "X", 2, 4, 3),
        market.Job("R", "Y", 2, 4, 2),
        market.Job("F", "Z", 1, 1, 4),
    ]
    shifted = market.settle(
        shifted_jobs, submissions, verdict,
        branch_confirmed={"Z": z_branch.confirmed_steps()},
        branch_fees={"Z": z_branch.fees()},
    )
    keys = lambda s: [  # noqa: E731
        (line.claim, line.step, line.category)
        for line in s.lines if line.claim in ("X", "Y")
    ]
    assert keys(original) == keys(shifted)  # 同一裁决，确认关系不变
    # step2 的钱随接力合同从 N 转到 S。
    assert original.totals_by_provider()["N"] == 8
    assert shifted.totals_by_provider()["N"] == 2
    assert shifted.totals_by_provider()["S"] == 18
    assert shifted.totals_by_provider()["R"] == 0


def test_attribution_preserved_when_middle_account_changes(
    submissions, tape, order
):
    from rollup import adjudicator, executor, vm

    swapped = {
        "accounts": dict(tape["accounts"]),
        "program": [list(instr) for instr in tape["program"]],
    }
    swapped["program"][1] = ["half", "p", "q"]
    canonical = vm.canonical_states(swapped["accounts"], swapped["program"])
    subs = {
        name: executor.submission_from_claims(
            name, "root", "tape.json", order,
            [vm.vector(state, order) for state in canonical],
            tape["valid_fees"],
        )
        for name in ("X", "Y")
    }
    # Y 在同一位置记错账户。
    subs["Y"].checkpoints[2] = vm.state_from_vector([3, 3, 2], order)
    subs["Y"].checkpoints[3] = vm.state_from_vector([3, 4, 2], order)
    verdict = adjudicator.adjudicate("B42'", subs, swapped["accounts"], swapped["program"])
    assert verdict.divergence_step == 2 and verdict.honest == "X"
    # 最终总余额相同（9），费用归属不变。
    assert sum(canonical[-1].values()) == 9
    jobs = [
        market.Job("N", "X", 1, 2, 2),
        market.Job("S", "X", 3, 4, 3),
        market.Job("R", "Y", 2, 4, 2),
    ]
    settlement = market.settle(jobs, subs, verdict)
    assert settlement.totals_by_provider() == {"N": 8, "S": 9, "R": 0}
