import { test } from 'node:test';
import assert from 'node:assert/strict';
import { buildSnapshot, representativeFor } from '../src/snapshot.js';
import { resolveVoter, tally } from '../src/voting.js';

const proposal = { id: 'P', snapshot: 3, quorum: 4, effective_day: 8 };
const events = [
  { height: 0, op: 'mint', owner: 'A', target: '', value: 3, scope: '' },
  { height: 0, op: 'mint', owner: 'B', target: '', value: 2, scope: '' },
  { height: 0, op: 'mint', owner: 'C', target: '', value: 1, scope: '' },
  { height: 1, op: 'delegate', owner: 'A', target: 'B', value: undefined, scope: 'all' },
  { height: 2, op: 'delegate', owner: 'A', target: 'C', value: undefined, scope: 'P' },
  { height: 4, op: 'move', owner: 'A', target: 'B', value: 2, scope: '' },
  { height: 5, op: 'vote', owner: 'B', target: 'no', value: undefined, scope: 'P' },
  { height: 5, op: 'vote', owner: 'C', target: 'yes', value: undefined, scope: 'P' },
];

test('快照只含高度 <= snapshot 的事件，之后的转账不改余额与委托', () => {
  const snap = buildSnapshot(events, 3);
  assert.deepEqual(Object.fromEntries(snap.balances), { A: 3, B: 2, C: 1 });
  assert.equal(snap.longTerm.get('A'), 'B');
  assert.equal(snap.scoped.get('P:A'), 'C');
});

test('议案专属委托覆盖长期委托', () => {
  const snap = buildSnapshot(events, 3);
  assert.equal(representativeFor(snap, 'P', 'A'), 'C'); // 专属覆盖
  assert.equal(representativeFor(snap, 'Q', 'A'), 'B'); // 别的议案走长期
  assert.equal(representativeFor(snap, 'P', 'B'), 'B'); // 无委托即自己
});

test('基准表决：yes=4(C=自有1+A委托3) no=2(B)，表态 6 达法定数 4，通过', () => {
  const snap = buildSnapshot(events, 3);
  const r = tally(snap, proposal, events);
  assert.equal(r.yes, 4);
  assert.equal(r.no, 2);
  assert.equal(r.expressed, 6);
  assert.equal(r.passed, true);
});

test('持有人自己投票优先：B 自有 2 票且自己投 no，即使 A 长期委托给 B 也只按 B 的票', () => {
  const snap = buildSnapshot(events, 3);
  const ballots = new Map([['B', 'no'], ['C', 'yes']]);
  // A 的链：专属 A→C，落在 C；B 自己投 no
  assert.equal(resolveVoter(snap, 'P', 'A', ballots), 'C');
  assert.equal(resolveVoter(snap, 'P', 'B', ballots), 'B');
});

test('沿代理链找人：闭环内无人投票 → 弃权 null；无委托未表态 → 弃权', () => {
  const snap = buildSnapshot(events, 3);
  assert.equal(resolveVoter(snap, 'P', 'D', new Map()), null); // 无委托未表态
  const cyclic = buildSnapshot([
    { height: 0, op: 'mint', owner: 'X', target: '', value: 1, scope: '' },
    { height: 1, op: 'delegate', owner: 'X', target: 'Y', scope: 'all' },
    { height: 2, op: 'delegate', owner: 'Y', target: 'X', scope: 'all' },
  ], 3);
  assert.equal(resolveVoter(cyclic, 'P', 'X', new Map()), null);
  // 环里 Y 表态了，票归 Y（不是弃权）
  assert.equal(resolveVoter(cyclic, 'P', 'X', new Map([['Y', 'yes']])), 'Y');
});

test('法定数不足：即使 yes>no 也不通过', () => {
  const small = [
    { height: 0, op: 'mint', owner: 'A', target: '', value: 1, scope: '' },
    { height: 5, op: 'vote', owner: 'A', target: 'yes', scope: 'P' },
  ];
  const snap = buildSnapshot(small, 3);
  const r = tally(snap, proposal, small); // quorum 仍是 4
  assert.equal(r.passed, false);
  assert.match(r.reason, /未达法定数/);
});

test('平票或反对占优不通过', () => {
  const tie = [
    { height: 0, op: 'mint', owner: 'A', target: '', value: 2, scope: '' },
    { height: 0, op: 'mint', owner: 'B', target: '', value: 2, scope: '' },
    { height: 5, op: 'vote', owner: 'A', target: 'yes', scope: 'P' },
    { height: 5, op: 'vote', owner: 'B', target: 'no', scope: 'P' },
  ];
  const r = tally(buildSnapshot(tie, 3), { ...proposal, quorum: 4 }, tie);
  assert.equal(r.passed, false);
});

test('专属委托移到快照后：封存快照保留原结果，朴素重算则翻为未通过', () => {
  const moved = events.map((e) => ({ ...e }));
  moved.find((e) => e.op === 'delegate' && e.scope === 'P').height = 4;
  const retained = tally(buildSnapshot(events, 3), proposal, moved); // 立案封存的旧快照
  const naive = tally(buildSnapshot(moved, 3), proposal, moved);    // 丢弃历史重算
  assert.equal(retained.passed, true);
  assert.equal(naive.passed, false);
  assert.equal(naive.yes, 1); // 只剩 C 自有 1
  assert.equal(naive.no, 5);  // A 回落长期 A→B，B 共 2+3=5
});

test('快照之后的转账不影响票力：买方拿不到前一快照的票', () => {
  const snap = buildSnapshot(events, 3);
  const r = tally(snap, proposal, events);
  assert.equal(r.yes, 4); // h4 的 A→B 2 枚完全不影响
});
