import { test } from 'node:test';
import assert from 'node:assert/strict';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  loadHistory, loadTape, loadProposal, loadTerms,
  moveScopedDelegate, moveRefund, runScenario,
} from '../src/engine.js';
import { buildSnapshot } from '../src/snapshot.js';
import { diffLedger, diffGovernance } from '../src/diff.js';

const here = dirname(fileURLToPath(import.meta.url));
const FIX = join(here, '..', 'fixtures');
const history = loadHistory(join(FIX, 'dao/history.csv'));
const tape = loadTape(join(FIX, 'shop/tape.csv'));
const proposal = loadProposal(join(FIX, 'dao/proposal.json'));
const terms = loadTerms(join(FIX, 'shop/terms.json'));

test('端到端基准：P 通过，收费表 day8 换 500bps/cap20，合计应收 30 分', () => {
  const snap = buildSnapshot(history, proposal.snapshot);
  const r = runScenario({ events: history, tape, proposal, terms, regime: 'snapshot', retainedSnapshot: snap });
  assert.equal(r.tally.passed, true);
  assert.equal(r.shop.instruction.rate_bps, 500);
  assert.deepEqual(r.shop.invoices.map((i) => i.receivable_cents), [6, 18, 6]);
  assert.equal(r.moveChecks[0].ok, true); // 快照制下 A 的转账放行
});

test('端到端组合变更：封存视角保留通过与 30 分账；朴素重算视角指令消失、账变 22 分', () => {
  const snap = buildSnapshot(history, proposal.snapshot);
  const govEvents = moveScopedDelegate(history, 'P', 4);
  const billTape = moveRefund(tape, 'r1', 9);

  const retained = runScenario({ events: govEvents, tape: billTape, proposal, terms, regime: 'snapshot', retainedSnapshot: snap });
  const naive = runScenario({ events: govEvents, tape: billTape, proposal, terms, regime: 'snapshot' });
  const base = runScenario({ events: history, tape, proposal, terms, regime: 'snapshot', retainedSnapshot: snap });

  // 封存快照：表决结果保留，指令仍是 500bps/cap20
  assert.equal(retained.tally.passed, true);
  assert.equal(retained.shop.instruction.rate_bps, 500);

  // 商户侧：r1 跨日只改 day8/day9 两张应收单
  const d = diffLedger(base.shop, retained.shop);
  assert.deepEqual(d.invoiceChanges.map((c) => c.period_end_day), [8, 9]);
  assert.equal(d.totalChanged, false); // 总额 30 不变
  const entry = d.entryChanges.find((c) => c.id === 'r1');
  assert.deepEqual(entry.day, { from: 8, to: 9 });

  // 持有人侧（朴素重算才会发生的改变）：生效指令 P 消失
  const g = diffGovernance(base.tally, base.shop, naive.tally, naive.shop);
  assert.equal(g.instruction.from, 'P:500bps/cap20@day8');
  assert.equal(g.instruction.to, null);
  // 朴素重算 P 未通过：s2 按旧表 12 分；r1 已在 day9 → 三期 6/12/4
  assert.deepEqual(naive.shop.invoices.map((i) => i.receivable_cents), [6, 12, 4]);
  assert.equal(naive.shop.total_receivable_cents, 22);
});

test('锁仓制端到端：同一笔 A 转账被拦截，基准议案仍通过', () => {
  const snap = buildSnapshot(history, proposal.snapshot);
  const r = runScenario({ events: history, tape, proposal, terms, regime: 'locking', retainedSnapshot: snap });
  assert.equal(r.moveChecks[0].ok, false);
  assert.equal(r.tally.passed, true); // 两制都可使基础议案生效
});
