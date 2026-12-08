import { add, fmt } from './money.js';

/**
 * 事件溯源复式总账，分两个互不相扰的账层：
 *
 * 资金层（cash）：只认真实银行流水。发行方改分类不会在这一层产生任何分录，
 *                 从机制上保证「不能因改类给客户多打一笔款」。
 * 经济层（econ）：普通收益 / 资本返还（批次成本调整）/ 超本金另项收益 / 处置损益。
 *
 * 约定：借方为正，贷方为负。
 */

export const CASH_ACCOUNTS = Object.freeze({
  BANK: '资金层·银行存款',
  SUSPENSE: '资金层·暂收待分类',
  CLIENT_CASH: '资金层·客户待付现金',
});

export const ECON_ACCOUNTS = Object.freeze({
  BATCH_COST: '经济层·批次投资成本',
  ORDINARY_INCOME: '经济层·普通收益',
  EXCESS_INCOME: '经济层·超本金另项收益',
  DISPOSAL_GAIN: '经济层·处置损益',
  FEE_EXPENSE: '经济层·卖出费用',
  ROC_MEMO: '经济层·资本返还备忘(贷项)',
});

const LAYERS = ['cash', 'econ'];

export class Ledger {
  constructor() {
    this.events = [];
    this.seq = 0;
  }

  /**
   * 追加一个业务事件。
   * @param {string} type 事件类型
   * @param {object} payload 事件数据
   * @param {Array<{layer:'cash'|'econ', account:string, amount:number, memo:string}>} entries
   *        每个账层内必须借贷平衡（amount 正=借，负=贷）
   */
  append(type, payload, entries = []) {
    const id = `E${String(++this.seq).padStart(4, '0')}`;
    const event = { id, type, payload, entries: structuredClone(entries) };

    for (const layer of LAYERS) {
      const layerEntries = entries.filter((e) => e.layer === layer);
      const sum = add(...layerEntries.map((e) => e.amount));
      if (layerEntries.length > 0 && sum !== 0) {
        throw new Error(
          `事件 ${id}（${type}）${layer} 层分录不平衡：合计 ${fmt(sum)}，必须为 0`
        );
      }
    }
    this.events.push(event);
    return id;
  }

  balances(layer) {
    const out = new Map();
    for (const ev of this.events) {
      for (const e of ev.entries) {
        if (e.layer !== layer) continue;
        out.set(e.account, (out.get(e.account) ?? 0) + e.amount);
      }
    }
    return out;
  }

  /** 银行账户净流水（应与外部对账单逐笔对得上） */
  bankFlow() {
    const rows = [];
    for (const ev of this.events) {
      for (const e of ev.entries) {
        if (e.layer === 'cash' && e.account === CASH_ACCOUNTS.BANK) {
          rows.push({
            eventId: ev.id,
            type: ev.type,
            ref: ev.payload.bankRef ?? ev.payload.ref ?? ev.payload.voucherId ?? '',
            amount: e.amount,
            memo: e.memo,
          });
        }
      }
    }
    return rows;
  }

  findEvents(predicate) {
    return this.events.filter(predicate);
  }

  /** 全部事件重放，供对外验收时换数据重跑 */
  replay(other = new Ledger()) {
    for (const ev of this.events) other.append(ev.type, ev.payload, ev.entries);
    other.seq = this.seq;
    return other;
  }
}
