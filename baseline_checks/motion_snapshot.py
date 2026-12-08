from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
subprocess.run(
    ["node", "--input-type=module", "-e", r"""
import assert from 'node:assert/strict';
import { loadHistory, loadProposal } from './src/engine.js';
import { buildSnapshot } from './src/snapshot.js';
import { tally } from './src/voting.js';
const history = loadHistory('fixtures/dao/history.csv');
const motion = loadProposal('fixtures/dao/proposal.json');
const snapshot = buildSnapshot(history, motion.snapshot);
const result = tally(snapshot, motion, history);
assert.equal(snapshot.balances.get('A'), 3);
assert.equal(buildSnapshot(history, 4).balances.get('A'), 1);
assert.deepEqual([result.yes, result.no, result.expressed, result.passed], [4, 2, 6, true]);
console.log('issue-height holdings keep vote weights 4–2 after later transfer');
"""],
    cwd=ROOT,
    check=True,
)
