import { CASH_ACCOUNTS, ECON_ACCOUNTS } from './ledger.js';
import { fmt } from './money.js';

/**
 * 客户收益柜——处置收益侧。
 * 另存客户实际卖出的批次、卖价、费用与本期已交收益联；
 * 按「确实生效的批次成本」（即已被资本返还压低后的剩余成本）算真实已实现金额，
 * 并交付带追查链的收益联。只调整发行方对同一笔钱的构成时，卖单一律不动。
 */
export class DisposalDesk {
  constructor(ledger, batches, voucherRegistry) {
    this.ledger = ledger;
    this.batches = batches;
    this.vouchers = voucherRegistry;
    this.sales = new Map();
    this._sSeq = 0;
  }

  /**
   * 登记一笔实际卖出并出收益联。
   * 银行流水按总额（毛价款）入账，费用作为单独一笔流出，保证按真实流水可查。
   */
  sell({ date, batchId, unitsSold, unitPrice, fee, bankRefIn, bankRefFee, status = 'FINAL', note = '' }) {
    const saleId = `S-${String(++this._sSeq).padStart(3, '0')}`;
    const grossProceeds = unitPrice * unitsSold;
    const before = this.batches.get(batchId);
    const basisBefore = {
      batchId,
      originalCost: before.originalCost,
      remainingCost: before.remainingCost,
      remainingUnits: before.remainingUnits,
      rocApplied: before.rocApplied,
    };

    const result = this.batches.sell({ batchId, unitsSold, grossProceeds, fee, ref: saleId });

    // 资金层：毛价款入账 + 费用单独流出
    const cashEvents = [];
    cashEvents.push(
      this.ledger.append(
        'SALE_PROCEEDS_RECEIVED',
        { saleId, bankRef: bankRefIn, grossProceeds },
        [
          { layer: 'cash', account: CASH_ACCOUNTS.BANK, amount: grossProceeds, memo: `卖出毛价款 ${bankRefIn}` },
          { layer: 'cash', account: CASH_ACCOUNTS.CLIENT_CASH, amount: -grossProceeds, memo: `${saleId} 客户待付` },
        ]
      )
    );
    if (fee > 0) {
      cashEvents.push(
        this.ledger.append(
          'SALE_FEE_PAID',
          { saleId, bankRef: bankRefFee, fee },
          [
            { layer: 'cash', account: CASH_ACCOUNTS.CLIENT_CASH, amount: fee, memo: `${saleId} 费用扣回` },
            { layer: 'cash', account: CASH_ACCOUNTS.BANK, amount: -fee, memo: `卖出费用 ${bankRefFee}` },
          ]
        )
      );
    }

    // 经济层复式结转：借 毛价款；贷 费用 + 售出成本 + 处置损益
    const econEvents = [];
    econEvents.push(
      this.ledger.append(
        'SALE_DISPOSAL_GAIN',
        { saleId, grossProceeds, netProceeds: result.netProceeds, costOut: result.costOut, fee, gain: result.gain },
        [
          { layer: 'econ', account: ECON_ACCOUNTS.ROC_MEMO, amount: grossProceeds, memo: `${saleId} 卖出毛价款` },
          { layer: 'econ', account: ECON_ACCOUNTS.FEE_EXPENSE, amount: -fee, memo: `${saleId} 卖出费用` },
          { layer: 'econ', account: ECON_ACCOUNTS.ROC_MEMO, amount: -result.costOut, memo: `${saleId} 结转生效成本` },
          { layer: 'econ', account: ECON_ACCOUNTS.DISPOSAL_GAIN, amount: -result.gain, memo: `${saleId} 已实现处置损益` },
        ]
      )
    );

    const lines = [
      { component: '卖出毛价款', batchId, amount: grossProceeds, source: saleId },
      { component: '卖出费用', batchId, amount: -fee, source: saleId },
      { component: '结转生效成本', batchId, amount: -result.costOut, source: `${saleId}/批次成本` },
      { component: '已实现处置损益', batchId: null, amount: result.gain, source: saleId },
    ];

    const sale = {
      saleId,
      date,
      batchId,
      unitsSold,
      unitPrice,
      fee,
      grossProceeds,
      netProceeds: result.netProceeds,
      costOut: result.costOut,
      gain: result.gain,
      basisBefore,
      bankRefs: [bankRefIn, ...(fee > 0 ? [bankRefFee] : [])],
      status,
      note,
    };
    this.sales.set(saleId, sale);

    const voucher = this.vouchers.issue({
      kind: 'DISPOSAL',
      date,
      status,
      ref: saleId,
      bankRefs: sale.bankRefs,
      cashTotal: result.netProceeds, // 真实现金口径：毛价款 − 费用（成本/损益行不涉及银行流水）
      lines,
      basis: { [batchId]: basisBefore },
      eventIds: [...cashEvents, ...econEvents],
      note,
    });
    sale.voucherId = voucher.voucherId;
    return { sale, voucher };
  }

