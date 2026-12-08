import { fmt } from './money.js';

/**
 * 批次登记簿：每个买入批次独立保存原始投入、剩余成本（被资本返还逐步压低，最低 0）、
 * 剩余份额。处置时按「确实生效的批次成本」计算真实已实现金额。
 */
export class BatchRegistry {
  constructor(ledger) {
    this.ledger = ledger;
    this.batches = new Map();
  }

  buy({ batchId, date, units, unitCost, fee = 0 }) {
    const grossCost = unitCost * units;
    const originalCost = grossCost + fee;
    if (this.batches.has(batchId)) throw new Error(`批次 ${batchId} 已存在`);
    const batch = {
      batchId,
      date,
      units,
      remainingUnits: units,
      originalCost,
      remainingCost: originalCost,
      rocApplied: 0,
      excessRoc: 0,
      rocPendingOnSold: 0, // 批次售罄后才到达的资本返还，挂账待处置联续办承接
    };
    this.batches.set(batchId, batch);
    this.ledger.append(
      'BATCH_BUY',
      { batchId, date, units, unitCost, fee, originalCost },
      [
        { layer: 'econ', account: '经济层·批次投资成本', amount: originalCost, memo: `${batchId} 买入原始投入` },
        { layer: 'econ', account: '经济层·客户权益', amount: -originalCost, memo: `${batchId} 客户投入` },
      ]
    );
    return batch;
  }

  get(batchId) {
    const b = this.batches.get(batchId);
    if (!b) throw new Error(`未知批次 ${batchId}`);
    return b;
  }

  /** 某登记日仍持有（剩余份额 > 0）且买入不晚于登记日的批次快照——谁有份由它决定 */
  holdersAt(recordDate) {
    const cutoff = Date.parse(recordDate);
    return [...this.batches.values()].filter(
      (b) => b.remainingUnits > 0 && Date.parse(b.date) <= cutoff
    );
  }

  /**
   * 对一批次施加资本返还：优先压低该批次尚余原始投入；
   * 超出剩余投入的部分不允许把成本打成负数，转作另项收益。
   * @returns {{absorbed:number, excess:number}}
   */
  applyRoc(batchId, wantedRoc, sourceEventId) {
    const b = this.get(batchId);
    // 批次已售罄（剩余份额为 0）：没有在手头寸可压成本，全额挂账，由该批次卖出联续办时承接
    if (b.remainingUnits === 0) {
      b.rocPendingOnSold += wantedRoc;
      const eventId = this.ledger.append(
        'BATCH_ROC_PENDING_SOLD',
        { batchId, wantedRoc, sourceEventId },
        [
          { layer: 'econ', account: '经济层·资本返还备忘(贷项)', amount: wantedRoc, memo: `${batchId} 售罄后到达的资本返还，挂账待处置联承接` },
          { layer: 'econ', account: '经济层·处置损益', amount: -wantedRoc, memo: `${batchId} 待续办的处置损益调整(暂挂)` },
        ]
      );
      return { absorbed: 0, excess: 0, pending: wantedRoc, eventIds: [eventId] };
    }
    const absorbed = Math.min(wantedRoc, b.remainingCost);
    const excess = wantedRoc - absorbed;
    b.remainingCost -= absorbed;
    b.rocApplied += absorbed;
    b.excessRoc += excess;
    const entries = [
      { layer: 'econ', account: '经济层·批次投资成本', amount: -absorbed, memo: `${batchId} 资本返还压低成本` },
      { layer: 'econ', account: '经济层·资本返还备忘(贷项)', amount: absorbed, memo: `${batchId} 资本返还` },
    ];
    if (excess > 0) {
      entries.push(
        { layer: 'econ', account: '经济层·超本金另项收益', amount: -excess, memo: `${batchId} 超剩余投入，另项收益` },
        { layer: 'econ', account: '经济层·资本返还备忘(贷项)', amount: excess, memo: `${batchId} 超本金部分` }
      );
    }
    const eventId = this.ledger.append(
      'BATCH_BASIS_ADJUST',
      { batchId, wantedRoc, absorbed, excess, sourceEventId },
      entries
    );
    return { absorbed, excess, pending: 0, eventIds: [eventId] };
  }

