from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
subprocess.run(
    ["node", "--input-type=module", "-e", r"""
import assert from 'node:assert/strict';
import { loadHistory, loadProposal, loadTape, loadTerms, runScenario } from './src/engine.js';
const result = runScenario({
    events: loadHistory('fixtures/dao/history.csv'),
    proposal: loadProposal('fixtures/dao/proposal.json'),
    terms: loadTerms('fixtures/shop/terms.json'),
    tape: loadTape('fixtures/shop/tape.csv'),
    regime: 'snapshot',
});
assert.equal(result.tally.passed, true);
const shop = result.shop;
// Verify production settlement fields rather than recorded example output.

assert.deepEqual(shop.invoices.map(({ receivable_cents }) => receivable_cents), [6, 18, 6]);
console.log('three production invoice buckets total 30 cents');
"""],
    cwd=ROOT,
    check=True,
)
