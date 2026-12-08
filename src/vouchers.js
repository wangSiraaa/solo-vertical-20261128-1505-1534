import { fmt } from './money.js';

/**
 * 收益联（凭证）登记簿。
 * 状态：PROVISIONAL（暂列，可订正）→ SUPERSEDED（已被更正联取代，留痕不删）
 *       FINAL（正式）；正常齐证时直接签 FINAL。
 * 每张联都带齐追查链：银行流水号、分配/卖出号、登记批次、所依据的事件。
 */
export class VoucherRegistry {
  constructor(ledger) {
    this.ledger = ledger;
    this.vouchers = new Map();
    this.counters = new Map();
  }

  #next(kind) {
    const n = (this.counters.get(kind) ?? 0) + 1;
    this.counters.set(kind, n);
    const prefix = kind === 'DISTRIBUTION' ? 'VD' : kind === 'DISPOSAL' ? 'VS' : 'VC';
    return `${prefix}-${String(n).padStart(3, '0')}`;
  }

  issue({ kind, date, status, ref, bankRefs, lines, cashTotal, basis, eventIds, note = '' }) {
    const voucherId = this.#next(kind);
    // 现金合计优先取调用方按真实银行流水给出的口径；缺省才按行合计（分配联适用）
    const totalCash = cashTotal ?? lines.reduce((a, l) => a + l.amount, 0);
    const voucher = {
      voucherId,
      kind, // DISTRIBUTION | DISPOSAL
      date,
      status, // PROVISIONAL | FINAL | SUPERSEDED
      ref, // 原分配号 D-xxx 或卖出号 S-xxx
      bankRefs: [...bankRefs],
      lines: structuredClone(lines), // {component, batchId|null, amount, source}
      cashTotal: totalCash,
      basis: structuredClone(basis ?? {}), // 出具时各批次生效成本快照
      eventIds: [...eventIds],
      note,
    };
    this.vouchers.set(voucherId, voucher);
    this.ledger.append(
      'VOUCHER_ISSUE',
      { voucherId, kind, ref, status, cashTotal: totalCash, date },
      []
    );
    return voucher;
  }

  /**
   * 更正：旧联标记 SUPERSEDED 并原样保留，新联继承同一组银行流水与同一分配号，
   * 不产生任何新资金事件。
   */
  supersede(oldVoucherId, { date, lines, basis, eventIds, note }) {
    const old = this.get(oldVoucherId);
    if (old.status === 'SUPERSEDED') throw new Error(`${oldVoucherId} 已被取代`);
    old.status = 'SUPERSEDED';
    old.supersededBy = null; // 先占位，下面补
    this.ledger.append(
      'VOUCHER_SUPERSEDE',
      { voucherId: old.voucherId, date, reason: note },
      []
    );
    const replacement = this.issue({
      kind: old.kind,
      date,
      status: 'FINAL',
      ref: old.ref,
      bankRefs: old.bankRefs,
      cashTotal: old.cashTotal,
      lines,
      basis,
      eventIds,
      note,
    });
    old.supersededBy = replacement.voucherId;
    replacement.supersedes = old.voucherId;
    return replacement;
  }

  get(id) {
    const v = this.vouchers.get(id);
    if (!v) throw new Error(`未知收益联 ${id}`);
    return v;
  }

  byRef(ref) {
    return [...this.vouchers.values()].filter((v) => v.ref === ref);
  }

  /** 客户视角时序：按日期、凭证号排好的全部联（含已被取代的留痕联） */
  clientTimeline() {
    return [...this.vouchers.values()].sort((a, b) =>
      a.date === b.date ? a.voucherId.localeCompare(b.voucherId) : a.date.localeCompare(b.date)
    );
  }

  /** 需更正或续办的记录 */
  followUps() {
    return [...this.vouchers.values()]
      .filter((v) => v.status === 'SUPERSEDED' || v.status === 'PROVISIONAL')
      .map((v) => ({
        voucherId: v.voucherId,
        ref: v.ref,
        status: v.status,
        date: v.date,
        action:
          v.status === 'SUPERSEDED'
            ? `已由更正联 ${v.supersededBy} 取代，旧联留痕`
            : '暂列联，待最终构成到达后续办/订正',
      }));
  }

  render(v) {
    const tag =
      v.status === 'FINAL' ? '正式' : v.status === 'PROVISIONAL' ? '暂列(可订正)' : '已取代(留痕)';
    const head = `收益联 ${v.voucherId} [${tag}] ${v.kind === 'DISTRIBUTION' ? '现金分配' : '处置收益'} 日期=${v.date} 关联号=${v.ref}`;
    const cash = `  现金合计 ${fmt(v.cashTotal)}；银行流水 ${v.bankRefs.join(', ') || '(本联不触发付款)'}`;
    const lines = v.lines
      .map((l) => `  - ${l.component}${l.batchId ? `（批次 ${l.batchId}）` : ''}: ${fmt(l.amount)} [${l.source}]`)
      .join('\n');
    const basis = Object.keys(v.basis).length
      ? `  出具时批次成本: ${Object.entries(v.basis)
          .map(([id, b]) => `${id} 余成本 ${fmt(b.remainingCost)}/原始 ${fmt(b.originalCost)}`)
          .join('；')}`
      : '';
    return [head, cash, lines, basis, v.note ? `  备注: ${v.note}` : ''].filter(Boolean).join('\n');
  }
}
