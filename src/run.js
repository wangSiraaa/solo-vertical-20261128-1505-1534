import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  loadHistory, loadTape, loadProposal, loadTerms,
  moveScopedDelegate, moveRefund, runScenario,
} from './engine.js';
import { buildSnapshot } from './snapshot.js';
import { diffLedger, diffGovernance } from './diff.js';
import { handoverPack, loadHandover } from './shop.js';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..');
const FIX = join(root, 'fixtures');
const OUT = join(root, 'out');
mkdirSync(OUT, { recursive: true });

const history = loadHistory(join(FIX, 'dao/history.csv'));
const proposal = loadProposal(join(FIX, 'dao/proposal.json'));
const tape = loadTape(join(FIX, 'shop/tape.csv'));
const terms = loadTerms(join(FIX, 'shop/terms.json'));

// 题目选定：预先不锁代币的「快照制」办理 A 的转账
const REGIME = 'snapshot';

// —— 基准演练 ——
const baseSnapshot = buildSnapshot(history, proposal.snapshot); // 立案时封存
const base = runScenario({ events: history, tape, proposal, terms, regime: REGIME, retainedSnapshot: baseSnapshot });

// —— 变更 1：议案专属委托 A→C 从 h2 移到快照后一格 h4；表决结果靠封存快照保留 ——
const govEvents = moveScopedDelegate(history, proposal.id, proposal.snapshot + 1);
const govMutRetained = runScenario({ events: govEvents, tape, proposal, terms, regime: REGIME, retainedSnapshot: baseSnapshot });
const govMutNaive = runScenario({ events: govEvents, tape, proposal, terms, regime: REGIME }); // 朴素重算（不保留历史）

// —— 变更 2：退款 r1 从 day8 移过结算日到 day9 ——
const billTape = moveRefund(tape, 'r1', 9);
const billMut = runScenario({ events: history, tape: billTape, proposal, terms, regime: REGIME, retainedSnapshot: baseSnapshot });

// —— 组合变更（题目要求的最终场景）——
const combined = runScenario({ events: govEvents, tape: billTape, proposal, terms, regime: REGIME, retainedSnapshot: baseSnapshot });
const combinedNaive = runScenario({ events: govEvents, tape: billTape, proposal, terms, regime: REGIME });

// —— 对照：锁仓制下 A 的转账如何被处置 ——
const lockingBase = runScenario({ events: history, tape, proposal, terms, regime: 'locking', retainedSnapshot: baseSnapshot });

// —— 交接包：只含商户账，接班人载入后可继续办新单、查欠款 ——
const pack = handoverPack(combined.shop, terms);
const reopened = loadHandover(pack);

const report = {
  regime_selected: REGIME,
  base: {
    tally: base.tally,
    move_checks: base.moveChecks,
    shop: base.shop,
  },
  locking_comparison: { move_checks: lockingBase.moveChecks, tally: lockingBase.tally.passed },
  mutation_1_delegate_moved_to_snapshot_plus_1: {
    retained_snapshot_view: { tally: govMutRetained.tally, instruction: govMutRetained.shop.instruction },
    naive_recompute_view: { tally: govMutNaive.tally, instruction: govMutNaive.shop.instruction },
    governance_diff: diffGovernance(base.tally, base.shop, govMutNaive.tally, govMutNaive.shop),
  },
  mutation_2_refund_crossed_settlement_day: {
    ledger_diff_vs_base: diffLedger(base.shop, billMut.shop),
  },
  combined: {
    retained_snapshot_view: { tally: combined.tally, shop: combined.shop },
    naive_recompute_view: { tally: combinedNaive.tally, shop: combinedNaive.shop },
    holder_side_answer: diffGovernance(base.tally, base.shop, combinedNaive.tally, combinedNaive.shop),
    merchant_side_answer: diffLedger(base.shop, combined.shop),
  },
  handover: {
    schema: reopened.schema,
    outstanding_invoices: reopened.ledger.invoices.filter((i) => !i.settled),
    roundtrip_ok: JSON.stringify(reopened.ledger) === JSON.stringify(combined.shop),
  },
};

writeFileSync(join(OUT, 'report.json'), JSON.stringify(report, null, 2));

// 交接包单独落盘，模拟「只拿商户账的接班人」
writeFileSync(join(OUT, 'merchant-handover.json'), JSON.stringify(pack, null, 2));

console.log('=== 基准（快照制）===');
console.log(`表决: yes=${base.tally.yes} no=${base.tally.no} 表态=${base.tally.expressed}/${proposal.quorum} → ${base.tally.passed ? '通过' : '未通过'}（${base.tally.reason}）`);
for (const m of base.moveChecks) console.log(`A 转账 h${m.event.height}: ${m.ok ? '放行' : '拒绝'} — ${m.note}`);
console.log(`生效指令: ${base.shop.instruction ? `${proposal.id} 500bps/cap20 第${proposal.effective_day}天到期` : '无'}`);
console.log('逐票分录:');
for (const e of base.shop.entries) {
  console.log(`  day${e.day} ${e.kind} ${e.id} ${e.source} 表${e.table.rate_bps}bps/cap${e.table.cap} → ${e.kind === 'sale' ? '收费' : '冲回'} ${e.fee ?? e.release} 分`);
}
console.log('结算期应收:', base.shop.invoices.map((i) => `day${i.period_end_day}=${i.receivable_cents}`).join(' '), `合计 ${base.shop.total_receivable_cents}`);
console.log('\n=== 锁仓制对照 ===');
for (const m of lockingBase.moveChecks) console.log(`A 转账 h${m.event.height}: ${m.ok ? '放行' : '拒绝'} — ${m.note}`);
console.log('\n=== 变更 1：专属委托移到 h4（快照后一格）===');
console.log(`保留封存快照: ${govMutRetained.tally.passed ? '通过' : '未通过'}（${govMutRetained.tally.reason}）— 历史受理席保留，原结果不动`);
console.log(`朴素重算:     ${govMutNaive.tally.passed ? '通过' : '未通过'}（${govMutNaive.tally.reason}）— 若丢弃历史，指令会被改写`);
console.log('\n=== 变更 2：r1 移到 day9 ===');
for (const c of report.mutation_2_refund_crossed_settlement_day.ledger_diff_vs_base.invoiceChanges) {
  console.log(`  应收单 day${c.period_end_day}: ${c.receivable_cents.from} → ${c.receivable_cents.to}`);
}
console.log('\n=== 组合变更最终答案 ===');
console.log('持有人流水（治理侧，朴素重算视角的改变）:', JSON.stringify(report.combined.holder_side_answer, null, 2));
console.log('商户流水（收费侧实际改变）:', JSON.stringify(report.combined.merchant_side_answer, null, 2));
console.log(`交接包往返一致: ${report.handover.roundtrip_ok}；未结清应收单 ${report.handover.outstanding_invoices.length} 张`);
console.log(`\n完整报告已写入 out/report.json，交接包 out/merchant-handover.json`);
