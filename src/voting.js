// 沿代理链找到实际投票人；闭环内没有票则弃权（返回 null）。
// 持有人自己投票时优先用自己的票：其直接选票决定结果，不再下传。
import { representativeFor } from './snapshot.js';

export function resolveVoter(snapshot, proposalId, owner, ballots) {
  const visited = new Set();
  let current = owner;
  while (true) {
    if (visited.has(current)) return null; // 代理闭环且环内无人投票 → 弃权
    visited.add(current);

    if (ballots.has(current)) return current; // 自己表态优先，链在此终止

    const next = representativeFor(snapshot, proposalId, current);
    if (next === current) return null; // 无委托又未表态 → 弃权
    current = next;
  }
}

// 汇总封存快照下的表决结果。
// ballots: Map<voter, 'yes'|'no'>（同一投票人多条以最后一条为准）
export function tally(snapshot, proposal, events) {
  const ballots = new Map();
  for (const e of events) {
    // 只有投票事件进选票簿；状态类事件的高度边界已在封存快照时处理，
    // 不能因为遇到高高度的 move 就 break，否则会漏掉后续选票。
    if (e.op !== 'vote') continue;
    if (e.scope === proposal.id && e.height > snapshot.height) {
      ballots.set(e.owner, e.target); // target 列在此处承载 yes/no
    }
  }

  const weights = new Map(); // 实际投票人 -> 权重
  const abstained = [];
  for (const [owner, balance] of snapshot.balances) {
    if (balance === 0) continue;
    const voter = resolveVoter(snapshot, proposal.id, owner, ballots);
    if (voter === null) {
      abstained.push({ holder: owner, weight: balance });
      continue;
    }
    weights.set(voter, (weights.get(voter) ?? 0) + balance);
  }

  let yes = 0;
  let no = 0;
  const breakdown = [];
  for (const [voter, weight] of weights) {
    const choice = ballots.get(voter);
    if (choice === 'yes') yes += weight;
    else if (choice === 'no') no += weight;
    else continue; // 链终止在一个没投 yes/no 的节点上，理论上不会发生
    breakdown.push({ voter, choice, weight });
  }

  const expressed = yes + no;
  const passed = yes > no && expressed >= proposal.quorum;

  return {
    proposalId: proposal.id,
    snapshotHeight: snapshot.height,
    yes,
    no,
    expressed,
    quorum: proposal.quorum,
    passed,
    reason: passed
      ? '赞成超过反对，且表态权重达到法定数'
      : expressed < proposal.quorum
        ? `表态权重 ${expressed} 未达法定数 ${proposal.quorum}`
        : '反对票不少于赞成票',
    breakdown,
    abstained,
  };
}
