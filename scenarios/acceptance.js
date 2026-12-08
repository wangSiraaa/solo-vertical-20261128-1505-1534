import { buildDesk, fmt } from '../src/factory.js';
import { c } from '../src/money.js';

/**
 * 外来验收入口：换一笔面额、换批号，持一份「新的结算通知」端到端跑通。
 *
 * 用法：
 *   node scenarios/acceptance.js --face 12 --batch BA-验收批 --units 3 --unit-cost 4 \
 *       --ordinary 0.5 --roc 2 --notice N-2026-07
 *
 * 结算通知字段（notice）：面额 = 普通收益 + 申请返还本金；
 * 程序独立校验「通知构成之和必须等于银行实收面额」，不等就拒绝。
 */
function parseArgs(argv) {
  const args = {};
  for (let i = 2; i < argv.length; i += 2) args[argv[i].replace(/^--/, '')] = argv[i + 1];
  return {
    face: Number(args.face ?? 8),
    batchId: args.batch ?? 'BA-验收批',
    units: Number(args.units ?? 4),
    unitCost: Number('unit-cost' in args ? args['unit-cost'] : 3),
    perUnitOrdinary: Number(args.ordinary ?? 0.5),
    perUnitRoc: Number(args.roc ?? 1.5),
    notice: args.notice ?? 'N-默认通知',
    bankRef: args.bank ?? 'BK-验收-001',
  };
}

const p = parseArgs(process.argv);
console.log('================ 外来验收：新结算通知 ================');
console.log('通知参数：', p);

const desk = buildDesk();

// 1) 验收方新建批次（批号、成本完全由通知方指定）
desk.batches.buy({
  batchId: p.batchId, date: '2026-07-01', units: p.units, unitCost: c(p.unitCost), fee: 0,
});
const originalCost = desk.batches.get(p.batchId).originalCost;
console.log(`\n[1] 新建批次 ${p.batchId}：${p.units} 份，原始投入 ${fmt(originalCost)}`);

// 2) 持通知到银行核对面额，一笔汇款合并到账并暂存总账
const face = c(p.face);
desk.distributions.receiveCash({
  date: '2026-07-05', amount: face, bankRef: p.bankRef, distributionRef: 'D-验收',
  note: `${p.notice} 面额汇款`,
});
console.log(`[2] 银行实收 ${fmt(face)}（流水 ${p.bankRef}），先挂暂收待分类`);

// 3) 独立校验通知构成：每份构成 × 份额之和必须等于面额
const noticeOrdinary = c(p.perUnitOrdinary) * p.units;
const noticeRoc = c(p.perUnitRoc) * p.units;
if (noticeOrdinary + noticeRoc !== face) {
  console.error(`[拒绝] 通知构成 ${fmt(noticeOrdinary)} + ${fmt(noticeRoc)} = ${fmt(noticeOrdinary + noticeRoc)} ≠ 银行面额 ${fmt(face)}`);
  process.exit(1);
}
console.log(`[3] 通知校验通过：普通收益 ${fmt(noticeOrdinary)} + 申请返还本金 ${fmt(noticeRoc)} = 面额 ${fmt(face)}`);

// 4) 按通知入账（ROC 触顶自动转另项收益）
const { voucher, record } = desk.distributions.bookDistribution({
  date: '2026-07-06', recordDate: '2026-07-04', distributionId: 'D-验收',
  totalAmount: face, perUnitOrdinary: c(p.perUnitOrdinary), perUnitRoc: c(p.perUnitRoc),
  receiptIds: ['R-001'], note: `${p.notice} 入账`,
});
console.log('\n[4] 出具分配收益联：');
console.log(desk.vouchers.render(voucher));

// 5) 验收方再下一张卖出通知，验证处置收益联
const sellUnits = p.units;
const unitPrice = c(p.unitCost + 2);
const { voucher: saleVoucher, sale } = desk.disposals.sell({
  date: '2026-07-10', batchId: p.batchId, unitsSold: sellUnits, unitPrice, fee: c(0.3),
  bankRefIn: 'BK-验收-IN', bankRefFee: 'BK-验收-FEE', note: `${p.notice} 附带卖出指令`,
});
console.log('\n[5] 卖出处置收益联：');
console.log(desk.vouchers.render(saleVoucher));

// 6) 追查与不变量
console.log('\n[6] 分配号 D-验收 追查链：');
console.log(JSON.stringify(desk.reports.distributionTrace('D-验收'), null, 2));
console.log('[7] 卖出号追查：', JSON.stringify(desk.reports.saleTrace(sale.saleId), null, 2));
console.log('[8] 银行对账单：');
console.table(desk.reports.bankStatement().map((r) => ({ 流水: r.ref, 事件: r.type, 金额: r.amountText, 余额: r.balanceText })));
console.log('[9] 不变量：');
console.table(desk.reports.invariants());
const allPass = desk.reports.invariants().every((x) => x.ok === 'PASS');
console.log(allPass ? '\n验收结论：全部 PASS，端到端跑通。' : '\n验收结论：存在 FAIL，拒绝签收。');
process.exit(allPass ? 0 : 1);
