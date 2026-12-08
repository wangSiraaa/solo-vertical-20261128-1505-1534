import { test } from 'node:test';
import assert from 'node:assert/strict';
import { buildDesk, c, fmt } from '../src/factory.js';

function seed(desk) {
  desk.batches.buy({ batchId: 'B1', date: '2026-01-10', units: 4, unitCost: c(10), fee: 0 });
  desk.batches.buy({ batchId: 'B2', date: '2026-03-02', units: 6, unitCost: c(6), fee: 0 });
}

function receiveAndBook(desk, { status = 'FINAL', note = '' } = {}) {
  desk.distributions.receiveCash({ date: '2026-05-03', amount: c(3), bankRef: 'BK-A', distributionRef: 'D-001' });
  desk.distributions.receiveCash({ date: '2026-05-04', amount: c(2), bankRef: 'BK-B', distributionRef: 'D-001' });
  return desk.distributions.bookDistribution({
    date: '2026-05-05', recordDate: '2026-04-01', distributionId: 'D-001',
    totalAmount: c(5), perUnitOrdinary: c(0.2), perUnitRoc: c(0.3),
    receiptIds: ['R-001', 'R-002'], status, note,
  });
}

test('实付拆分：普通收益与资本返还按份额入账，ROC 优先压低批次剩余投入', () => {
  const desk = buildDesk();
  seed(desk);
  const { record } = receiveAndBook(desk);
  assert.equal(record.totalAmount, c(5));
  const b1 = desk.batches.get('B1');
  const b2 = desk.batches.get('B2');
  assert.equal(b1.remainingCost, c(38.8)); // 40 - 1.20
  assert.equal(b2.remainingCost, c(34.2)); // 36 - 1.80
  assert.equal(b1.rocApplied, c(1.2));
  assert.equal(b2.rocApplied, c(1.8));
  // 普通收益合计 2.00
  const ordinary = record.batchEffects.reduce((a, e) => a + e.ordinary, 0);
  assert.equal(ordinary, c(2));
});

test('汇款可拆两笔、先留总账，解挂前暂收有余额、解挂后清零', () => {
  const desk = buildDesk();
  seed(desk);
  desk.distributions.receiveCash({ date: '2026-05-03', amount: c(3), bankRef: 'BK-A', distributionRef: 'D-001' });
  desk.distributions.receiveCash({ date: '2026-05-04', amount: c(2), bankRef: 'BK-B', distributionRef: 'D-001' });
  assert.equal(desk.ledger.balances('cash').get('资金层·暂收待分类'), -c(5));
  desk.distributions.bookDistribution({
    date: '2026-05-05', recordDate: '2026-04-01', distributionId: 'D-001',
    totalAmount: c(5), perUnitOrdinary: c(0.2), perUnitRoc: c(0.3),
    receiptIds: ['R-001', 'R-002'],
  });
  assert.equal(desk.ledger.balances('cash').get('资金层·暂收待分类') ?? 0, 0);
});

test('登记日决定有份者：登记日后买入的批次不参与分配', () => {
  const desk = buildDesk();
  seed(desk);
  desk.batches.buy({ batchId: 'B3-LATE', date: '2026-04-20', units: 2, unitCost: c(5), fee: 0 });
  const { record } = receiveAndBook(desk);
  assert.deepEqual(record.batchEffects.map((e) => e.batchId).sort(), ['B1', 'B2']);
  assert.equal(desk.batches.get('B3-LATE').rocApplied, 0);
});

test('构成更正：同一笔钱总额不变、银行流水零新增，批次成本回滚后重做', () => {
  const desk = buildDesk();
  seed(desk);
  receiveAndBook(desk);
  const flowsBefore = desk.reports.bankStatement().map((r) => [r.ref, r.amount]);
  const eventsBefore = desk.ledger.events.length;
  const { replacement } = desk.distributions.correctDistribution({
    distributionId: 'D-001', date: '2026-05-12',
    newPerUnitOrdinary: c(0.5), newPerUnitRoc: c(0), note: '改类',
  });
  const flowsAfter = desk.reports.bankStatement().map((r) => [r.ref, r.amount]);
  assert.deepEqual(flowsAfter, flowsBefore); // 资金层无新事件
  assert.ok(desk.ledger.events.slice(eventsBefore).every((e) => e.entries.every((x) => x.layer === 'econ')));
  assert.equal(desk.batches.get('B1').remainingCost, c(40));
  assert.equal(replacement.cashTotal, c(5));
  assert.deepEqual(replacement.bankRefs, ['BK-A', 'BK-B']);
});

