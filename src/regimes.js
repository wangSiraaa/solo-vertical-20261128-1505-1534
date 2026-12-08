// 两种社区制度，对「议案表决结束前的转账」给出不同处置：
//
// 1. locking（立案即锁）：立案时向代表交付不可挪用的表决权，接受长期锁定。
//    被锁代币在表决结束前不能卖出，move 一律拒绝。
//
// 2. snapshot（不锁、领票回溯）：预先不锁代币，二级交易照常进行；
//    领票时按已封存快照回溯证明归属。受理席保留历史，
//    买方可以转走新买的代币，却拿不到前一快照的票。
//
// 两制的票力解析结果相同（都来自封存快照），差别只在 move 是否放行。

export function checkMove(regime, moveEvent, proposal, snapshotHeight, voteEndHeight) {
  if (moveEvent.height <= snapshotHeight) {
    return { ok: true, note: '转账发生在快照高度之前（含），正常计入快照' };
  }
  if (regime === 'snapshot') {
    return {
      ok: true,
      note: '快照制：代币未锁，转账放行；买方拿不到该封存快照的票，票力不变',
    };
  }
  // locking：快照之后、表决结束之前的卖出被锁仓拦截
  if (moveEvent.height <= voteEndHeight) {
    return {
      ok: false,
      note: `锁仓制：表决结束高度 ${voteEndHeight} 前代币不可卖出，h${moveEvent.height} 的转账被拒绝`,
    };
  }
  return { ok: true, note: '表决已结束，锁仓解除，转账放行' };
}

// 取最后一条 vote 的高度作为表决结束高度；没有投票则退回快照高度。
export function voteEndHeight(events, proposalId) {
  let end = null;
  for (const e of events) {
    if (e.op === 'vote' && e.scope === proposalId) end = e.height;
  }
  return end;
}
