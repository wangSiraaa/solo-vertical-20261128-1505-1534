import { CASH_ACCOUNTS } from './ledger.js';
import { add, fmt } from './money.js';

/**
 * 追查报表：任何一个数字都能沿 银行流水 → 事件 → 登记批次 → 收益联 追回去。
 */
export class Reconciliation {
  constructor(ledger, batches, distributions, disposals, vouchers) {
    this.ledger = ledger;
    this.batches = batches;
    this.distributions = distributions;
    this.disposals = disposals;
    this.vouchers = vouchers;
  }

  /** 银行流水对账单：与外部银行逐笔核对 */
  bankStatement() {
    const rows = this.ledger.bankFlow();
    let running = 0;
    return rows.map((r) => {
      running += r.amount;
      return { ...r, runningBalance: running, amountText: fmt(r.amount), balanceText: fmt(running) };
    });
  }

  /** 资金层试算平衡（每个账层借贷合计都应为 0） */
  trialBalance() {
    const out = {};
    for (const layer of ['cash', 'econ']) {
      const bal = this.ledger.balances(layer);
      out[layer] = {
        accounts: [...bal.entries()].map(([account, amount]) => ({ account, amount, text: fmt(amount) })),
        net: add(...bal.values()),
      };
    }
    return out;
  }

  /** 批次成本台账：原始投入 → 累计资本返还 → 剩余生效成本（含售罄挂账） */
  batchLedger() {
    return this.batches.snapshot().map((b) => ({
      batchId: b.batchId,
      date: b.date,
      units: b.units,
      remainingUnits: b.remainingUnits,
      originalCost: fmt(b.originalCost),
      rocApplied: fmt(b.rocApplied),
      excessRoc: fmt(b.excessRoc),
      rocPendingOnSold: fmt(b.rocPendingOnSold ?? 0),
      remainingCost: fmt(b.remainingCost),
    }));
  }

  /** 分配号追查：实付（一笔或多笔流水）→ 构成 → 批次 → 收益联版本 */
  distributionTrace(distributionId) {
    const d = this.distributions.distributions.get(distributionId);
    if (!d) throw new Error(`未知分配号 ${distributionId}`);
    const receipts = d.receiptIds.map((id) => this.distributions.receipts.find((r) => r.receiptId === id));
    const voucherChain = this.vouchers.byRef(distributionId);
    return {
      distributionId,
      recordDate: d.recordDate,
      totalAmount: fmt(d.totalAmount),
      receipts: receipts.map((r) => ({
        receiptId: r.receiptId,
        bankRef: r.bankRef,
        amount: fmt(r.amount),
        date: r.date,
      })),
      currentComposition: {
        perUnitOrdinary: fmt(d.perUnitOrdinary),
        perUnitRoc: fmt(d.perUnitRoc),
      },
      batchEffects: d.batchEffects.map((ef) => ({
        batchId: ef.batchId,
        units: ef.units,
        ordinary: fmt(ef.ordinary),
        rocWanted: fmt(ef.rocWanted),
        rocAbsorbed: fmt(ef.rocAbsorbed),
        rocExcess: fmt(ef.rocExcess),
      })),
      voucherChain: voucherChain.map((v) => ({
        voucherId: v.voucherId,
        status: v.status,
        cashTotal: fmt(v.cashTotal),
        supersededBy: v.supersededBy ?? null,
        supersedes: v.supersedes ?? null,
      })),
      invariant:
        voucherChain.every((v) => v.cashTotal === d.totalAmount) &&
        receipts.reduce((a, r) => a + r.amount, 0) === d.totalAmount
          ? 'PASS：各版收益联现金合计 = 银行实收，更正未产生额外付款'
          : 'FAIL',
    };
  }

  /** 卖出号追查：卖单（批次/卖价/费用，永不因分配改类而变）→ 生效成本 → 损益 → 流水 */
  saleTrace(saleId) {
    const s = this.disposals.sales.get(saleId);
    if (!s) throw new Error(`未知卖出号 ${saleId}`);
    const batch = this.batches.get(s.batchId);
    return {
      saleId,
      orderFrozen: {
        batchId: s.batchId,
        unitsSold: s.unitsSold,
        unitPrice: fmt(s.unitPrice),
        fee: fmt(s.fee),
        grossProceeds: fmt(s.grossProceeds),
      },
      basis: {
        originalCost: fmt(batch.originalCost),
        totalRoc: fmt(batch.rocApplied + batch.excessRoc),
        costBasisUsed: fmt(s.finalCostOut ?? s.costOut),
      },
      realized: {
        netProceeds: fmt(s.netProceeds),
        gain: fmt(s.gain),
      },
      bankRefs: s.bankRefs,
      voucherId: s.voucherId,
    };
  }

  /** 客户拿到的时序（含已被取代的留痕联）与需更正/续办清单，用同一组跨日流水生成 */
  clientPackage() {
    return {
      timeline: this.vouchers.clientTimeline().map((v) => ({
        date: v.date,
        voucherId: v.voucherId,
        kind: v.kind === 'DISTRIBUTION' ? '现金分配' : '处置收益',
        ref: v.ref,
        status: v.status,
        cashTotal: fmt(v.cashTotal),
        bankRefs: v.bankRefs,
      })),
      followUps: this.vouchers.followUps(),
    };
  }

  /** 综合断言：双层平衡 + 银行净流水与客户现金一致 + 暂收清零 */
  invariants() {
    const tb = this.trialBalance();
    const cashBal = this.ledger.balances('cash');
    const checks = [
      ['资金层借贷平衡', tb.cash.net === 0],
      ['经济层借贷平衡', tb.econ.net === 0],
      ['暂收待分类已全部解挂', (cashBal.get(CASH_ACCOUNTS.SUSPENSE) ?? 0) === 0],
      [
        '银行净流水 = 客户待付现金余额',
        (cashBal.get(CASH_ACCOUNTS.BANK) ?? 0) === -(cashBal.get(CASH_ACCOUNTS.CLIENT_CASH) ?? 0),
      ],
      ['无负数批次剩余成本', this.batches.snapshot().every((b) => b.remainingCost >= 0)],
      [
        '每张收益联现金合计可逐笔对应银行流水',
        [...this.vouchers.vouchers.values()].every((v) =>
          v.bankRefs.every((ref) => this.ledger.bankFlow().some((f) => f.ref === ref))
        ),
      ],
    ];
    return checks.map(([name, ok]) => ({ name, ok: ok ? 'PASS' : 'FAIL' }));
  }

  #minor(text) {
    const [w, f] = text.split('.');
    return Number(w) * 100 + Number(f);
  }
}
