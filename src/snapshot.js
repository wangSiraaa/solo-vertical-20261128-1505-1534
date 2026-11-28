// 在给定高度重放历史事件，得到该高度的「封存快照」：
// 余额、长期委托、各议案专属委托。
// 高度 <= snapshotHeight 的事件才计入；之后的转账/改委托不影响本议案。

export function buildSnapshot(events, snapshotHeight) {
  const balances = new Map();   // owner -> 代币余额
  const longTerm = new Map();   // owner -> 长期受托人（scope=all）
  const scoped = new Map();     // `${proposalId}:${owner}` -> 该议案受托人

  for (const e of events) {
    if (e.height > snapshotHeight) continue; // 快照之后的事件不计入，但不能 break：同高度事件可能成组出现
    switch (e.op) {
      case 'mint':
        balances.set(e.owner, (balances.get(e.owner) ?? 0) + e.value);
        break;
      case 'move': {
        const from = balances.get(e.owner) ?? 0;
        if (from < e.value) {
          throw new Error(`height ${e.height}: ${e.owner} 余额 ${from} 不足以转出 ${e.value}`);
        }
        balances.set(e.owner, from - e.value);
        balances.set(e.target, (balances.get(e.target) ?? 0) + e.value);
        break;
      }
      case 'delegate':
        if (e.scope === 'all') longTerm.set(e.owner, e.target);
        else scoped.set(`${e.scope}:${e.owner}`, e.target);
        break;
      case 'vote':
        break; // 表决事件不进入快照状态
      default:
        throw new Error(`未知事件 op=${e.op}`);
    }
  }

  return { height: snapshotHeight, balances, longTerm, scoped };
}

// 某持有人在某议案下的实际受托人：议案专属覆盖长期委托；
// 未委托则受托人就是自己。
export function representativeFor(snapshot, proposalId, owner) {
  const scoped = snapshot.scoped.get(`${proposalId}:${owner}`);
  if (scoped !== undefined) return scoped;
  const long = snapshot.longTerm.get(owner);
  return long ?? owner;
}
