"""端到端演练剧本：把题目里的整条剧情在一个全新本机账套里演一遍并自动断言。

运行：bash run_demo.sh   （或 python -m workshop.demo）
账套目录：/workspace/demo_workspace（可用 WORKSHOP_DEMO_HOME 覆盖；每次运行先清空）。

剧情节拍：
  第一幕 普通日·乙站板材：合规票核验签发簿 → 柜门实际划走一盒 → 回条；同来单重输不重复交。
  第二幕 只在链簿撤券：已兑券撤销后交料记录保留；未用券撤销后柜里有盒也不交。
  第三幕 恢复发券证据 + 乙站当班库存归零：资格仍可查证，申请落为可追欠料状态。
  第四幕 同一下午三次到柜：
     ① 未取票先到断线甲站（预先绑定甲站的离线券）→ 离线核兑、真划甲站一盒；
     ② 十分钟后持不同印出串号的同券到联账乙站 → 绑站规则拒绝，乙站一盒不动；
     ③ 乙站另一张独立资格领料单 → 联账正常交乙站一盒；
     恢复联系 → sync 上传 → reconcile 给出每个 MARKER 本期兑销次数；
  尾声 隐私导出扫描 + 凭柜面领料号与链簿各查一次。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
HOME = Path(os.environ.get("WORKSHOP_DEMO_HOME", str(ROOT / "demo_workspace")))
PY = sys.executable
DEADLINE = "2026-12-31T18:00:00+08:00"
NAMES = ["林一", "赵二", "陈三", "周四"]

MARKER_RE = re.compile(r"MK-\d{6}-[0-9A-F]+")
SLIP_RE = re.compile(r"SLIP-[AB]-\d{8}-\d{4}")
BO_RE = re.compile(r"BO-[AB]-\d{8}-\d{4}")
PSN_RE = re.compile(r"PSN-[AB]-\d{8}-\d{4}")


class DemoRunner:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.step_no = 0
        self.key_facts: dict[str, Any] = {}

    # ---- 输出与执行 -------------------------------------------------
    def banner(self, title: str, narration: str = "") -> None:
        print("\n" + "█" * 92)
        print(f"█ {title}")
        if narration:
            for line in narration.splitlines():
                print(f"█   {line}")
        print("█" * 92)

    def note(self, text: str) -> None:
        print(f"  👉 {text}")

    def check(self, cond: bool, label: str, detail: str = "") -> None:
        mark = "断言通过" if cond else "断言失败"
        print(f"  [{mark}] {label}" + (f" —— {detail}" if detail and not cond else ""))
        if not cond:
            self.failures.append(f"{label} {detail}")

    def run(
        self,
        args: list[str],
        *,
        now: str | None = None,
        expect_rc: int = 0,
        show: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        self.step_no += 1
        env = dict(os.environ)
        env.update(
            {
                "WORKSHOP_HOME": str(HOME),
                "PYTHONPATH": str(ROOT),
                "PYTHONIOENCODING": "utf-8",
            }
        )
        if now:
            env["WORKSHOP_NOW"] = now
        shown_args = " ".join(args)
        print(f"\n── 步骤 {self.step_no:02d} ── 时钟={now or '本机真实时间'}")
        print(f"$ python -m workshop.cli {shown_args}")
        proc = subprocess.run(
            [PY, "-m", "workshop.cli", *args],
            cwd=str(ROOT), env=env, capture_output=True, text=True, encoding="utf-8",
        )
        out = proc.stdout or ""
        err = proc.stderr or ""
        if show:
            if out.strip():
                print(out.rstrip())
            if err.strip():
                print(err.rstrip())
        combined = out + "\n" + err
        if proc.returncode != expect_rc:
            self.check(
                False,
                f"命令退出码 {proc.returncode}（期望 {expect_rc}）：{shown_args}",
                combined[-800:],
            )
        return proc

    def run_json(self, args: list[str], *, now: str | None = None) -> dict[str, Any]:
        proc = self.run([*args, "--json"], now=now)
        try:
            return json.loads(proc.stdout)
        except json.JSONDecodeError:
            self.check(False, f"JSON 输出无法解析：{' '.join(args)}", proc.stdout[-500:] + proc.stderr[-500:])
            return {}

    def expect_reject(self, args: list[str], code: str, *, now: str | None = None, label: str = "") -> str:
        proc = self.run(args, now=now, expect_rc=3)
        combined = (proc.stdout or "") + (proc.stderr or "")
        self.check(code in combined, label or f"应被 {code} 拒绝", combined[-300:].strip().splitlines()[-1] if combined.strip() else "")
        return combined

    # ---- 文件读取辅助 ------------------------------------------------
    def read_jsonl(self, rel: str) -> list[dict[str, Any]]:
        p = HOME / rel
        if not p.exists():
            return []
        return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]

    def inventory(self) -> dict[str, Any]:
        return json.loads((HOME / "inventory.json").read_text(encoding="utf-8"))

    def box_status(self, box_id: str) -> dict[str, Any] | None:
        for slot in self.inventory().get("slots", []):
            for b in slot.get("boxes", []):
                if b["box_id"] == box_id:
                    return b
        return None

    def dispense_count(self, station: str, receipt: str | None = None) -> int:
        events = self.read_jsonl(f"stations/{station}/cabinet_events.jsonl")
        return sum(
            1 for e in events
            if e.get("event") == "BOX_DISPENSED" and (receipt is None or e.get("receipt_no") == receipt)
        )


def main() -> int:
    d = DemoRunner()

    # 全新账套
    if HOME.exists():
        shutil.rmtree(HOME)
    HOME.mkdir(parents=True)
    (HOME / "private").mkdir(parents=True, exist_ok=True)
    (HOME / "private" / "apprentices.txt").write_text("\n".join(NAMES) + "\n", encoding="utf-8")
    print(f"演练账套（全新）：{HOME}")
    print("本程序只在本机运行：不联网、不上传；姓名只写在 private/apprentices.txt 与 private/roster_map.json。")

    # ===================================================================
    d.banner("第零幕 · 建账与柜位布置（库管/协会准备）",
             "协会建立本期 P202612（2026年12月申领期）的签发簿；站点布置柜位与料盒。\n"
             "乙站：板材柜位 2 盒（BOX-B-BOARD-01/02）+ 电工料柜位 1 盒（BOX-B-ELEC-01）；\n"
             "甲站：电工料柜位 1 盒（BOX-A-ELEC-01）。")
    d.run(["init"], now="2026-12-04T08:30:00+08:00")
    for args in [
        ["slot", "ensure", "--station", "B", "--material", "BOARD", "--slot-id", "SLOT-B-BOARD-01", "--date", "2026-12-04"],
        ["box", "add", "--slot-id", "SLOT-B-BOARD-01", "--box-id", "BOX-B-BOARD-01"],
        ["box", "add", "--slot-id", "SLOT-B-BOARD-01", "--box-id", "BOX-B-BOARD-02"],
        ["slot", "ensure", "--station", "B", "--material", "ELEC", "--slot-id", "SLOT-B-ELEC-01", "--date", "2026-12-04"],
        ["box", "add", "--slot-id", "SLOT-B-ELEC-01", "--box-id", "BOX-B-ELEC-01"],
        ["slot", "ensure", "--station", "A", "--material", "ELEC", "--slot-id", "SLOT-A-ELEC-01", "--date", "2026-12-04"],
        ["box", "add", "--slot-id", "SLOT-A-ELEC-01", "--box-id", "BOX-A-ELEC-01"],
    ]:
        d.run(args, now="2026-12-04T08:35:00+08:00")
    d.run(["cabinet", "status"], now="2026-12-04T08:36:00+08:00")

    # ===================================================================
    d.banner("第一幕 · 普通日：乙站一张未取的合规板材票，柜门实际划走一盒",
             "协会用本地签认为学徒林一签发 BOARD 资格；柜员从乙站自己的领料入口核验签发簿，\n"
             "登记一次交料，柜门解锁、BOX-B-BOARD-01 划走，出柜面回条。")
    p = d.run(["issue", "--material", "BOARD", "--deadline", DEADLINE, "--name", "林一"],
              now="2026-12-04T08:40:00+08:00")
    m1 = (MARKER_RE.search(p.stdout or "") or [None]) and MARKER_RE.search(p.stdout).group(0)
    c1 = str(HOME / "tickets" / f"{m1}.cred.json")
    d.key_facts["M1_BOARD_OK"] = m1
    d.check(bool(m1) and Path(c1).exists(), "第一幕凭据已由签发簿生成并落盘", m1)

    p = d.run(["redeem", "--station", "B", "--cred", c1, "--box-id", "BOX-B-BOARD-01",
               "--request-id", "REQ-MORNING-LINYI-001"], now="2026-12-04T09:00:00+08:00")
    slip_b1 = SLIP_RE.search(p.stdout).group(0) if SLIP_RE.search(p.stdout) else None
    d.key_facts["SLIP_B1_BOARD"] = slip_b1
    d.check(slip_b1 is not None and d.box_status("BOX-B-BOARD-01")["status"] == "TAKEN",
            "乙站板材盒 BOX-B-BOARD-01 已从柜门实际划走（TAKEN）", slip_b1 or "")
    d.check(d.dispense_count("B", slip_b1) == 1, "该回条对应恰好 1 次划盒事件")

    d.note("柜员误把同一张来单又录了一遍（相同 REQ）——必须幂等，不能再交一盒：")
    p = d.run(["redeem", "--station", "B", "--cred", c1, "--box-id", "BOX-B-BOARD-01",
               "--request-id", "REQ-MORNING-LINYI-001"], now="2026-12-04T09:01:00+08:00")
    d.check(slip_b1 in (p.stdout or "") and "幂等" in (p.stdout or ""), "同来单重输返回原回条")
    d.check(d.dispense_count("B") == 1, "乙站全天划盒事件仍只有 1 次（板材）")

    # ===================================================================
    d.banner("第二幕 · 只在链簿撤掉该张券：撤销前交料记录保留；有库存也不再交",
             "2a 对第一幕已交料的 M1 在有效高度撤销：链是只追加的，REDEEM 与柜门记录都保留；\n"
             "2b 另给赵二一张未取的板材票 M2，链簿撤销后乙柜里 BOX-B-BOARD-02 原样在柜，仍必须拒交。")
    d.run(["revoke", "--marker", m1, "--reason", "演练：协会在有效高度撤销已兑券"],
          now="2026-12-04T09:10:00+08:00")
    p = d.run(["receipt", "query", "--slip", slip_b1], now="2026-12-04T09:12:00+08:00")
    d.check("CONSUMED_THEN_REVOKED" in (p.stdout or "") and "BOX-B-BOARD-01" in (p.stdout or ""),
            "凭柜面领料号查到：撤销前确实交料的记录完整保留")

    p = d.run(["issue", "--material", "BOARD", "--deadline", DEADLINE, "--name", "赵二"],
              now="2026-12-04T09:20:00+08:00")
    m2 = MARKER_RE.search(p.stdout).group(0)
    c2 = str(HOME / "tickets" / f"{m2}.cred.json")
    d.key_facts["M2_BOARD_REVOKE_BACKORDER"] = m2
    d.run(["revoke", "--marker", m2, "--reason", "演练：撤销未取券"], now="2026-12-04T09:25:00+08:00")
    d.expect_reject(
        ["redeem", "--station", "B", "--cred", c2, "--box-id", "BOX-B-BOARD-02",
         "--request-id", "REQ-REV-ZHAOER-001"],
        "E_REVOKED", now="2026-12-04T09:30:00+08:00",
        label="链簿已撤 M2，乙站即使有 BOX-B-BOARD-02 也拒绝交料",
    )
    d.check(d.box_status("BOX-B-BOARD-02")["status"] == "READY",
            "撤销只改链簿状态：BOX-B-BOARD-02 仍 READY，原库存一样不动")

    # ===================================================================
    d.banner("第三幕 · 恢复发券证据，只把乙站当班库存改为零：资格可查证，申请落欠料",
             "协会追加 RESTORE 恢复 M2；库管只调乙站板材当班库存为 0（BOX-B-BOARD-02 退回后仓）。\n"
             "凭据核验通过但无盒可交 → 登记可追的欠料单 BO，MARKER 仍未消耗。")
    d.run(["restore", "--marker", m2, "--reason", "恢复发券证据（演练）"], now="2026-12-04T09:40:00+08:00")
    d.run(["chain", "marker", "--marker", m2], now="2026-12-04T09:42:00+08:00")
    d.run(["stock", "set", "--station", "B", "--material", "BOARD", "--date", "2026-12-04",
           "--ready-count", "0"], now="2026-12-04T09:45:00+08:00")
    d.run(["cabinet", "status", "--station", "B"], now="2026-12-04T09:46:00+08:00")
    d.check(d.box_status("BOX-B-BOARD-02")["status"] == "WITHDRAWN",
            "库管仅调整当班库存：BOX-B-BOARD-02 状态 WITHDRAWN（不影响 M1 的已交记录）")

    d.expect_reject(
        ["redeem", "--station", "B", "--cred", c2, "--request-id", "REQ-STOCKZERO-001"],
        "E_NO_BOX", now="2026-12-04T09:50:00+08:00",
        label="M2 资格有效但乙站板材当班无盒：redeem 明确报 E_NO_BOX",
    )
    p = d.run(["backorder", "--station", "B", "--cred", c2], now="2026-12-04T09:55:00+08:00")
    bo2 = BO_RE.search(p.stdout).group(0) if BO_RE.search(p.stdout) else None
    d.key_facts["BO_M2"] = bo2
    d.check(bo2 is not None, "欠料单已生成", bo2 or "")
    p = d.run(["receipt", "query", "--slip", bo2], now="2026-12-04T09:56:00+08:00")
    d.check("WAIT_STOCK" in (p.stdout or ""), "欠料单状态可凭单号追查：WAIT_STOCK")
    p = d.run(["chain", "marker", "--marker", m2], now="2026-12-04T09:57:00+08:00")
    d.check("BACKORDER_WAIT" in (p.stdout or "") and "BACKORDER" in (p.stdout or ""),
            "链簿上 M2 阶段为 BACKORDER_WAIT：资格仍能查证，欠料与标记串联可追")

    # ===================================================================
    d.banner("第四幕 · 同一个下午，三次到柜（核心问题：断网半班，同一张匿名券如何只兑一次）",
             "方案：选用题目允许的“预先绑定领用站的离线券”。M-A 绑定甲站 A 且带离线标志，\n"
             "断网前已在签发簿并封存甲站快照；M-B 是乙站另一张独立资格的通用领料单。\n"
             "两个站各有一盒同类电工料（BOX-A-ELEC-01 / BOX-B-ELEC-01）。")
    p = d.run(["issue", "--material", "ELEC", "--deadline", DEADLINE, "--name", "陈三",
               "--bind-station", "A", "--offline"], now="2026-12-04T13:30:00+08:00")
    ma = MARKER_RE.search(p.stdout).group(0)
    ca = str(HOME / "tickets" / f"{ma}.cred.json")
    d.key_facts["M_A_BOUND_OFFLINE"] = ma

    p = d.run(["issue", "--material", "ELEC", "--deadline", DEADLINE, "--name", "周四"],
              now="2026-12-04T13:35:00+08:00")
    mb = MARKER_RE.search(p.stdout).group(0)
    cb = str(HOME / "tickets" / f"{mb}.cred.json")
    d.key_facts["M_B_INDEP"] = mb

    d.note("同一张 M-A 资格分别在甲站、乙站打印，印出串号不同，但扫码后的 MARKER 相同：")
    p1 = d.run(["print-ticket", "--cred", ca, "--station", "A"], now="2026-12-04T13:40:00+08:00")
    sn_a = PSN_RE.search(p1.stdout).group(0) if PSN_RE.search(p1.stdout) else None
    ta_path = HOME / "tickets" / f"print_{sn_a}.txt" if sn_a else None
    p2 = d.run(["print-ticket", "--cred", ca, "--station", "B"], now="2026-12-04T13:41:00+08:00")
    sn_b = PSN_RE.search(p2.stdout).group(0) if PSN_RE.search(p2.stdout) else None
    tb_path = HOME / "tickets" / f"print_{sn_b}.txt" if sn_b else None
    d.check(sn_a and sn_b and sn_a != sn_b, f"两次印出串号不同：{sn_a} vs {sn_b}")
    d.check(ta_path and ta_path.exists() and tb_path and tb_path.exists(), "两张票面文件均含同一签名凭据")
    blob_a = ta_path.read_text(encoding="utf-8") if ta_path else ""
    blob_b = tb_path.read_text(encoding="utf-8") if tb_path else ""
    d.check(ma in blob_a and ma in blob_b, "两张不同串号票内的 canonical MARKER 都是 " + ma)

    d.run(["link", "set", "A", "offline"], now="2026-12-04T13:50:00+08:00")
    d.run(["link", "status"], now="2026-12-04T13:51:00+08:00")

    # —— 到柜 ①：14:00 未取票先到断线甲站 ——
    d.banner("到柜 ① 14:00 · 持 M-A 到断线的甲站",
             "甲站入口只用：协会本地签认 + 断网前签发簿快照 + 本站柜账核验；\n"
             "券预先绑定甲站且为离线券 → 允许离线核兑，柜门划走 BOX-A-ELEC-01，出甲站回条，事件待联账。")
    p = d.run(["redeem", "--station", "A", "--cred", ca, "--box-id", "BOX-A-ELEC-01",
               "--request-id", "REQ-AFTER-A-VISIT1", "--print-sn", sn_a or ""],
              now="2026-12-04T14:00:00+08:00")
    slip_a1 = SLIP_RE.search(p.stdout).group(0) if SLIP_RE.search(p.stdout) else None
    d.key_facts["SLIP_A1_OFFLINE"] = slip_a1
    d.check(slip_a1 is not None and "断网离线核兑成功" in (p.stdout or ""),
            "到柜①：甲站离线真交料并出回条", slip_a1 or (p.stderr or "")[-300:])
    d.check(d.box_status("BOX-A-ELEC-01")["status"] == "TAKEN", "甲站电工盒 BOX-A-ELEC-01 已划走")
    d.check(d.dispense_count("A", slip_a1) == 1, "甲站该回条恰有 1 次划盒")
    d.run(["cabinet", "status", "--station", "A"], now="2026-12-04T14:01:00+08:00")

    # —— 到柜 ②：14:10 同一资格（乙站串号重印票）到还能联账的乙站 ——
    d.banner("到柜 ② 14:10 · 同一 M-A（印出串号已不同）到联账乙站排号",
             "乙站链簿此刻仍显示 M-A 未消耗（甲站离线事件尚未上传），且乙柜有同款盒；\n"
             "但凭据的 bind_station=A：乙站入口在交料前按绑站规则硬拒绝。这正是“同券两站只兑一次”的第一道闸。")
    combined = d.expect_reject(
        ["redeem", "--station", "B", "--cred", str(tb_path), "--box-id", "BOX-B-ELEC-01",
         "--request-id", "REQ-AFTER-B-VISIT2", "--print-sn", sn_b or ""],
        "E_BINDING_MISMATCH", now="2026-12-04T14:10:00+08:00",
        label="到柜②：乙站拒绝兑甲站绑定券（E_BINDING_MISMATCH），不看纸面串号",
    )
    d.check("预先绑定 甲站" in combined and "请回绑定站点" in combined,
            "拒绝语给出换站续办指引（回甲站办理/联账后查询）")
    d.check(d.box_status("BOX-B-ELEC-01")["status"] == "READY",
            "乙站电工盒 BOX-B-ELEC-01 仍 READY：到柜②没有交料")
    d.note("换站续办指引已在拒绝语中：回绑定甲站凭离线回条办理；联账后可凭链簿/回条查询最终消耗。")

    # —— 到柜 ③：14:20 乙站独立资格领料单 M-B ——
    d.banner("到柜 ③ 14:20 · 乙站另外收到一张有独立资格的领料单 M-B",
             "M-B 是独立 MARKER、通用券；乙站联账核验签发簿 → 链上无消耗、未撤销 → 划走 BOX-B-ELEC-01。")
    p = d.run(["redeem", "--station", "B", "--cred", cb, "--box-id", "BOX-B-ELEC-01",
               "--request-id", "REQ-AFTER-B-VISIT3"], now="2026-12-04T14:20:00+08:00")
    slip_b2 = SLIP_RE.search(p.stdout).group(0) if SLIP_RE.search(p.stdout) else None
    d.key_facts["SLIP_B2_INDEP"] = slip_b2
    d.check(slip_b2 is not None and d.box_status("BOX-B-ELEC-01")["status"] == "TAKEN",
            "到柜③：乙站独立资格正常交料，BOX-B-ELEC-01 划走", slip_b2 or "")
    d.check(d.dispense_count("B", slip_b2) == 1, "乙站该独立回条恰有 1 次划盒")

    d.note("对到柜③的来单做一次重输测试（柜员重复录入）：")
    p = d.run(["redeem", "--station", "B", "--cred", cb, "--box-id", "BOX-B-ELEC-01",
               "--request-id", "REQ-AFTER-B-VISIT3"], now="2026-12-04T14:25:00+08:00")
    d.check(slip_b2 in (p.stdout or "") and "幂等" in (p.stdout or ""), "独立单重输幂等返回原回条")
    d.check(d.dispense_count("B") == 2, "乙站全天划盒共 2 次（上午板材 1 + 下午独立电工 1；到柜②未划）")

    # ===================================================================
    d.banner("第五幕 · 双方恢复联系：甲站上传离线交料，按本期 MARKER 对账到底兑了几回",
             "15:00 甲站恢复联账 → sync 把 LOCAL_REDEEM 作为 OFFLINE_SYNC 的 REDEEM 入链（链上每 MARKER 唯一）；\n"
             "重复同步幂等；reconcile 折叠链簿+两站柜账，给出每个标记的真实交料次数。")
    d.run(["link", "set", "A", "online"], now="2026-12-04T15:00:00+08:00")
    p = d.run(["sync", "--station", "A"], now="2026-12-04T15:02:00+08:00")
    d.check(slip_a1 in (p.stdout or "") and "上传 1 条" in (p.stdout or ""), "甲站离线交料已上传链簿")
    p = d.run(["sync", "--station", "A"], now="2026-12-04T15:03:00+08:00")
    d.check("上传 0 条" in (p.stdout or ""), "再次同步无重复上链（幂等）")

    d.run(["reconcile"], now="2026-12-04T15:05:00+08:00")
    rec = d.run_json(["reconcile", "--period", "P202612"], now="2026-12-04T15:05:00+08:00")
    rows = {r["marker"]: r for r in rec.get("report", {}).get("rows", [])}
    summary = rec.get("report", {}).get("summary", {})
    d.check(set([m1, m2, ma, mb]) <= set(rows), "对账覆盖本剧情全部 4 个本期标记")
    if m1 in rows:
        r = rows[m1]
        d.check(r["physical_handover_count"] == 1 and r["phase"] == "CONSUMED_THEN_REVOKED",
                f"M1（林一/板材）：撤销前已交 1 盒，记录保留 → 物理 {r['physical_handover_count']} 回，阶段 {r['phase']}")
    if m2 in rows:
        r = rows[m2]
        d.check(r["physical_handover_count"] == 0 and r["backorder_count"] >= 1 and r["phase"] == "BACKORDER_WAIT",
                f"M2（赵二/板材）：撤销→恢复后库存为零，0 次交料 + {r['backorder_count']} 条欠料 → 阶段 {r['phase']}")
    if ma in rows:
        r = rows[ma]
        d.check(r["physical_handover_count"] == 1 and r["chain_redemption_count"] == 1 and r["bind_station"] == "A",
                f"M-A（陈三/甲站绑券）：两站三次到柜后，本期到底只兑 1 回（甲站离线交料经同步入链）→ 物理 {r['physical_handover_count']}")
    if mb in rows:
        r = rows[mb]
        d.check(r["physical_handover_count"] == 1 and r["chain_redemption_count"] == 1,
                f"M-B（周四/乙站独立单）：本期兑 1 回（乙站联账交料）→ 物理 {r['physical_handover_count']}")
    d.check(summary.get("double_spend_markers") == [], f"全期无双花标记：{summary.get('double_spend_markers')}")
    d.check(summary.get("boxes_handed") == 3, f"全天真实交料共 3 盒（上午板材1 + 甲站电工1 + 乙站电工1），对账给出 {summary.get('boxes_handed')}")
    d.check(summary.get("chain_ok") is True, "对账同时确认哈希链与签认完整")

    # ===================================================================
    d.banner("第六幕 · 隐私边界：公开链与站点导出不得有姓名/跨期号；名单只在本机 private")
    ex_b = d.run_json(["export", "--station", "B"], now="2026-12-04T15:10:00+08:00")
    ex_c = d.run_json(["export", "--chain"], now="2026-12-04T15:10:00+08:00")
    exp_b_file = ex_b.get("export_file")
    exp_c_file = ex_c.get("export_file")
    leaked: list[str] = []
    for f in [HOME / "chain" / "blocks.jsonl", Path(exp_b_file) if exp_b_file else None, Path(exp_c_file) if exp_c_file else None]:
        if not f or not f.exists():
            continue
        text = f.read_text(encoding="utf-8")
        for name in NAMES:
            if name in text:
                leaked.append(f"{f.name}:{name}")
    d.check(not leaked, "链簿与乙站/链导出中扫描不到任何学徒姓名", ",".join(leaked))
    roster_text = (HOME / "private" / "roster_map.json").read_text(encoding="utf-8")
    d.check(all(n in roster_text for n in NAMES), "姓名与 MARKER 的对照只保存在 private/roster_map.json（本地制备用）")
    print("  · private/roster_map.json（仅本机、不导出）内容摘要：")
    roster = json.loads(roster_text)
    for e in roster:
        print(f"      {e.get('name'):<4} → {e.get('marker')}  料类={e.get('material')}  绑站={e.get('bind_station') or '通用'}")
    print("  · 链上/导出可见的只有 MARKER（每期随机、不跨期）、料类、截止、站点、盒号、回条号。")

    # ===================================================================
    d.banner("尾声 · 演练后各查一次：凭柜面领料号查标记消耗；用链簿复核")
    p = d.run(["receipt", "query", "--slip", slip_a1], now="2026-12-04T15:20:00+08:00")
    d.check("CONSUMED" in (p.stdout or "") and ma in (p.stdout or "") and "OFFLINE_SYNC" in (p.stdout or ""),
            f"凭甲站柜面领料号 {slip_a1} 回查：M-A 已 CONSUMED，兑销来源 OFFLINE_SYNC")
    d.run(["chain", "verify"], now="2026-12-04T15:21:00+08:00")
    p = d.run(["chain", "marker", "--marker", ma], now="2026-12-04T15:22:00+08:00")
    timeline_ok = all(t in (p.stdout or "") for t in ("ISSUE", "REDEEM")) and "OFFLINE_SYNC" in (p.stdout or "")
    d.check(timeline_ok, "链簿按 MARKER 复核：ISSUE → REDEEM(OFFLINE_SYNC) 时间线完整且唯一")
    p = d.run(["receipt", "query", "--slip", slip_b2], now="2026-12-04T15:23:00+08:00")
    d.check("CONSUMED" in (p.stdout or ""), f"再凭乙站独立单回条 {slip_b2} 查得 M-B 已消耗")

    # 汇总落盘
    result = {
        "ok": not d.failures,
        "failures": d.failures,
        "key_facts": d.key_facts,
        "home": str(HOME),
        "names_local_only": NAMES,
    }
    (HOME / "demo_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    d.banner("演练结论",
             "同一张匿名工料券在断网半班、两站场景下只兑一次的机制：\n"
             "1) 凭据是协会签发簿生成的本地签认合成券，只有料类/截止/本期随机 MARKER，无姓名；\n"
             "2) 去重只认 MARKER 不认印出串号；链簿对每个 MARKER 只接受一条 REDEEM；\n"
             "3) 断网站只安全受理“断网前制备+绑定本站”的离线券，本地 journal 登记交料并划盒，\n"
             "   他站凭 bind_station 硬拒，因此不存在两站同时合法兑同券；\n"
             "4) 恢复联账后离线事件以 OFFLINE_SYNC 入链，重复同步幂等；若仍出现双份交料，\n"
             "   对账/冲突报告抓到 DOUBLE_HANDOVER 且链上绝不写第二条；\n"
             "5) 撤销在有效高度追加、只阻断未来兑料，撤销前交料与柜门记录永久保留；\n"
             "6) 资格有效而库存为零时落 WAIT_STOCK 欠料单，与 MARKER 串联可追；\n"
             "7) 姓名仅存 private 发行名单；链与站点导出经隐私扫描，不含姓名或跨期号。")
    print(f"\n关键单号：上午板材回条 {slip_b1}；甲站离线回条 {slip_a1}；乙站独立单回条 {slip_b2}；欠料单 {bo2}")
    print(f"账套与报告：{HOME}")
    print(f"结果文件：{HOME / 'demo_result.json'}")
    if d.failures:
        print(f"\n❌ 演示断言失败 {len(d.failures)} 项：")
        for f in d.failures:
            print("  - " + f)
        return 1
    print("\n✅ 演示剧本全部断言通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
