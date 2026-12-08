import { buildDesk, printTitle, c, fmt } from '../src/factory.js';

/**
 * 标准账套：早批 B1 成本高、晚批 B2 成本低；另设 B3 演示超本金。
 * 每个实验都从同一套初始批次重放，保证互相对照时只有一个变量不同。
 */
function seedBatches(batches) {
  batches.buy({ batchId: 'B1-早批', date: '2026-01-10', units: 4, unitCost: c(10), fee: 0 }); // 原始 40.00
  batches.buy({ batchId: 'B2-晚批', date: '2026-03-02', units: 6, unitCost: c(6), fee: 0 }); // 原始 36.00
  batches.buy({ batchId: 'B3-小额', date: '2026-04-15', units: 2, unitCost: c(1.5), fee: 0 }); // 原始 3.00
}

/** 现金分配 D-001：实付 5.00，初构 2 普通 + 3 返还本金（每份 0.20 / 0.30） */
function receiveD001(dist) {
  // 汇款拆两次到账，先全部挂总账暂收
  dist.receiveCash({ date: '2026-05-03', amount: c(3), bankRef: 'BK-0503-A', distributionRef: 'D-001', note: '发行方汇款第一笔' });
  dist.receiveCash({ date: '2026-05-04', amount: c(2), bankRef: 'BK-0504-B', distributionRef: 'D-001', note: '发行方汇款第二笔' });
}

function bookD001(dist, status = 'FINAL', note = '') {
  return dist.bookDistribution({
    date: '2026-05-05',
    recordDate: '2026-04-01',
    distributionId: 'D-001',
    totalAmount: c(5),
    perUnitOrdinary: c(0.2),
    perUnitRoc: c(0.3),
    receiptIds: ['R-001', 'R-002'],
    status,
    note,
  });
}

// ---------------------------------------------------------------- 实验 0：基线
function runBaseline() {
  const desk = buildDesk();
  seedBatches(desk.batches);
  receiveD001(desk.distributions);
  bookD001(desk.distributions);
  return desk;
}

printTitle('实验 0｜基线：5.00 实付拆「普通收益 2.00 + 返还本金 3.00」，汇款分两笔、先挂总账');
{
  const desk = runBaseline();
  const { voucher } = desk.distributions.distributions.has('D-001')
    ? { voucher: desk.vouchers.byRef('D-001')[0] }
    : {};
  console.log(desk.vouchers.render(voucher));
  console.log('\n批次成本台账（资本返还优先压低尚余原始投入）：');
  console.table(desk.reports.batchLedger());
  console.log('银行流水（与对账单逐笔一致）：');
  console.table(desk.reports.bankStatement().map((r) => ({ 流水号: r.ref, 事件: r.type, 金额: r.amountText, 余额: r.balanceText })));
}

// ------------------------------------- 实验 1：发行方构成更正（退本金 → 全普通收益）
printTitle('实验 1｜发行方持原分配号 D-001 更正：3.00 改类为普通收益；同一笔钱，不新增付款');
{
  const desk = runBaseline();
  const before = desk.reports.distributionTrace('D-001');
  const { replacement, oldVoucherId } = desk.distributions.correctDistribution({
    distributionId: 'D-001',
    date: '2026-05-12',
    newPerUnitOrdinary: c(0.5),
    newPerUnitRoc: c(0),
    note: '发行方更正通知 CN-1：原认定退本金部分改列普通收益',
  });
  console.log(`旧联 ${oldVoucherId} 留痕，更正联 ${replacement.voucherId} 继承同一组银行流水 BK-0503-A/BK-0504-B`);
  console.log(desk.vouchers.render(replacement));
  const after = desk.reports.distributionTrace('D-001');
  console.log('\n追查链断言：', after.invariant);
  console.log('更正后批次成本已恢复原值（经济层回滚）：');
  console.table(desk.reports.batchLedger());
  console.log('更正前后银行流水条数不变（资金层零事件）：', desk.reports.bankStatement().length, '条');
  void before;
}

// ------------------------------------- 实验 2：旧卖单赚了多少——原持人指明卖早批 B1
printTitle('实验 2｜旧卖单 S-001：卖掉原持人指明的早批 B1（4 份，单价 11.00，费 0.40）');
function sellS001(desk, fee = c(0.4), status = 'FINAL', note = '') {
  return desk.disposals.sell({
    date: '2026-05-20',
    batchId: 'B1-早批',
    unitsSold: 4,
    unitPrice: c(11),
    fee,
    bankRefIn: 'BK-0520-IN',
    bankRefFee: 'BK-0520-FEE',
    status,
    note,
  });
}

