// 商户收费服务：
// - 接收通过的生效指令，但只在本地到期（effective_day）才变更费率与封顶额
// - 持有独立商户的结算期、预售锁价合同、同日/跨日退款
// - 同一张票已按旧价收费的部分，按原收据冲回（退款不重新按新价计费）
// - 交接物只含商户账，接班人可继续办新单、查当期欠款

export function feeOf(gross, table) {
  // 逐单向下取整到分
  return Math.min(Math.floor((gross * table.rate_bps) / 10000), table.cap);
}

function tableAt(day, instruction, current, prebooked) {
  // 预售锁价合同优先（s3 这类预先锁定费率的票）
  if (prebooked) return prebooked;
  // 生效指令本地到期当天起才适用
  if (instruction && day >= instruction.effective_day) {
    return { rate_bps: instruction.rate_bps, cap: instruction.cap };
  }
  return current;
}

export function processTape(tape, terms, proposal, tallyResult) {
  const instruction = tallyResult.passed
    ? {
        proposalId: proposal.id,
        rate_bps: proposal.proposed.rate_bps,
        cap: proposal.proposed.cap,
        effective_day: proposal.effective_day,
      }
    : null; // 未通过 → 不接收任何生效指令，费率表维持现状

  const current = { ...proposal.current };
  const sales = new Map();       // id -> 销售流水（保留原收据价格表）
  const entries = [];            // 逐票分录
  const periodTotals = new Map(); // 结算日 -> 当期应收（分）

  const addToPeriod = (day, delta) => {
    const period = terms.day_ends.find((d) => day <= d);
    if (period === undefined) throw new Error(`day ${day} 超出已知结算期`);
    periodTotals.set(period, (periodTotals.get(period) ?? 0) + delta);
  };

  for (const row of tape) {
    if (row.kind === 'sale') {
      const pre = terms.prebooked[row.id] ?? null;
      const table = tableAt(row.day, instruction, current, pre);
      const fee = feeOf(row.gross, table);
      const entry = {
        day: row.day,
        kind: 'sale',
        id: row.id,
        gross: row.gross,
        table: { ...table },
        source: pre ? 'prebooked-lock' : instruction && row.day >= instruction.effective_day ? `instruction:${instruction.proposalId}` : 'current',
        fee,
      };
      sales.set(row.id, entry);
      entries.push(entry);
      addToPeriod(row.day, fee);
    } else if (row.kind === 'refund') {
      const original = sales.get(row.ref);
      if (!original) throw new Error(`退款 ${row.id} 找不到原销售 ${row.ref}`);
      // 部分退款：释放「原收费」与「剩余金额按原收据价计算收费」之差
      const remainingGross = original.gross - row.gross;
      const feeAfter = feeOf(remainingGross, original.table); // 始终用原收据价
      const release = original.fee - feeAfter;
      const entry = {
        day: row.day,
        kind: 'refund',
        id: row.id,
        ref: row.ref,
        gross: row.gross,
        table: { ...original.table },
        source: `receipt:${original.id}`,
        release, // 冲回金额（按原收据价，而非退款当天的新价）
      };
      entries.push(entry);
      addToPeriod(row.day, -release);
    } else {
      throw new Error(`未知流水 kind=${row.kind}`);
    }
  }

  // 结算期应收单
  const invoices = terms.day_ends.map((d) => ({
    period_end_day: d,
    receivable_cents: periodTotals.get(d) ?? 0,
    settled: false, // 接班人可据此查当期欠款
  }));

  return {
    instruction, // null 表示本次没有生效指令
    entries,
    invoices,
    total_receivable_cents: invoices.reduce((s, i) => s + i.receivable_cents, 0),
  };
}

// 只拿商户账的接班人：载入交接包后继续办新单
export function handoverPack(ledger, terms) {
  return JSON.parse(
    JSON.stringify({ schema: 'merchant-ledger-v1', terms, ledger }),
  );
}

export function loadHandover(pack) {
  if (pack.schema !== 'merchant-ledger-v1') throw new Error('交接包版本不识别');
  return { terms: pack.terms, ledger: pack.ledger };
}
