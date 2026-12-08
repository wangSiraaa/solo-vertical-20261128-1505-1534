import { test } from 'node:test';
import assert from 'node:assert/strict';
import { feeOf, processTape, handoverPack, loadHandover } from '../src/shop.js';
import { checkMove, voteEndHeight } from '../src/regimes.js';

const proposal = {
  id: 'P', snapshot: 3, quorum: 4, effective_day: 8,
  current: { rate_bps: 200, cap: 12 },
  proposed: { rate_bps: 500, cap: 20 },
};
const terms = {
  day_ends: [7, 8, 9],
  prebooked: { s3: { rate_bps: 150, cap: 10 } },
  method: 'per-order rounded down in cents; partial refund releases difference',
};
const tape = [
  { day: 7, kind: 'sale', id: 's1', ref: '', gross: 300 },
  { day: 8, kind: 'sale', id: 's2', ref: '', gross: 700 },
  { day: 8, kind: 'refund', id: 'r1', ref: 's1', gross: 100 },
  { day: 9, kind: 'sale', id: 's3', ref: '', gross: 420 },
];
const passed = { passed: true };
const failed = { passed: false };

test('逐单向下取整并受封顶约束', () => {
  assert.equal(feeOf(300, { rate_bps: 200, cap: 12 }), 6);
  assert.equal(feeOf(700, { rate_bps: 500, cap: 20 }), 20); // 35 被封顶到 20
  assert.equal(feeOf(420, { rate_bps: 150, cap: 10 }), 6);  // 6.3→6，未触顶
  assert.equal(feeOf(420, { rate_bps: 150, cap: 5 }), 5);   // 同上但触顶到 5
  assert.equal(feeOf(333, { rate_bps: 200, cap: 99 }), 6);  // 6.66 向下取整
});

test('生效指令本地到期前用旧表，到期当天起用新表', () => {
  const ledger = processTape(tape, terms, proposal, passed);
  assert.ok(ledger.instruction);
  const byId = new Map(ledger.entries.map((e) => [e.id, e]));
  assert.equal(byId.get('s1').table.rate_bps, 200); // day7 旧表
  assert.equal(byId.get('s2').table.rate_bps, 500); // day8 新表已到期
});

test('预售合同锁价：s3 即使在生效日后仍按 150bps/cap10', () => {
  const ledger = processTape(tape, terms, proposal, passed);
  const s3 = ledger.entries.find((e) => e.id === 's3');
  assert.equal(s3.source, 'prebooked-lock');
  assert.equal(s3.fee, 6);
});

test('跨日退款按原收据价冲回，不按退款当天新价重算', () => {
  const ledger = processTape(tape, terms, proposal, passed);
  const r1 = ledger.entries.find((e) => e.id === 'r1');
  // s1 原费 6；剩余 200 按旧表 200bps 应收 4 → 释放 2
  assert.equal(r1.release, 2);
  assert.equal(r1.source, 'receipt:s1');
  assert.equal(r1.table.rate_bps, 200); // 原收据价，不是 day8 的 500
});

test('基准账：三期应收 6 / 18 / 6，合计 30', () => {
  const ledger = processTape(tape, terms, proposal, passed);
  assert.deepEqual(ledger.invoices.map((i) => i.receivable_cents), [6, 18, 6]);
  assert.equal(ledger.total_receivable_cents, 30);
});

test('议案未通过：无生效指令，全部按旧表（预售仍锁价），三期 6/10/6=22', () => {
  const ledger = processTape(tape, terms, proposal, failed);
  assert.equal(ledger.instruction, null);
  assert.deepEqual(ledger.invoices.map((i) => i.receivable_cents), [6, 10, 6]);
  assert.equal(ledger.total_receivable_cents, 22);
});

test('同日退款：当天冲回，当期净额正确', () => {
  const sameDay = [
    { day: 7, kind: 'sale', id: 's1', ref: '', gross: 300 },
    { day: 7, kind: 'refund', id: 'r1', ref: 's1', gross: 100 },
  ];
  const ledger = processTape(sameDay, terms, proposal, failed);
  assert.deepEqual(ledger.invoices.map((i) => i.receivable_cents), [4, 0, 0]);
});

test('退款移过结算日：总额不变，只在两期应收单之间搬家', () => {
  const base = processTape(tape, terms, proposal, passed);
  const moved = tape.map((r) => ({ ...r }));
  moved.find((r) => r.id === 'r1').day = 9;
  const after = processTape(moved, terms, proposal, passed);
  assert.deepEqual(after.invoices.map((i) => i.receivable_cents), [6, 20, 4]);
  assert.equal(after.total_receivable_cents, base.total_receivable_cents); // 30 不变
});

test('锁仓制：表决结束前的卖出被拒绝；快照制放行且票力不变', () => {
  const move = { height: 4, op: 'move', owner: 'A', target: 'B', value: 2 };
  const end = voteEndHeight([
    ...tape.map(() => null),
    { height: 5, op: 'vote', owner: 'B', target: 'no', scope: 'P' },
  ].filter(Boolean), 'P');
  assert.equal(end, 5);
  assert.equal(checkMove('snapshot', move, proposal, 3, end).ok, true);
  assert.equal(checkMove('locking', move, proposal, 3, end).ok, false);
  assert.equal(checkMove('locking', { ...move, height: 6 }, proposal, 3, end).ok, true);
});

test('交接包只含商户账，接班人可原样载入并查当期欠款', () => {
  const ledger = processTape(tape, terms, proposal, passed);
  const pack = handoverPack(ledger, terms);
  assert.deepEqual(Object.keys(pack), ['schema', 'terms', 'ledger']);
  const reopened = loadHandover(pack);
  assert.deepEqual(reopened.ledger, ledger);
  const outstanding = reopened.ledger.invoices.filter((i) => !i.settled);
  assert.equal(outstanding.length, 3);
  assert.equal(outstanding.reduce((s, i) => s + i.receivable_cents, 0), 30);
});

test('接班人在交接包上继续办新单', () => {
  const ledger = processTape(tape, terms, proposal, passed);
  const pack = handoverPack(ledger, terms);
  const { terms: t2, ledger: old } = loadHandover(pack);
  const next = processTape(
    [...tape, { day: 9, kind: 'sale', id: 's4', ref: '', gross: 1000 }],
    t2, proposal, passed,
  );
  assert.equal(next.entries.length, old.entries.length + 1);
  const s4 = next.entries.find((e) => e.id === 's4');
  assert.equal(s4.fee, 20); // 新表 500bps 触顶
});
