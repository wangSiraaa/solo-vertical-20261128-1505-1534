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

const oldFlows = desk.reports.bankStatement().map(({ref, amount}) => [ref, amount]);
const { replacement } = desk.distributions.correctDistribution({distributionId: 'LESSON-D',
  date: '2026-05-12', newPerUnitOrdinary: c(0.5), newPerUnitRoc: c(0)});
assert.deepEqual(desk.reports.bankStatement().map(({ref, amount}) => [ref, amount]), oldFlows);
assert.equal(replacement.cashTotal, c(5));
assert.equal(desk.batches.get('JUNE-A').remainingCost, c(40));
console.log('old legitimate reclassification leaves two bank settlements and total cash 5');
"""

if __name__ == "__main__":
    subprocess.run(["node", "--input-type=module", "-e", PROGRAM], cwd=ROOT, check=True)