test('更正不会给客户多打款：新旧联现金合计相等且都等于银行实收', () => {
  const desk = buildDesk();
  seed(desk);
  receiveAndBook(desk);
  desk.distributions.correctDistribution({
    distributionId: 'D-001', date: '2026-05-12',
    newPerUnitOrdinary: c(0.5), newPerUnitRoc: c(0),
  });
  const trace = desk.reports.distributionTrace('D-001');
  assert.match(trace.invariant, /^PASS/);
  const bankTotal = desk.reports.bankStatement().filter((r) => r.ref.startsWith('BK-')).reduce((a, r) => a + r.amount, 0);
  assert.equal(bankTotal, c(5));
});

test('资本返还超出剩余投入：成本封底为 0，超出部分计另项收益', () => {
  const desk = buildDesk();
  desk.batches.buy({ batchId: 'B3', date: '2026-04-15', units: 2, unitCost: c(1.25), fee: 0 });
  desk.distributions.receiveCash({ date: '2026-06-01', amount: c(4), bankRef: 'BK-C', distributionRef: 'D-002' });
  const { record } = desk.distributions.bookDistribution({
    date: '2026-06-02', recordDate: '2026-05-31', distributionId: 'D-002',
    totalAmount: c(4), perUnitOrdinary: c(0.5), perUnitRoc: c(1.5), receiptIds: ['R-001'],
  });
  const ef = record.batchEffects[0];
  assert.equal(ef.rocAbsorbed, c(2.5));
  assert.equal(ef.rocExcess, c(0.5));
  assert.equal(desk.batches.get('B3').remainingCost, 0);
});

test('旧卖单损益随生效成本变化：更正构成后同一卖单收益改变，卖单与流水不动', () => {
  const mk = () => {
    const d = buildDesk();
    seed(d);
    receiveAndBook(d);
    return d;
  };
  const a = mk();
  a.disposals.sell({
    date: '2026-05-20', batchId: 'B1', unitsSold: 4, unitPrice: c(11), fee: c(0.4),
    bankRefIn: 'BK-IN', bankRefFee: 'BK-FEE',
  });
  const gainBefore = a.disposals.realizedGain('S-001').gain;
  assert.equal(gainBefore, c(4.8));

  const b = mk();
  b.distributions.correctDistribution({
    distributionId: 'D-001', date: '2026-05-12',
    newPerUnitOrdinary: c(0.5), newPerUnitRoc: c(0),
  });
  b.disposals.sell({
    date: '2026-05-20', batchId: 'B1', unitsSold: 4, unitPrice: c(11), fee: c(0.4),
    bankRefIn: 'BK-IN', bankRefFee: 'BK-FEE',
  });
  const gainAfter = b.disposals.realizedGain('S-001').gain;
  assert.equal(gainAfter, c(3.6));
  assert.equal(gainBefore - gainAfter, c(1.2)); // 差额恰为 B1 承担的 ROC
  // 卖单冻结字段一致
  assert.deepEqual(
    JSON.stringify(b.reports.saleTrace('S-001').orderFrozen),
    JSON.stringify(a.reports.saleTrace('S-001').orderFrozen)
  );
});

test('换批出售或只改费用：现金口径按流水变化，处置损益不同', () => {
  const mk = () => {
    const d = buildDesk();
    seed(d);
    receiveAndBook(d);
    return d;
  };
  const early = mk();
  early.disposals.sell({
    date: '2026-05-20', batchId: 'B1', unitsSold: 4, unitPrice: c(11), fee: c(0.4),
    bankRefIn: 'BK-IN', bankRefFee: 'BK-F1',
  });
  const late = mk();
  late.disposals.sell({
    date: '2026-05-20', batchId: 'B2', unitsSold: 6, unitPrice: c(11), fee: c(0.4),
    bankRefIn: 'BK-IN2', bankRefFee: 'BK-F2',
  });
  assert.notEqual(
    early.disposals.realizedGain('S-001').gain,
    late.disposals.realizedGain('S-001').gain
  );
  const feeOnly = mk();
  feeOnly.disposals.sell({
    date: '2026-05-20', batchId: 'B1', unitsSold: 4, unitPrice: c(11), fee: c(1),
    bankRefIn: 'BK-IN', bankRefFee: 'BK-F3',
  });
  assert.equal(feeOnly.disposals.realizedGain('S-001').gain, c(4.2));
});

