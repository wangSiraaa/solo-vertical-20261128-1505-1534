import { CASH_ACCOUNTS, ECON_ACCOUNTS } from './ledger.js';
import { allocateByUnits, fmt } from './money.js';

/**
 * 现金分配账。
 * 流程：汇款到账（可拆两笔或合并；可先挂总账暂收）→ 按登记日持有批次确认有份者
 *      → 每笔实付拆成 普通收益 / 资本返还（资本返还优先压低批次剩余投入，
 *        超出剩余投入转另项收益）→ 发行方构成更正（带原分配号，只改经济层，不动一分钱现金）。
 */
export class DistributionDesk {
  constructor(ledger, batches, voucherRegistry) {
    this.ledger = ledger;
    this.batches = batches;
    this.vouchers = voucherRegistry;
    this.distributions = new Map();
    this.receipts = [];
    this._dSeq = 0;
  }

  /**
   * 发行方汇款到账。可多次调用（拆两次），也可一次全额（合并）。
   * 钱先落在「暂收待分类」，同一笔款留在总账等待定类。
   */
  receiveCash({ date, amount, bankRef, distributionRef = null, note = '' }) {
    const receiptId = `R-${String(this.receipts.length + 1).padStart(3, '0')}`;
    this.receipts.push({ receiptId, date, amount, bankRef, distributionRef });
    this.ledger.append(
      'CASH_RECEIPT',
      { receiptId, date, amount, bankRef, distributionRef, note },
      [
        { layer: 'cash', account: CASH_ACCOUNTS.BANK, amount, memo: `银行入账 ${bankRef}` },
        { layer: 'cash', account: CASH_ACCOUNTS.SUSPENSE, amount: -amount, memo: '暂收待分类' },
      ]
    );
    return receiptId;
  }

  /**
   * 确认一笔现金分配：登记日当时仍持有的批次决定谁有份；
   * 单位金额按各批次份额分摊，尾差由最后一批兜底。
   *
   * @param perUnitOrdinary 每份普通收益（最小单位）
   * @param perUnitRoc      每份资本返还（最小单位）
   */
  bookDistribution({
    date,
    recordDate,
    distributionId,
    totalAmount,
    perUnitOrdinary,
    perUnitRoc,
    receiptIds,
    status = 'FINAL',
    note = '',
    holderBatchIds = null,
  }) {
    if (this.distributions.has(distributionId)) throw new Error(`分配号 ${distributionId} 重复`);
    // 有份者：显式传入（方案 B 的登记日冻结快照）优先，否则按登记日持仓现取
    const holders = holderBatchIds
      ? holderBatchIds.map((id) => this.batches.get(id))
      : this.batches.holdersAt(recordDate);
    if (!holders.length) throw new Error(`登记日 ${recordDate} 无持有批次，分配无归属`);

    const weights = holders.map((h) => h.units);
    const totalUnits = weights.reduce((a, b) => a + b, 0);
    const ordinaryParts = allocateByUnits(perUnitOrdinary * totalUnits, weights);
    const rocParts = allocateByUnits(perUnitRoc * totalUnits, weights);

    const lines = [];
    const batchEffects = [];
    const eventIds = [];
    holders.forEach((h, i) => {
      const ordinary = ordinaryParts[i];
      const wantedRoc = rocParts[i];
      const rocResult = this.batches.applyRoc(h.batchId, wantedRoc, distributionId);
      const { absorbed, excess } = rocResult;
      eventIds.push(...rocResult.eventIds);

      if (ordinary > 0) {
        const id = this.ledger.append(
          'DISTRIBUTION_ORDINARY',
          { distributionId, batchId: h.batchId, amount: ordinary },
          [
            { layer: 'econ', account: ECON_ACCOUNTS.ORDINARY_INCOME, amount: -ordinary, memo: `${distributionId} 普通收益` },
            { layer: 'econ', account: ECON_ACCOUNTS.ROC_MEMO, amount: ordinary, memo: '分配对价' },
          ]
        );
        eventIds.push(id);
        lines.push({ component: '普通收益', batchId: h.batchId, amount: ordinary, source: distributionId });
      }
      if (absorbed > 0)
        lines.push({ component: '资本返还(压低本金)', batchId: h.batchId, amount: absorbed, source: distributionId });
      if (rocResult.pending > 0)
        lines.push({ component: '资本返还(售罄批次挂账,待处置联续办)', batchId: h.batchId, amount: rocResult.pending, source: distributionId });
      if (excess > 0)
        lines.push({ component: '超本金另项收益', batchId: h.batchId, amount: excess, source: distributionId });

      batchEffects.push({
        batchId: h.batchId,
        units: h.units,
        ordinary,
        rocWanted: wantedRoc,
        rocAbsorbed: absorbed,
        rocExcess: excess,
        rocPending: rocResult.pending,
      });
    });

    const booked = lines.reduce((a, l) => a + l.amount, 0);
    if (booked !== totalAmount) {
      throw new Error(`分配 ${distributionId} 构成合计 ${fmt(booked)} ≠ 实付 ${fmt(totalAmount)}`);
    }

    // 资金层：暂收款解挂，转入客户待付——与构成完全无关，更正时不会重复
    const cashId = this.ledger.append(
      'DISTRIBUTION_CASH_RECLASS',
      { distributionId, receiptIds, totalAmount },
      [
        { layer: 'cash', account: CASH_ACCOUNTS.SUSPENSE, amount: totalAmount, memo: `${distributionId} 暂收解挂` },
        { layer: 'cash', account: CASH_ACCOUNTS.CLIENT_CASH, amount: -totalAmount, memo: `${distributionId} 转客户待付` },
      ]
    );
    eventIds.push(cashId);

    const record = {
      distributionId,
      date,
      recordDate,
      totalAmount,
      totalUnits,
      perUnitOrdinary,
      perUnitRoc,
      receiptIds: [...receiptIds],
      batchEffects,
      status,
      note,
    };
    this.distributions.set(distributionId, record);

    const bankRefs = this.#bankRefsOf(receiptIds);
    const basis = this.#basisSnapshot(holders.map((h) => h.batchId));
    const voucher = this.vouchers.issue({
      kind: 'DISTRIBUTION',
      date,
      status,
      ref: distributionId,
      bankRefs,
      lines,
      basis,
      eventIds,
      note,
    });
    record.voucherId = voucher.voucherId;
    return { record, voucher };
  }

