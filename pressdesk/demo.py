"""端到端演示：题面的七票选稿、改票两种走向、原稿袋交接与复演。

运行：python3 -m pressdesk.demo
全程使用确定性密钥与时间戳，任何分馆重复运行得到逐字节一致的结果。
"""

from __future__ import annotations

from .crypto import SigningKey
from .election import Candidate, ElectionAuthority
from .library import Bag, BranchLibrary, Clearance, FulfillmentDenied, NDA, WorkOrder
from .ledger import Ballot, Ledger, SignedBallot, ballot_signing_payload

SEASON = "2026冬季"
DATE = "2026-12-01"
BRANCH = "本馆"

# 候选人（登记号序：甲、乙、丙）。cid 同时是校对员身份 id。
KEY_A = SigningKey(("校对员-甲-" * 8).encode())
KEY_B = SigningKey(("校对员-乙-" * 8).encode())
KEY_C = SigningKey(("校对员-丙-" * 8).encode())
AUTHORITY = ElectionAuthority(SigningKey(("选举主持机构-" * 8).encode()))

REGISTRY = (
    Candidate(cid=KEY_A.public_key.id, name="甲", public_key=KEY_A.public_key),
    Candidate(cid=KEY_B.public_key.id, name="乙", public_key=KEY_B.public_key),
    Candidate(cid=KEY_C.public_key.id, name="丙", public_key=KEY_C.public_key),
)
BY_ID = {c.cid: c for c in REGISTRY}


def _vote(signer: SigningKey, ranking_cids: list[str], season: str = SEASON) -> SignedBallot:
    ballot = Ballot(season=season, ranking=tuple(ranking_cids))
    return SignedBallot(
        ballot=ballot,
        signer=signer.public_key.raw.hex(),
        signature=signer.sign(ballot_signing_payload(ballot)),
    )


def _line(title: str) -> None:
    print("\n" + "=" * 72 + f"\n{title}\n" + "=" * 72)


def _print_rounds(result) -> None:
    for rnd in result.rounds:
        names = {c.cid: c.name for c in REGISTRY}
        tally_named = {names[c]: n for c, n in rnd.tallies.items()}
        print(f"  第 {rnd.round} 轮｜在席 {[names[c] for c in rnd.standing]}")
        print(f"    得票 {tally_named}｜用尽志愿退出 {rnd.exhausted} 票")
        print(f"    当轮有效分母 {rnd.valid_denominator}｜严格过半门槛 {rnd.majority_threshold}")
        print(f"    → {rnd.note}")