test('年末方案A：暂列联可订正，最终构成到达后旧联留痕、新联无新增现金', () => {
  const desk = buildDesk();
  desk.batches.buy({ batchId: 'B4', date: '2026-10-01', units: 4, unitCost: c(10), fee: 0 });
  desk.batches.buy({ batchId: 'B5', date: '2026-10-20', units: 2, unitCost: c(8), fee: 0 });
  desk.distributions.receiveCash({ date: '2026-12-30', amount: c(9), bankRef: 'BK-D4', distributionRef: 'D-004' });
  desk.distributions.bookDistribution({
    date: '2026-12-31', recordDate: '2026-12-29', distributionId: 'D-004',
    totalAmount: c(9), perUnitOrdinary: c(1.5), perUnitRoc: 0,
    receiptIds: ['R-001'], status: 'PROVISIONAL',
  });
  desk.disposals.provisionalSell({
    date: '2026-12-31', batchId: 'B4', unitsSold: 4, unitPrice: c(12), fee: c(0.5),
    bankRefIn: 'BK-S3', bankRefFee: 'BK-S3F',
  });
  const cashEventsBefore = desk.ledger.events.filter((e) => e.entries.some((x) => x.layer === 'cash')).length;
  desk.distributions.correctDistribution({
    distributionId: 'D-004', date: '2027-01-02',
    newPerUnitOrdinary: c(0.5), newPerUnitRoc: c(1),
  });
  const restated = desk.disposals.finalizeProvisional({ saleId: 'S-001', date: '2027-01-02' });
  const cashEventsAfter = desk.ledger.events.filter((e) => e.entries.some((x) => x.layer === 'cash')).length;
  assert.equal(cashEventsAfter, cashEventsBefore);
  assert.equal(restated.sale.gain, c(11.5)); // 47.50 - (40.00 - 4.00)
  assert.equal(restated.delta, c(4));
  const follow = desk.vouchers.followUps().map((f) => f.voucherId).sort();
  assert.deepEqual(follow, ['VD-001', 'VS-001']);
});

test('年末方案B：现金暂存不签联，定类后一次性出正式联；不涉分红的处置联当天即可签', () => {
  const desk = buildDesk();
  desk.batches.buy({ batchId: 'B4', date: '2026-10-01', units: 4, unitCost: c(10), fee: 0 });
  desk.batches.buy({ batchId: 'B5', date: '2026-10-20', units: 2, unitCost: c(8), fee: 0 });
  desk.distributions.receiveCash({ date: '2026-12-30', amount: c(9), bankRef: 'BK-D4', distributionRef: 'D-004' });
  desk.distributions.parkPending({
    date: '2026-12-31', recordDate: '2026-12-29', distributionId: 'D-004',
    totalAmount: c(9), receiptIds: ['R-001'],
  });
  assert.equal(desk.vouchers.byRef('D-004').length, 0); // 当天没有分配联
  // 正常齐证入口保留：不涉分红的处置联直接签正式（B5 只卖 1 份，留 1 份在手头寸）
  const { voucher } = desk.disposals.sell({
    date: '2026-12-31', batchId: 'B5', unitsSold: 1, unitPrice: c(9), fee: c(0.2),
    bankRefIn: 'BK-S4', bankRefFee: 'BK-S4F',
  });
  assert.equal(voucher.status, 'FINAL');
  // B4 当天卖完，次日定类仍按冻结快照归属
  desk.disposals.sell({
    date: '2026-12-31', batchId: 'B4', unitsSold: 4, unitPrice: c(12), fee: c(0.5),
    bankRefIn: 'BK-S3', bankRefFee: 'BK-S3F',
  });
  const { voucher: formal } = desk.distributions.classifyPending({
    date: '2027-01-02', distributionId: 'D-004',
    perUnitOrdinary: c(0.5), perUnitRoc: c(1),
  });
  assert.equal(formal.status, 'FINAL');
  // B4 已售罄：ROC 4.00 全额挂账；B5 仍持有 1 份：2.00 ROC 正常压低剩余成本
  assert.equal(desk.batches.get('B4').rocPendingOnSold, c(4));
  assert.equal(desk.batches.get('B5').rocApplied, c(2));
});

