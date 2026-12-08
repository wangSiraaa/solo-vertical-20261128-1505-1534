import { Ledger } from '../src/ledger.js';
import { BatchRegistry } from '../src/batches.js';
import { VoucherRegistry } from '../src/vouchers.js';
import { DistributionDesk } from '../src/distributions.js';
import { DisposalDesk } from '../src/disposal.js';
import { Reconciliation } from '../src/reconcile.js';
import { c, fmt } from '../src/money.js';

/** 组装一套完整账柜 */
export function buildDesk() {
  const ledger = new Ledger();
  const batches = new BatchRegistry(ledger);
  const vouchers = new VoucherRegistry(ledger);
  const distributions = new DistributionDesk(ledger, batches, vouchers);
  const disposals = new DisposalDesk(ledger, batches, vouchers);
  const reports = new Reconciliation(ledger, batches, distributions, disposals, vouchers);
  return { ledger, batches, vouchers, distributions, disposals, reports };
}

export function printTitle(t) {
  console.log('\n' + '='.repeat(78));
  console.log(t);
  console.log('='.repeat(78));
}

export { c, fmt };
