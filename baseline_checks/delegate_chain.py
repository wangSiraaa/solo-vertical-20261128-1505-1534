from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
subprocess.run(
    ["node", "--input-type=module", "-e", r"""
import assert from 'node:assert/strict';
import { loadHistory, loadProposal } from './src/engine.js';
import { buildSnapshot, representativeFor } from './src/snapshot.js';
import { resolveVoter } from './src/voting.js';
const history = loadHistory('fixtures/dao/history.csv');
const motion = loadProposal('fixtures/dao/proposal.json');
const snapshot = buildSnapshot(history, motion.snapshot);
const ballots = new Map([['B', 'no'], ['C', 'yes']]);
assert.equal(representativeFor(snapshot, motion.id, 'A'), 'C');
assert.equal(representativeFor(snapshot, 'different-motion', 'A'), 'B');
assert.equal(resolveVoter(snapshot, motion.id, 'A', ballots), 'C');
assert.equal(resolveVoter(snapshot, motion.id, 'B', ballots), 'B');
console.log('motion-specific delegation and direct ballots bind different voters');
"""],
    cwd=ROOT,
    check=True,
)