  /**
   * 方案 B 专用：现金已到但构成未定——只登记「待分类」记录，钱留在总账暂收，
   * 不签任何收益联、不动批次成本。正常齐证时的 bookDistribution 入口保持不变。
   */
  parkPending({ date, recordDate, distributionId, totalAmount, receiptIds, note = '' }) {
    if (this.distributions.has(distributionId)) throw new Error(`分配号 ${distributionId} 重复`);
    const holders = this.batches.holdersAt(recordDate);
    if (!holders.length) throw new Error(`登记日 ${recordDate} 无持有批次，分配无归属`);
    const record = {
      distributionId,
      date,
      recordDate,
      totalAmount,
      totalUnits: holders.reduce((a, h) => a + h.units, 0),
      holderBatchIds: holders.map((h) => h.batchId), // 冻结登记日有份者，次日定类不受卖出影响
      perUnitOrdinary: null,
      perUnitRoc: null,
      receiptIds: [...receiptIds],
      batchEffects: [],
      status: 'PENDING',
      note,
    };
    this.distributions.set(distributionId, record);
    this.ledger.append(
      'DISTRIBUTION_PARKED',
      { distributionId, date, totalAmount, receiptIds, holderBatchIds: record.holderBatchIds, note: '现金暂存总账，等定类才签收益联' },
      []
    );
    return record;
  }

  /** 方案 B 定类：把暂存记录按最终构成正式入账（一次性签正式联，随后只走更正流程） */
  classifyPending(args) {
    const pending = this.distributions.get(args.distributionId);
    if (!pending || pending.status !== 'PENDING') {
      throw new Error(`${args.distributionId} 不是暂存待分类状态`);
    }
    this.distributions.delete(args.distributionId);
    const result = this.bookDistribution({
      ...args,
      recordDate: pending.recordDate,
      totalAmount: pending.totalAmount,
      receiptIds: pending.receiptIds,
      holderBatchIds: pending.holderBatchIds,
      status: 'FINAL',
      note: args.note || `暂存现金定类后签正式联（原分配号 ${args.distributionId}）`,
    });
    return result;
  }