  /** 更正时把旧构成的 ROC 效果原样回滚（只回滚经济层，不碰银行流水） */
  revertRoc(batchId, rocToRevert, sourceEventId) {
    const b = this.get(batchId);
    const totalRegistered = b.rocApplied + b.excessRoc + b.rocPendingOnSold;
    if (rocToRevert > totalRegistered) {
      throw new Error(`批次 ${batchId} 回滚的资本返还 ${fmt(rocToRevert)} 超过已登记额`);
    }
    // 优先回滚售罄挂账，再回滚另项收益，最后回滚被压低的成本
    const pendingRevert = Math.min(rocToRevert, b.rocPendingOnSold);
    let rest = rocToRevert - pendingRevert;
    const excessRevert = Math.min(rest, b.excessRoc);
    const absorbedRevert = rest - excessRevert;
    b.rocPendingOnSold -= pendingRevert;
    b.excessRoc -= excessRevert;
    b.rocApplied -= absorbedRevert;
    b.remainingCost += absorbedRevert;
    const entries = [];
    if (pendingRevert > 0) {
      entries.push(
        { layer: 'econ', account: '经济层·资本返还备忘(贷项)', amount: -pendingRevert, memo: `${batchId} 回滚售罄挂账` },
        { layer: 'econ', account: '经济层·处置损益', amount: pendingRevert, memo: `${batchId} 回挂账冲回` }
      );
    }
    if (absorbedRevert > 0) {
      entries.push(
        { layer: 'econ', account: '经济层·批次投资成本', amount: absorbedRevert, memo: `${batchId} 更正回滚成本` },
        { layer: 'econ', account: '经济层·资本返还备忘(贷项)', amount: -absorbedRevert, memo: `${batchId} 回滚资本返还` }
      );
    }
    if (excessRevert > 0) {
      entries.push(
        { layer: 'econ', account: '经济层·超本金另项收益', amount: excessRevert, memo: `${batchId} 回滚另项收益` },
        { layer: 'econ', account: '经济层·资本返还备忘(贷项)', amount: -excessRevert, memo: `${batchId} 回滚超本金部分` }
      );
    }
    const eventId = this.ledger.append(
      'BATCH_BASIS_REVERT',
      { batchId, rocToRevert, pendingRevert, absorbedRevert, excessRevert, sourceEventId },
      entries
    );
    return { absorbedRevert, excessRevert, pendingRevert, eventIds: [eventId] };
  }

  /**
   * 卖出：按出售份额占批次剩余份额的比例结转「当前生效成本」。
   * @returns {{proceeds:number, fee:number, costOut:number, gain:number}}
   */
  sell({ batchId, unitsSold, grossProceeds, fee, ref }) {
    const b = this.get(batchId);
    if (unitsSold > b.remainingUnits) throw new Error(`批次 ${batchId} 剩余份额不足`);
    // 成本按份额比例结转（整数除法，尾差留在批次剩余成本里）
    const costOut = Math.floor((b.remainingCost * unitsSold) / b.remainingUnits);
    const netProceeds = grossProceeds - fee;
    const gain = netProceeds - costOut;
    b.remainingUnits -= unitsSold;
    b.remainingCost -= costOut;
    this.ledger.append(
      'BATCH_SELL_COST',
      { batchId, unitsSold, costOut, ref },
      [
        { layer: 'econ', account: '经济层·客户权益', amount: costOut, memo: `${batchId} 结转已售成本` },
        { layer: 'econ', account: '经济层·批次投资成本', amount: -costOut, memo: `${batchId} 已售部分成本转出` },
      ]
    );
    return { proceeds: grossProceeds, fee, costOut, gain, netProceeds };
  }

  snapshot() {
    return [...this.batches.values()].map((b) => ({ ...b }));
  }
}
