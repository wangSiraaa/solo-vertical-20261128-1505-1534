// 对比两次商户账，逐票、逐结算期找出改变项
export function diffLedger(base, mutated) {
  const entryById = (l) => new Map(l.entries.map((e) => [e.id, e]));
  const a = entryById(base);
  const b = entryById(mutated);
  const entryChanges = [];
  for (const [id, after] of b) {
    const before = a.get(id);
    const beforeFee = before ? (before.fee ?? -before.release) : null;
    const afterFee = after.fee ?? -after.release;
    if (JSON.stringify(before) !== JSON.stringify(after)) {
      entryChanges.push({
        id,
        kind: after.kind,
        day: before && before.day !== after.day ? { from: before.day, to: after.day } : after.day,
        periodImpact: { before: beforeFee, after: afterFee },
        tableChanged: JSON.stringify(before?.table) !== JSON.stringify(after?.table),
      });
    }
  }
  const baseInvoiceByDay = new Map(base.invoices.map((i) => [i.period_end_day, i.receivable_cents]));
  const invoiceChanges = mutated.invoices
    .filter((inv) => inv.receivable_cents !== baseInvoiceByDay.get(inv.period_end_day))
    .map((inv) => ({
      period_end_day: inv.period_end_day,
      receivable_cents: { from: baseInvoiceByDay.get(inv.period_end_day), to: inv.receivable_cents },
    }));
  const periodChangeDays = new Set(invoiceChanges.map((c) => c.period_end_day));
  return {
    entryChanges,
    invoiceChanges,
    // 未出现在差异里的结算期显式标注不变，避免接班人误读整期列表
    unchanged_periods: mutated.invoices
      .map((i) => i.period_end_day)
      .filter((d) => !periodChangeDays.has(d)),
    totalChanged: base.total_receivable_cents !== mutated.total_receivable_cents,
    total: { from: base.total_receivable_cents, to: mutated.total_receivable_cents },
  };
}

// 对比两次治理结果，找出生效指令的改变
export function diffGovernance(baseTally, baseShop, mutatedTally, mutatedShop) {
  return {
    tally: {
      from: { passed: baseTally.passed, yes: baseTally.yes, no: baseTally.no, expressed: baseTally.expressed, reason: baseTally.reason },
      to: { passed: mutatedTally.passed, yes: mutatedTally.yes, no: mutatedTally.no, expressed: mutatedTally.expressed, reason: mutatedTally.reason },
    },
    instruction: {
      from: baseShop.instruction ? `${baseShop.instruction.proposalId}:${baseShop.instruction.rate_bps}bps/cap${baseShop.instruction.cap}@day${baseShop.instruction.effective_day}` : null,
      to: mutatedShop.instruction ? `${mutatedShop.instruction.proposalId}:${mutatedShop.instruction.rate_bps}bps/cap${mutatedShop.instruction.cap}@day${mutatedShop.instruction.effective_day}` : null,
    },
  };
}