{
  // 2a：原构成（含 3.00 返还本金）下卖出
  const base = runBaseline();
  const s1 = sellS001(base);
  console.log('— 2a 原构成下的收益联（B1 已被返还本金 1.20，生效成本 38.80）：');
  console.log(base.vouchers.render(s1.voucher));
  console.log('旧卖单赚了多少 →', base.disposals.realizedGain('S-001').explained);

  // 2b：只调整发行方对同一笔钱的构成，卖单一律不动，查原收益为什么改变
  const corrected = runBaseline();
  corrected.distributions.correctDistribution({
    distributionId: 'D-001',
    date: '2026-05-12',
    newPerUnitOrdinary: c(0.5),
    newPerUnitRoc: c(0),
    note: '先更正构成',
  });
  const s1b = sellS001(corrected);
  console.log('\n— 2b 更正后同一卖单（批次/份额/卖价/费用完全相同，成本恢复为 40.00）：');
  console.log(corrected.vouchers.render(s1b.voucher));
  const g1 = base.disposals.realizedGain('S-001');
  const g2 = corrected.disposals.realizedGain('S-001');
  console.log(`原收益改变原因：资本返还不再压低 B1 成本，生效成本 ${fmt(g1.costBasisUsed)} → ${fmt(g2.costBasisUsed)}，` +
    `已实现损益 ${fmt(g1.gain)} → ${fmt(g2.gain)}（差额 ${fmt(g2.gain - g1.gain)} 恰为 B1 原先承担的返还本金 1.20）`);
  console.log('两套账银行流水是否一致：',
    JSON.stringify(base.reports.bankStatement().map((r) => [r.ref, r.amountText])) ===
    JSON.stringify(corrected.reports.bankStatement().map((r) => [r.ref, r.amountText]))
      ? '一致（更正不产生任何资金事件）' : '不一致');

  // 2c：恢复原构成，换一批实际出售（晚批 B2）——现金记录一致而处置收益变
  const swapped = runBaseline();
  const s2 = swapped.disposals.sell({
    date: '2026-05-20', batchId: 'B2-晚批', unitsSold: 6, unitPrice: c(11), fee: c(0.4),
    bankRefIn: 'BK-0520-IN2', bankRefFee: 'BK-0520-FEE2',
  });
  console.log('\n— 2c 恢复原构成、改卖晚批 B2（同单价 11.00、同费率口径，毛价款 66.00）：');
  console.log(swapped.vouchers.render(s2.voucher));
  const g3 = swapped.disposals.realizedGain('S-001');
  console.log(`处置收益对比：卖早批 B1 损益 ${fmt(g1.gain)}（毛价款 44.00）vs 卖晚批 B2 损益 ${fmt(g3.gain)}（毛价款 66.00）；` +
    `费用同为 0.40，批次不同导致生效成本与损益不同`);

  // 2d：只改费用（仍卖 B1）
  const feeOnly = runBaseline();
  const s1f = sellS001(feeOnly, c(1.0));
  const g4 = feeOnly.disposals.realizedGain('S-001');
  console.log(`\n— 2d 同批同价仅把费用 0.40 改为 1.00：毛价款流水仍 44.00，费用流水变为 1.00，损益 ${fmt(g4.gain)}，` +
    `收益联 ${s1f.voucher.voucherId}`);
}

// ------------------------------------- 实验 3：资本返还超出剩余投入 → 另项收益
printTitle('实验 3｜小额批次 B3：返还本金超过尚余投入，超出部分算另项收益（成本不允许为负）');
{
  const desk = buildDesk();
  desk.batches.buy({ batchId: 'B3-小额', date: '2026-04-15', units: 2, unitCost: c(1.25), fee: 0 }); // 原始 2.50
  desk.distributions.receiveCash({ date: '2026-06-01', amount: c(4), bankRef: 'BK-0601-C', distributionRef: 'D-002' });
  const { voucher } = desk.distributions.bookDistribution({
    date: '2026-06-02', recordDate: '2026-05-31', distributionId: 'D-002',
    totalAmount: c(4), perUnitOrdinary: c(0.5), perUnitRoc: c(1.5),
    receiptIds: ['R-001'],
    note: 'B3 原始投入仅 2.50：每份返还 1.50 × 2 份 = 3.00 申请额，本金只够压 2.50，超出 0.50 转另项收益',
  });
  console.log(desk.vouchers.render(voucher));
  console.log('B3 台账：', desk.reports.batchLedger().find((b) => b.batchId === 'B3-小额'));
  console.table(desk.reports.invariants());
}

// ------------------------------------- 实验 4：年末跨日（12-31 → 01-02）
printTitle('实验 4｜年末：现金已到、最终构成明早才给；另有不涉及分红的处置联到期');
function seedYearEnd(desk) {
  desk.batches.buy({ batchId: 'B4-年末批', date: '2026-10-01', units: 4, unitCost: c(10), fee: 0 }); // 40.00
  desk.batches.buy({ batchId: 'B5-次批', date: '2026-10-20', units: 2, unitCost: c(8), fee: 0 }); // 16.00
  // 12-30 发行方汇款 9.00 到账（合并一笔），最终构成未给
  desk.distributions.receiveCash({ date: '2026-12-30', amount: c(9), bankRef: 'BK-1230-D', distributionRef: 'D-004' });
}

