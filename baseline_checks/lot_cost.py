from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]

PROGRAM = r"""import assert from 'node:assert/strict';
import { buildDesk, c } from './src/factory.js';

const desk = buildDesk();
desk.batches.buy({ batchId: 'JUNE-A', date: '2026-01-10', units: 4, unitCost: c(10), fee: 0 });
desk.batches.buy({ batchId: 'JUNE-B', date: '2026-03-02', units: 6, unitCost: c(6), fee: 0 });
desk.distributions.receiveCash({ date: '2026-05-03', amount: c(3), bankRef: 'FIRST-LEG', distributionRef: 'LESSON-D' });
desk.distributions.receiveCash({ date: '2026-05-04', amount: c(2), bankRef: 'SECOND-LEG', distributionRef: 'LESSON-D' });
const { record } = desk.distributions.bookDistribution({
  date: '2026-05-05', recordDate: '2026-04-01', distributionId: 'LESSON-D',
  totalAmount: c(5), perUnitOrdinary: c(0.2), perUnitRoc: c(0.3),
  receiptIds: ['R-001', 'R-002'],
});

const result = desk.disposals.sell({date: '2026-05-20', batchId: 'JUNE-A', unitsSold: 4,
  unitPrice: c(11), fee: c(0.4), bankRefIn: 'PROCEEDS', bankRefFee: 'FEE'});
assert.equal(desk.disposals.realizedGain('S-001').gain, c(4.8));
assert.ok(result);
console.log('old settled sale posts a net gain of 4.80 on the four units');
"""

if __name__ == "__main__":
    subprocess.run(["node", "--input-type=module", "-e", PROGRAM], cwd=ROOT, check=True)
