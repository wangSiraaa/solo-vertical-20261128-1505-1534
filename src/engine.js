import { readFileSync } from 'node:fs';
import { parseCsv, num } from './csv.js';
import { buildSnapshot } from './snapshot.js';
import { tally } from './voting.js';
import { checkMove, voteEndHeight } from './regimes.js';
import { processTape } from './shop.js';

export function loadHistory(path) {
  return parseCsv(readFileSync(path, 'utf8')).map((r) => ({
    height: Number(r.height),
    op: r.op,
    owner: r.owner,
    target: r.target,
    value: num(r, 'value'),
    scope: r.scope,
  }));
}

export function loadTape(path) {
  return parseCsv(readFileSync(path, 'utf8')).map((r) => ({
    day: Number(r.day),
    kind: r.kind,
    id: r.id,
    ref: r.ref,
    gross: r.gross_cents === '' ? undefined : Number(r.gross_cents),
  }));
}

export function loadProposal(path) {
  return JSON.parse(readFileSync(path, 'utf8'));
}

export function loadTerms(path) {
  return JSON.parse(readFileSync(path, 'utf8'));
}

// 变更 1：把议案专属委托移到「快照后一格」（snapshot+1），投票事件原样保留
export function moveScopedDelegate(events, proposalId, toHeight) {
  const out = events.map((e) => ({ ...e }));
  const idx = out.findIndex((e) => e.op === 'delegate' && e.scope === proposalId);
  if (idx < 0) throw new Error(`找不到议案 ${proposalId} 的专属委托`);
  out[idx].height = toHeight;
  return out.sort((a, b) => a.height - b.height);
}

// 变更 2：把一笔退款移过结算日（向后移一天，跨过 day_ends 边界）
export function moveRefund(tape, refundId, toDay) {
  const out = tape.map((r) => ({ ...r }));
  const idx = out.findIndex((r) => r.kind === 'refund' && r.id === refundId);
  if (idx < 0) throw new Error(`找不到退款 ${refundId}`);
  out[idx].day = toDay;
  return out.sort((a, b) => a.day - b.day);
}

// 运行一次完整演练。
// regime: 'snapshot'（选定制）| 'locking'
// retainedSnapshot: 传入立案时封存的快照 → 之后改委托不改变本议案结果；
//                   不传则按当前历史在快照高度朴素重算（用于演示不保留历史的坑）。
export function runScenario({ events, tape, proposal, terms, regime, retainedSnapshot }) {
  const snapshot = retainedSnapshot ?? buildSnapshot(events, proposal.snapshot);
  const end = voteEndHeight(events, proposal.id);

  const moveChecks = events
    .filter((e) => e.op === 'move')
    .map((e) => ({ event: e, ...checkMove(regime, e, proposal, proposal.snapshot, end) }));

  const result = tally(snapshot, proposal, events);
  const shop = processTape(tape, terms, proposal, result);

  return { regime, snapshot, tally: result, moveChecks, shop };
}
