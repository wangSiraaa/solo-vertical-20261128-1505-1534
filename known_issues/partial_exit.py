"""An authorized partial simulated exit does not retire the whole node."""

import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from exit_registry.chain import ConfirmationChain
from exit_registry.exits import build_exit_plan
from exit_registry.optimize import eligible_removal_nodes
from exit_registry.scenarios import DAY1, NIGHT1, build_basic_rack, build_classroom_chain


def status(units):
    events = []
    for event in build_classroom_chain(5).ordered():
        if event.event_id == "CHAIN-X-B-001":
            event = replace(event, payload={**event.payload, "units": units})
        events.append(event)
    plan = build_exit_plan(ConfirmationChain(events), DAY1, 5)
    night_weight = plan.days[0].end_effective_weights["B"]
    candidates = eligible_removal_nodes(build_basic_rack(), plan, NIGHT1)
    return night_weight, "AST-B002" in candidates


if __name__ == "__main__":
    assert status(3) == (0, True)
    print("正常对照：原先 3 份全部退出，日末权重为 0，架上乙机进入候拆。")
    actual = status(2)
    assert actual == (1, False), f"WEB2_1908_D02: 乙只退两份时的权重和候拆状态为 {actual}"
