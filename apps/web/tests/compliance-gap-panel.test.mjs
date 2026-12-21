/**
 * The gap panel lists history now, so it must not count it as current.
 *
 * compliance_gaps keeps a closed row so the record of a failure survives. A panel headed "Compliance
 * Gaps" that shows every status therefore reports a fixed control as an open gap, which is the same class
 * of lie as the empty list it replaced.
 */
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

const PAGE = new URL('../src/pages/dashboards/AuditCompliancePage.jsx', import.meta.url);

test('the gap panel defaults to open gaps only', async () => {
  const source = await readFile(PAGE, 'utf8');
  assert.match(source, /useState\("open"\)/, 'the panel does not default to open');
  assert.match(source, /gapStatus === "all" \|\| \(g\.status \|\| "open"\) === gapStatus/,
    'status is not part of the filter');
});

test('stale is offered as its own choice, not folded into resolved', async () => {
  const source = await readFile(PAGE, 'utf8');
  assert.match(source, /value="stale"/, 'a gap whose evidence stopped is indistinguishable from a fix');
  assert.match(source, /value="resolved"/);
});

test('the filter is applied and not merely rendered', async () => {
  const source = await readFile(PAGE, 'utf8');
  const filterBlock = source.slice(source.indexOf('const filteredGaps'), source.indexOf('}, [gaps'));
  assert.match(filterBlock, /statusMatch && searchMatch/,
    'a status dropdown that is not ANDed into the filter does nothing');
});
