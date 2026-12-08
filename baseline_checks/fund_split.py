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

assert.equal(record.totalAmount, c(5));
assert.equal(record.batchEffects.reduce((sum, row) => sum + row.ordinary, 0), c(2));
assert.equal(desk.batches.get('JUNE-A').rocApplied + desk.batches.get('JUNE-B').rocApplied, c(3));
console.log('old settlement accounts for 2 ordinary and 3 return of capital against actual cash 5');
"""

if __name__ == "__main__":
    subprocess.run(["node", "--input-type=module", "-e", PROGRAM], cwd=ROOT, check=True)