test('售罄后才到达的资本返还挂账，续办处置联时承接且不重复计损益', () => {
  const desk = buildDesk();
  desk.batches.buy({ batchId: 'B4', date: '2026-10-01', units: 4, unitCost: c(10), fee: 0 });
  desk.batches.buy({ batchId: 'B5', date: '2026-10-20', units: 2, unitCost: c(8), fee: 0 });
  desk.distributions.receiveCash({ date: '2026-12-30', amount: c(9), bankRef: 'BK-D4', distributionRef: 'D-004' });
  desk.distributions.parkPending({
    date: '2026-12-31', recordDate: '2026-12-29', distributionId: 'D-004',
    totalAmount: c(9), receiptIds: ['R-001'],
  });
  // 当天把 B4 全部卖出（暂列联）
  desk.disposals.provisionalSell({
    date: '2026-12-31', batchId: 'B4', unitsSold: 4, unitPrice: c(12), fee: c(0.5),
    bankRefIn: 'BK-S3', bankRefFee: 'BK-S3F',
  });
  assert.equal(desk.batches.get('B4').remainingUnits, 0);
  // 次日定类：每份 ROC 1.00；B4 的 4.00 落在已售罄批次上全额挂账，B5 的 2.00 正常压成本
  desk.distributions.classifyPending({
    date: '2027-01-02', distributionId: 'D-004',
    perUnitOrdinary: c(0.5), perUnitRoc: c(1),
  });
  assert.equal(desk.batches.get('B4').rocPendingOnSold, c(4));
  const restated = desk.disposals.finalizeProvisional({ saleId: 'S-001', date: '2027-01-02' });
  assert.equal(restated.sale.gain, c(11.5)); // 47.50 - 36.00
  assert.equal(desk.batches.get('B4').rocPendingOnSold, 0); // 已承接清零
  desk.reports.invariants().forEach((i) => assert.equal(i.ok, 'PASS', i.name));
});

test('双层账簿恒平衡，且银行净流水始终等于客户待付余额', () => {
  const desk = buildDesk();
  seed(desk);
  receiveAndBook(desk);
  desk.disposals.sell({
    date: '2026-05-20', batchId: 'B1', unitsSold: 4, unitPrice: c(11), fee: c(0.4),
    bankRefIn: 'BK-IN', bankRefFee: 'BK-FEE',
  });
  desk.reports.invariants().forEach((i) => assert.equal(i.ok, 'PASS', i.name));
});

test('金额全程整数单位记账，分摊尾差由最后批次兜底且总额闭合', () => {
  const desk = buildDesk();
  desk.batches.buy({ batchId: 'X1', date: '2026-01-01', units: 3, unitCost: c(7), fee: 0 });
  desk.batches.buy({ batchId: 'X2', date: '2026-01-02', units: 3, unitCost: c(7), fee: 0 });
  desk.distributions.receiveCash({ date: '2026-02-01', amount: c(1), bankRef: 'BK-T', distributionRef: 'D-T' });
  // 1.00 全作普通收益、按 6 份分摊（每份 0.1666…），最后批次兜底
  const { record } = desk.distributions.bookDistribution({
    date: '2026-02-02', recordDate: '2026-01-31', distributionId: 'D-T',
    totalAmount: c(1), perUnitOrdinary: c(1) / 6, perUnitRoc: 0, receiptIds: ['R-001'],
  });
  const sum = record.batchEffects.reduce((a, e) => a + e.ordinary, 0);
  assert.equal(sum, c(1)); // 尾差兜底后闭合
  assert.ok(desk.ledger.events.every((e) => e.entries.every((x) => Number.isInteger(x.amount))));
});

test('收益联追查链：每张联的银行流水号都能在真实流水中找到', () => {
  const desk = buildDesk();
  seed(desk);
  receiveAndBook(desk);
  desk.disposals.sell({
    date: '2026-05-20', batchId: 'B1', unitsSold: 4, unitPrice: c(11), fee: c(0.4),
    bankRefIn: 'BK-IN', bankRefFee: 'BK-FEE',
  });
  const trace = desk.reports.saleTrace('S-001');
  const allRefs = new Set(desk.reports.bankStatement().map((r) => r.ref));
  trace.bankRefs.forEach((ref) => assert.ok(allRefs.has(ref)));
  assert.equal(trace.realized.gain, fmt(c(4.8))); // saleTrace 输出的是格式化字符串
});