def main() -> None:
    # 七名投票校对员（一人一密钥 = 一张当季有效票）
    voters = [SigningKey(f"投票校对员-{i:02d}-".encode() * 4) for i in range(7)]

    _line("情景一：题面原票——3 甲 / 2 乙 / 2 丙(次选乙)")
    ledger = Ledger()
    raw_votes = [
        [KEY_A.public_key.id],                      # 票1 首选甲
        [KEY_A.public_key.id],                      # 票2 首选甲
        [KEY_A.public_key.id],                      # 票3 首选甲
        [KEY_B.public_key.id],                      # 票4 首选乙
        [KEY_B.public_key.id],                      # 票5 首选乙
        [KEY_C.public_key.id, KEY_B.public_key.id],  # 票6 首选丙、次选乙
        [KEY_C.public_key.id, KEY_B.public_key.id],  # 票7 首选丙、次选乙
    ]
    block1 = ledger.append_block(
        [_vote(voters[i], raw_votes[i]) for i in range(7)], "2026-11-30T18:00:00Z"
    )
    seal1 = ledger.seal(SEASON, block1.height, [c.cid for c in REGISTRY], "2026-11-30T20:00:00Z")
    effective1 = ledger.effective_ballots(SEASON, seal1.height, [c.cid for c in REGISTRY])
    print(f"  上链 7 票，封票于区块 {seal1.height}，有效签名者 {len(effective1)} 人（一人一票）")
    result1 = AUTHORITY.run(SEASON, REGISTRY, effective1, seal1)
    _print_rounds(result1)
    winner1 = BY_ID[result1.winner]
    print(f"  终选胜选者：{winner1.name}（冻结={result1.frozen}）")
    assert result1.winner == KEY_B.public_key.id
    cred1 = AUTHORITY.issue_credential(result1, DATE)
    print(f"  选举凭证已签发，result_hash={result1.result_hash[:16]}…")

    _line("情景二：两张丙票封票前改为「次选甲」→ 甲胜，但甲在本馆无保密约")
    ledger2 = Ledger()
    # 先投原始七票
    ledger2.append_block(
        [_vote(voters[i], raw_votes[i]) for i in range(7)], "2026-11-30T18:00:00Z"
    )
    # 票6、票7 在封票前改投：丙 → 次选甲
    changed6 = _vote(voters[5], [KEY_C.public_key.id, KEY_A.public_key.id])
    changed7 = _vote(voters[6], [KEY_C.public_key.id, KEY_A.public_key.id])
    block_b = ledger2.append_block([changed6, changed7], "2026-11-30T19:30:00Z")
    seal2 = ledger2.seal(SEASON, block_b.height, [c.cid for c in REGISTRY], "2026-11-30T20:00:00Z")
    effective2 = ledger2.effective_ballots(SEASON, seal2.height, [c.cid for c in REGISTRY])
    result2 = AUTHORITY.run(SEASON, REGISTRY, effective2, seal2)
    _print_rounds(result2)
    print(f"  终选胜选者：{BY_ID[result2.winner].name}")
    assert result2.winner == KEY_A.public_key.id
    cred2 = AUTHORITY.issue_credential(result2, DATE)

    # 截止质询：改投票是否赶上
    answer = ledger2.cutoff_inquiry(changed6, seal2, [c.cid for c in REGISTRY])
    print("\n  单票截止质询（票6 改投票）：")
    print(f"    上链={answer.on_chain} 区块{answer.block_height} 位次{answer.position} "
          f"赶上截止={answer.before_seal} 计入={answer.counted}")
    print(f"    答复：{answer.reason}")
    assert answer.counted is True

    _line("分馆原稿袋：乙的保密约足够可交；甲无保密约，原单开不成")
    library = BranchLibrary(BRANCH)
    bag_x = Bag("BAG-X", "《长河校注》原稿", BRANCH, required_level=2)
    bag_y = Bag("BAG-Y", "《夜航图》原稿", BRANCH, required_level=3)
    library.register_bag(bag_x)
    library.register_bag(bag_y)
    # 乙：本馆 3 级 + 当日 3 级保密约；甲：不授予任何级别
    library.grant_clearance(Clearance(KEY_B.public_key.id, BRANCH, level=3))
    nda_b = NDA(KEY_B.public_key.id, BRANCH, level=3, date=DATE, signature=b"")
    nda_b = NDA(nda_b.proofreader_id, nda_b.branch_id, nda_b.level, nda_b.date,
                KEY_B.sign(nda_b.signing_payload()))
    library.sign_nda(nda_b, KEY_B)

    # 甲的「无保密约」放在干净的西区分馆演示，避免与乙的借出互相干扰
    west = BranchLibrary("西区分馆")
    west.register_bag(Bag("BAG-W1", "《西窗》原稿", "西区分馆", required_level=2))
    try:
        west.fulfill(
            WorkOrder("WO-W1", "西区分馆", ("BAG-W1",)),
            cred2, AUTHORITY.public_key, KEY_A, DATE,
        )
        raise AssertionError("甲无保密级别本应被拒")
    except FulfillmentDenied as denied:
        print("  甲在西区分馆（袋均在架）持胜选凭证领 WO-W1，原单开不成：")
        for reason in denied.reasons:
            print(f"    - {reason}")
        assert any("无权签收" in r for r in denied.reasons)

    # 乙在南区分馆有级别但当日保密约只签了更低级别 → 约的级别不足
    south = BranchLibrary("南区分馆")
    south.register_bag(Bag("BAG-S1", "《南渡》原稿", "南区分馆", required_level=3))
    south.grant_clearance(Clearance(KEY_B.public_key.id, "南区分馆", level=3))
    low_nda = NDA(KEY_B.public_key.id, "南区分馆", level=1, date=DATE, signature=b"")
    low_nda = NDA(low_nda.proofreader_id, low_nda.branch_id, low_nda.level, low_nda.date,
                  KEY_B.sign(low_nda.signing_payload()))
    south.sign_nda(low_nda, KEY_B)
    try:
        south.fulfill(
            WorkOrder("WO-S1", "南区分馆", ("BAG-S1",)),
            cred1, AUTHORITY.public_key, KEY_B, DATE,
        )
        raise AssertionError("保密约级别不足本应被拒")
    except FulfillmentDenied as denied:
        print("\n  乙在南区分馆有 3 级、当日保密约仅 1 级，领 WO-S1 被拒：")
        print(f"    - {denied.reasons[0]}")
        assert any("保密约仅覆盖" in r for r in denied.reasons)

    order = WorkOrder("WO-001", BRANCH, ("BAG-X", "BAG-Y"))
    loan_b = library.fulfill(order, cred1, AUTHORITY.public_key, KEY_B, DATE)
    print(f"\n  乙持凭证签收工单 WO-001（两袋一次齐交）：{loan_b.loan_id}")
    print(f"  实际领件签名：{loan_b.signature.hex()[:32]}…")

    # 即便换到本馆，甲同样因无级别/无当日保密约开不成（此时袋还在架，原因纯粹是授权）
    try:
        library.fulfill(
            WorkOrder("WO-002", BRANCH, ("BAG-X", "BAG-Y")),
            cred2, AUTHORITY.public_key, KEY_A, DATE,
        )
        raise AssertionError("甲本应被拒")
    except FulfillmentDenied as denied:
        print("\n  甲在本馆持胜选凭证领 WO-002，被整张拒绝（原子，未动任何袋）：")
        for reason in denied.reasons:
            print(f"    - {reason}")

    _line("选票照旧而原稿已被合法借出：乙再来也不能交袋、不许顶袋")
    # 乙归还后，袋可再用；这里先演示「未归还时」拒绝
    try:
        library.fulfill(
            WorkOrder("WO-003", BRANCH, ("BAG-X",)),
            cred1, AUTHORITY.public_key, KEY_B, DATE,
        )
        raise AssertionError("已借出的袋本应被拒")
    except FulfillmentDenied as denied:
        print("  乙对已借出的 BAG-X 再开 WO-003：")
        print(f"    - {denied.reasons[0]}")

    # 归还后：原始借用留痕仍在，新选举凭证分别可查
    returned = library.return_bags(loan_b.loan_id, "2026-12-03T10:00:00Z")
    print(f"\n  {returned.loan_id} 已于 {returned.returned_at} 归还，袋恢复可用")
    history = library.loan_history(KEY_B.public_key.id)
    print(f"  乙的借用台账仍保留 {len(history)} 条，凭证指纹 {history[0].credential_hash[:16]}…")
    # 归还后用同一凭证可再次借阅（袋已归还）
    loan_again = library.fulfill(
        WorkOrder("WO-004", BRANCH, ("BAG-X",)), cred1, AUTHORITY.public_key, KEY_B, DATE
    )
    print(f"  归还后重开 WO-004 成功：{loan_again.loan_id}，与原始借用分别留痕")
    library.return_bags(loan_again.loan_id, "2026-12-05T10:00:00Z")

    _line("持凭证跨馆预览：各馆能给她什么（逐袋可用性与阻挡原因）")
    branch2 = BranchLibrary("东区分馆")
    branch2.register_bag(Bag("BAG-Z", "《山雨》原稿", "东区分馆", required_level=4))
    preview = branch2.preview_for(cred1, AUTHORITY.public_key, DATE)
    for p in preview:
        print(f"  [{p.bag.branch_id}] {p.bag.bag_id}（需 {p.bag.required_level} 级）："
              f"{'可给' if p.available else '不可给 — ' + p.blocker}")

    _line("情景三：含用尽志愿的校选记录（分母逐轮收缩）与冻结")
    ledger3 = Ledger()
    cid_a, cid_b, cid_c = (c.cid for c in REGISTRY)
    # 票1、票2 只选丙 → 丙在第1轮被淘汰后即用尽，第2轮起退出分母；
    # 票3 为空白票，从第1轮起就用尽。
    exhausted_votes = [
        [cid_a],          # 首选甲（甲贯穿全程）
        [cid_a],
        [cid_b],          # 首选乙
        [cid_b],
        [cid_c],          # 只选丙：丙淘汰后用尽
        [cid_c],
        [],               # 空白票：始终用尽
    ]
    voters3 = [SigningKey(f"用尽季投票人-{i}-".encode() * 4) for i in range(7)]
    blk = ledger3.append_block(
        [_vote(voters3[i], exhausted_votes[i], season="2026春季") for i in range(7)],
        "2026-03-01T18:00:00Z",
    )
    seal3 = ledger3.seal("2026春季", blk.height, [c.cid for c in REGISTRY], "2026-03-01T20:00:00Z")
    eff3 = ledger3.effective_ballots("2026春季", seal3.height, [c.cid for c in REGISTRY])
    result3 = AUTHORITY.run("2026春季", REGISTRY, eff3, seal3)
    _print_rounds(result3)
    print(f"  胜选者：{BY_ID[result3.winner].name if result3.winner else '（冻结）'}")
    assert [result3.round_denominator(i) for i in (1, 2)] == [6, 4]
    assert result3.rounds[0].exhausted == 1 and result3.rounds[1].exhausted == 3

    # 全空白票 → 有效分母为 0 → 冻结
    ledger4 = Ledger()
    blk4 = ledger4.append_block(
        [_vote(SigningKey(f"冻结季-{i}-".encode() * 4), [], season="2026冻结季") for i in range(3)],
        "2026-06-01T18:00:00Z",
    )
    seal4 = ledger4.seal("2026冻结季", blk4.height, [c.cid for c in REGISTRY], "2026-06-01T20:00:00Z")
    eff4 = ledger4.effective_ballots("2026冻结季", seal4.height, [c.cid for c in REGISTRY])
    result4 = AUTHORITY.run("2026冻结季", REGISTRY, eff4, seal4)
    print(f"\n  全空白票季：冻结={result4.frozen}，胜选者={result4.winner}，首轮分母={result4.round_denominator(1)}")
    assert result4.frozen and result4.winner is None

    _line("可复演：序列化 → 新账本重放 → 哈希与逐轮结果一致")
    rebuilt = Ledger.from_dict(ledger2.to_dict())
    rebuilt.verify_chain()
    seal2_re = rebuilt.seal(SEASON, seal2.height, [c.cid for c in REGISTRY], seal2.sealed_at)
    result2_re = AUTHORITY.run(
        SEASON, REGISTRY,
        rebuilt.effective_ballots(SEASON, seal2_re.height, [c.cid for c in REGISTRY]),
        seal2_re,
    )
    print(f"  原链指纹   ：{seal2.fingerprint}")
    print(f"  重放链指纹 ：{seal2_re.fingerprint}")
    print(f"  结果哈希一致：{result2.result_hash == result2_re.result_hash}")
    assert seal2.fingerprint == seal2_re.fingerprint
    assert result2.result_hash == result2_re.result_hash

    _line("实际领件签名与各轮有效分母查询")
    for sig in library.pickup_signatures():
        print(f"  {sig.loan_id}｜工单 {sig.work_order_id}｜{[b for b in sig.bag_ids]}｜签名 {sig.signature.hex()[:24]}…")
    print(f"  情景一各轮有效分母：{[result1.round_denominator(i) for i in range(1, len(result1.rounds) + 1)]}")
    print(f"  情景三各轮有效分母：{[result3.round_denominator(i) for i in range(1, len(result3.rounds) + 1)]}")
    print("\n演示完成。")


if __name__ == "__main__":
    main()