  /** 暂列卖出：现金已到、最终构成（影响生效成本）明早才给，先出可订正凭证 */
  provisionalSell(args) {
    return this.sell({ ...args, status: 'PROVISIONAL', note: args.note || '暂列构成出具，最终构成到达后可订正' });
  }

  /**
   * 续办/订正暂列处置联：发行方最终构成到达后，按「该售出份额应承担的最终资本返还」
   * 重算生效成本与损益。卖单（批次、份额、卖价、费用）原封不动；资金层无任何新事件。
   */
  finalizeProvisional({ saleId, date, note }) {
    const sale = this.sales.get(saleId);
    if (!sale) throw new Error(`未知卖出号 ${saleId}`);
    const batch = this.batches.get(sale.batchId);

    // 售出份额应承担的最终资本返还（含超本金另项收益与售罄后到达的挂账）：
    // 批次截至目前累计 ROC × 售出份额 / 批次原始份额
    const totalRoc = batch.rocApplied + batch.excessRoc + batch.rocPendingOnSold;
    const rocForSold = Math.floor((totalRoc * sale.unitsSold) / batch.units);
    const finalCostOut = Math.max(0, sale.basisBefore.originalCost - rocForSold);
    const newGain = sale.netProceeds - finalCostOut;
    const delta = newGain - sale.gain;

    const pending = batch.rocPendingOnSold;
    const restateEvent = this.ledger.append(
      'SALE_GAIN_RESTATE',
      { saleId, oldCostOut: sale.costOut, finalCostOut, oldGain: sale.gain, newGain, delta, pendingCleared: pending },
      [
        { layer: 'econ', account: ECON_ACCOUNTS.DISPOSAL_GAIN, amount: -delta, memo: `${saleId} 处置损益订正（无现金）` },
        { layer: 'econ', account: ECON_ACCOUNTS.ROC_MEMO, amount: delta, memo: `${saleId} 对应成本口径订正` },
        // 售罄挂账在 applyRoc 时已暂记处置损益，续办时冲回，避免重复
        ...(pending > 0
          ? [
              { layer: 'econ', account: ECON_ACCOUNTS.DISPOSAL_GAIN, amount: pending, memo: `${saleId} 冲回售罄挂账` },
              { layer: 'econ', account: ECON_ACCOUNTS.ROC_MEMO, amount: -pending, memo: `${saleId} 挂账转正式订正` },
            ]
          : []),
      ]
    );
    batch.rocPendingOnSold = 0;

    const lines = [
      { component: '卖出毛价款', batchId: sale.batchId, amount: sale.grossProceeds, source: saleId },
      { component: '卖出费用', batchId: sale.batchId, amount: -sale.fee, source: saleId },
      { component: '结转生效成本(最终)', batchId: sale.batchId, amount: -finalCostOut, source: `${saleId}/批次成本(更正)` },
      { component: '已实现处置损益(最终)', batchId: null, amount: newGain, source: `${saleId}(订正)` },
    ];
    const replacement = this.vouchers.supersede(sale.voucherId, {
      date,
      lines,
      basis: {
        [sale.batchId]: {
          originalCost: batch.originalCost,
          remainingCost: batch.remainingCost,
          remainingUnits: batch.remainingUnits,
          rocApplied: batch.rocApplied,
          excessRoc: batch.excessRoc,
          rocPendingOnSold: batch.rocPendingOnSold,
        },
      },
      eventIds: [restateEvent],
      note: note || `卖出号 ${saleId} 随最终构成订正，卖单与银行流水不变`,
    });
    replacement.cashTotal = sale.netProceeds; // 订正不改现金

    sale.status = 'FINAL';
    sale.finalCostOut = finalCostOut;
    sale.gain = newGain;
    sale.voucherId = replacement.voucherId;
    return { sale, replacement, delta, oldGain: sale.gain - delta };
  }

  /** 旧卖单赚了多少：给定卖出号，返回当前账上已实现损益与构成依据 */
  realizedGain(saleId) {
    const s = this.sales.get(saleId);
    if (!s) throw new Error(`未知卖出号 ${saleId}`);
    return {
      saleId,
      batchId: s.batchId,
      grossProceeds: s.grossProceeds,
      fee: s.fee,
      netProceeds: s.netProceeds,
      costBasisUsed: s.finalCostOut ?? s.costOut,
      originalCost: s.basisBefore.originalCost,
      rocEmbedded: s.basisBefore.originalCost - (s.finalCostOut ?? s.costOut),
      gain: s.gain,
      voucherId: s.voucherId,
      explained: `净价款 ${fmt(s.netProceeds)} - 生效成本 ${fmt(s.finalCostOut ?? s.costOut)} = 已实现 ${fmt(s.gain)}`,
    };
  }
}
