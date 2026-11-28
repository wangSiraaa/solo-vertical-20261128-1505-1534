"""测试共享夹具：从 fixtures 装载全套材料。"""

import json
import os

import pytest

from rollup import executor, side_branch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FX = os.path.join(ROOT, "fixtures", "rollup")


def load_json(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as handle:
        return json.load(handle)


@pytest.fixture
def tape():
    return load_json("fixtures/rollup/tape.json")


@pytest.fixture
def claims_doc():
    return load_json("fixtures/rollup/claims.json")


@pytest.fixture
def parents():
    return load_json("fixtures/rollup/parent_receipts.json")


@pytest.fixture
def orders():
    return load_json("fixtures/market/dispute_orders.json")


@pytest.fixture
def order(claims_doc):
    return claims_doc["order"]


@pytest.fixture
def genesis(tape):
    return tape["accounts"]


@pytest.fixture
def program(tape):
    return tape["program"]


@pytest.fixture
def submissions(claims_doc, parents, tape):
    return executor.load_claims(
        os.path.join(FX, "claims.json"), parents, tape
    )


@pytest.fixture
def z_branch(parents):
    return side_branch.load_side_branch(os.path.join(FX, "parent_receipts.json"))["Z"]
