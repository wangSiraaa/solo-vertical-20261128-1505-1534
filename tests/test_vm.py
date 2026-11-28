"""虚拟机：add / 限额 send / 折半取整与逐步重放。"""

from rollup import vm


def test_send_is_capped_at_balance():
    state = {"p": 2, "q": 0}
    out = vm.apply_instruction(state, ["send", "p", "q", 5])
    assert out == {"p": 0, "q": 2}
    assert state == {"p": 2, "q": 0}  # 不修改入参


def test_send_partial_amount():
    out = vm.apply_instruction({"p": 8, "q": 0}, ["send", "p", "q", 3])
    assert out == {"p": 5, "q": 3}


def test_half_floors_odd_balance():
    out = vm.apply_instruction({"p": 5, "r": 0}, ["half", "p", "r"])
    assert out == {"p": 3, "r": 2}
    assert sum(out.values()) == 5  # 折半不丢总额


def test_half_even_balance():
    out = vm.apply_instruction({"p": 4, "r": 1}, ["half", "p", "r"])
    assert out == {"p": 2, "r": 3}


def test_add_creates_value():
    out = vm.apply_instruction({"q": 3}, ["add", "q", 1])
    assert out == {"q": 4}


def test_replay_matches_fixture_tape(tape, order):
    states = vm.canonical_states(tape["accounts"], tape["program"])
    expected_vectors = [
        (5, 3, 0),
        (3, 3, 2),
        (3, 4, 2),
        (3, 6, 0),
    ]
    assert [vm.vector(s, order) for s in states] == expected_vectors


def test_commitment_serialization_matches_fixtures(tape, order):
    states = vm.canonical_states(tape["accounts"], tape["program"])
    assert vm.state_commitment(states[1], order) == (
        "26849e91685d727384aa58553e08d2e075889768f737a862ea8a35fddc2112bd"
    )
    assert vm.state_commitment(states[3], order) == (
        "167c1b22c1780ea11b17ccd22113b42a3bc9990ddeb00a80cb1623c030833568"
    )


def test_total_balance_conserved_across_transfers(tape):
    states = vm.canonical_states(tape["accounts"], tape["program"])
    initial = sum(tape["accounts"].values())
    # 前两步只有转移，总额不变；第三步 add 增加 1，第四步又是转移。
    assert [sum(s.values()) for s in states] == [8, 8, 9, 9]
    assert sum(states[-1].values()) == initial + 1
