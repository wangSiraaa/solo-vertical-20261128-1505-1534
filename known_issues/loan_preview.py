"""A signed rehearsal loan changes the branch's own inventory preview."""

import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pressdesk.cli import _result
from pressdesk.crypto import canonical_json
from pressdesk.demo import AUTHORITY, DATE, KEY_B
from pressdesk.library import Bag, BranchLibrary, Clearance, NDA, WorkOrder


def preview(branch, credential):
    rows = branch.preview_for(credential, AUTHORITY.public_key, DATE)
    return {row.bag.bag_id: row.available for row in rows}


def main():
    result, _, _ = _result(changed=False)
    credential = AUTHORITY.issue_credential(result, DATE)
    holder = KEY_B.public_key.id
    branch = BranchLibrary("试阅分馆")
    for bag_id in ("稿甲", "稿乙"):
        branch.register_bag(Bag(bag_id, bag_id, branch.branch_id, 2))
    branch.grant_clearance(Clearance(holder, branch.branch_id, 2))
    nda = NDA(holder, branch.branch_id, 2, DATE, b"")
    branch.sign_nda(replace(nda, signature=KEY_B.sign(nda.signing_payload())), KEY_B)
    assert preview(branch, credential) == {"稿甲": True, "稿乙": True}

    receipt = branch.fulfill(
        WorkOrder("普通借阅", branch.branch_id, ("稿甲",)),
        credential, AUTHORITY.public_key, KEY_B, DATE,
    )
    assert KEY_B.public_key.verify(canonical_json(receipt.signing_body()), receipt.signature)
    assert branch.active_loans()[0].bag_ids == ("稿甲",)
    during = preview(branch, credential)
    branch.return_bags(receipt.loan_id, DATE)
    assert preview(branch, credential) == {"稿甲": True, "稿乙": True}
    print("正常对照：两袋起初可领；一袋确实签收并归还；归还后恢复。")
    assert during == {"稿甲": False, "稿乙": True}, (
        f"WEB2_1808_D1: 借出期间可领状态为 {during}"
    )


if __name__ == "__main__":
    main()