function runYearEnd(policy) {
  const desk = buildDesk();
  seedYearEnd(desk);

  let d4;
  if (policy === 'A') {
    // 方案 A：按暂列构成出具可订正分配联（全记普通收益，每份 1.50 / 0.00）
    d4 = desk.distributions.bookDistribution({
      date: '2026-12-31', recordDate: '2026-12-29', distributionId: 'D-004',
      totalAmount: c(9), perUnitOrdinary: c(1.5), perUnitRoc: c(0),
      receiptIds: ['R-001'], status: 'PROVISIONAL',
      note: '方案A：暂列构成出具可订正分配联，现金已入客户待付',
    });
  } else {
    // 方案 B：现金暂存总账，不签分配联、不动批次成本，等定类
    d4 = { voucher: null, record: desk.distributions.parkPending({
      date: '2026-12-31', recordDate: '2026-12-29', distributionId: 'D-004',
      totalAmount: c(9), receiptIds: ['R-001'],
      note: '方案B：现金暂存总账，定类后才签收益联',
    }) };
  }

  // 同日卖出 B4（4 份，单价 12，费 0.50），等正式收益联 → 暂列处置联
  const s3 = desk.disposals.provisionalSell({
    date: '2026-12-31', batchId: 'B4-年末批', unitsSold: 4, unitPrice: c(12), fee: c(0.5),
    bankRefIn: 'BK-1231-IN', bankRefFee: 'BK-1231-FEE',
  });

  // 不涉及分红的处置联到期：卖 B5，正常齐证，今天直接签正式联（入口保留）
  const s4 = desk.disposals.sell({
    date: '2026-12-31', batchId: 'B5-次批', unitsSold: 2, unitPrice: c(9), fee: c(0.2),
    bankRefIn: 'BK-1231-IN2', bankRefFee: 'BK-1231-FEE2',
    note: '不涉及分红，正常齐证即签正式联',
  });

  return { desk, d4, s3, s4 };
}

for (const policy of ['A', 'B']) {
  console.log(`\n———————————— 方案 ${policy} ————————————`);
  const { desk, d4, s3, s4 } = runYearEnd(policy);
  const d4VoucherText = d4.voucher ? d4.voucher.voucherId : '（未签发，现金暂存总账）';
  console.log(`12-31 签出：分配联 ${d4VoucherText}、暂列处置联 ${s3.voucher.voucherId}、正式处置联 ${s4.voucher.voucherId}`);
  console.log(`暂列处置联口径：${desk.disposals.realizedGain('S-001').explained}`);
  console.log(`不涉分红的正式联：${desk.disposals.realizedGain('S-002').explained}`);
  if (policy === 'B') {
    console.log('12-31 总账暂收余额：', fmt(desk.ledger.balances('cash').get('资金层·暂收待分类') ?? 0),
      '（方案 B 的 9.00 尚未解挂）');
  }

  // 01-02 最终构成到达：每份普通 0.50、返还本金 1.00
  if (policy === 'A') {
    desk.distributions.correctDistribution({
      distributionId: 'D-004', date: '2027-01-02',
      newPerUnitOrdinary: c(0.5), newPerUnitRoc: c(1),
      note: '最终构成通知 CN-2（原分配号 D-004），银行流水 BK-1230-D 不变',
    });
  } else {
    // 方案 B：此刻才定类、一次性签正式分配联（没有暂列联需要取代）
    desk.distributions.classifyPending({
      date: '2027-01-02', distributionId: 'D-004',
      perUnitOrdinary: c(0.5), perUnitRoc: c(1),
      note: '最终构成通知 CN-2 到达，暂存现金定类，直接签正式联',
    });
  }
  const restated = desk.disposals.finalizeProvisional({
    saleId: 'S-001', date: '2027-01-02',
    note: '最终构成到达后续办：B4 承担返还本金 4.00，卖单与流水不动',
  });
  console.log(`01-02 续办：处置损益 ${fmt(restated.oldGain)} → ${fmt(restated.sale.gain)}（订正 ${fmt(restated.delta)}），无新银行流水`);

  const pkg = desk.reports.clientPackage();
  console.log('\n客户拿到的时序（同一组跨日流水）：');
  console.table(pkg.timeline.map((t) => ({
    日期: t.date, 收益联: t.voucherId, 类型: t.kind, 关联号: t.ref, 状态: t.status, 现金: t.cashTotal, 流水: t.bankRefs.join('+'),
  })));
  console.log('需更正或续办的记录：');
  console.table(pkg.followUps);
  console.log('不变量检查：');
  console.table(desk.reports.invariants());
}

printTitle('全局追查依据（任一数字可沿 银行流水→事件→登记批次→收益联 追查）');
{
  const desk = runBaseline();
  sellS001(desk);
  console.log('分配 D-001 追查：');
  console.log(JSON.stringify(desk.reports.distributionTrace('D-001'), null, 2));
  console.log('卖出 S-001 追查：');
  console.log(JSON.stringify(desk.reports.saleTrace('S-001'), null, 2));
  console.log('不变量：');
  console.table(desk.reports.invariants());
}