  /**
   * 发行方构成更正：持原分配号，只调整同一笔钱的普通收益/资本返还构成。
   * 不新增、不退回任何银行流水；先回滚旧构成的批次成本影响，再按新构成重做。
   */
  correctDistribution({ distributionId, date, newPerUnitOrdinary, newPerUnitRoc, note }) {
    const old = this.distributions.get(distributionId);
    if (!old) throw new Error(`未知分配号 ${distributionId}`);

    const eventIds = [];
    // 1) 原样回滚旧构成对批次成本与另项收益的影响
    for (const ef of old.batchEffects) {
      if (ef.rocWanted > 0) {
        const r = this.batches.revertRoc(ef.batchId, ef.rocWanted, `${distributionId}/更正回滚`);
        eventIds.push(...r.eventIds);
      }
    }
    // 2) 按新构成重做（资金层完全不参与）
    const weights = old.batchEffects.map((ef) => ef.units);
    const ordinaryParts = allocateByUnits(newPerUnitOrdinary * old.totalUnits, weights);
    const rocParts = allocateByUnits(newPerUnitRoc * old.totalUnits, weights);

    const lines = [];
    const newEffects = [];
    old.batchEffects.forEach((ef, i) => {
      const batchId = ef.batchId;
      const ordinary = ordinaryParts[i];
      const wantedRoc = rocParts[i];
      const rocResult = this.batches.applyRoc(batchId, wantedRoc, `${distributionId}/更正`);
      const { absorbed, excess, pending } = rocResult;
      eventIds.push(...rocResult.eventIds);
      if (ordinary > 0) {
        eventIds.push(
          this.ledger.append(
            'DISTRIBUTION_ORDINARY',
            { distributionId, batchId, amount: ordinary, corrected: true },
            [
              { layer: 'econ', account: ECON_ACCOUNTS.ORDINARY_INCOME, amount: -ordinary, memo: `${distributionId} 更正后普通收益` },
              { layer: 'econ', account: ECON_ACCOUNTS.ROC_MEMO, amount: ordinary, memo: '分配对价(更正)' },
            ]
          )
        );
        lines.push({ component: '普通收益', batchId, amount: ordinary, source: `${distributionId}(更正)` });
      }
      if (absorbed > 0)
        lines.push({ component: '资本返还(压低本金)', batchId, amount: absorbed, source: `${distributionId}(更正)` });
      if (pending > 0)
        lines.push({ component: '资本返还(售罄批次挂账,待处置联续办)', batchId, amount: pending, source: `${distributionId}(更正)` });
      if (excess > 0)
        lines.push({ component: '超本金另项收益', batchId, amount: excess, source: `${distributionId}(更正)` });
      newEffects.push({ batchId, units: ef.units, ordinary, rocWanted: wantedRoc, rocAbsorbed: absorbed, rocExcess: excess, rocPending: pending });
    });

    const booked = lines.reduce((a, l) => a + l.amount, 0);
    if (booked !== old.totalAmount) {
      throw new Error(`更正后构成合计 ${fmt(booked)} ≠ 原实付 ${fmt(old.totalAmount)}（同一笔钱总额不可变）`);
    }

    const corrected = {
      ...old,
      perUnitOrdinary: newPerUnitOrdinary,
      perUnitRoc: newPerUnitRoc,
      batchEffects: newEffects,
      correctedFrom: {
        perUnitOrdinary: old.perUnitOrdinary,
        perUnitRoc: old.perUnitRoc,
      },
    };
    this.distributions.set(distributionId, corrected);

    const basis = this.#basisSnapshot(old.batchEffects.map((ef) => ef.batchId));
    const replacement = this.vouchers.supersede(old.voucherId, {
      date,
      lines,
      basis,
      eventIds,
      note: note || `发行方构成更正（原分配号 ${distributionId}），现金分文未动`,
    });
    corrected.voucherId = replacement.voucherId;
    return { record: corrected, oldVoucherId: old.voucherId, replacement };
  }

  #bankRefsOf(receiptIds) {
    return this.receipts.filter((r) => receiptIds.includes(r.receiptId)).map((r) => r.bankRef);
  }

  #basisSnapshot(batchIds) {
    const out = {};
    for (const id of batchIds) {
      const b = this.batches.get(id);
      out[id] = {
        originalCost: b.originalCost,
        remainingCost: b.remainingCost,
        remainingUnits: b.remainingUnits,
        rocApplied: b.rocApplied,
        excessRoc: b.excessRoc,
      };
    }
    return out;
  }
}
