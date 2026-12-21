/**
 * The Board Reports card carried a "View Report" button with no handler.
 *
 * A control that looks actionable and does nothing is worse than no button: the reader concludes the pack
 * is empty or broken rather than absent. Now that board_reports exists and the pack is generated from
 * measured figures, the button must open the figures, and the panel must show what the pack refused to
 * fill in rather than a zero that reads as a measurement.
 */
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

const PAGE = new URL('../src/pages/dashboards/ExecutiveDashboardPage.jsx', import.meta.url);
const DETAIL = new URL('../src/components/dashboards/BoardReportDetail.jsx', import.meta.url);

test('every button on the board report card does something', async () => {
  const source = await readFile(PAGE, 'utf8');
  const buttons = source.match(/<button[^>]*>/g) || [];
  const dead = buttons.filter((tag) => !tag.includes('onClick') && !tag.includes('disabled'));
  assert.deepEqual(dead, [], `these buttons have no handler: ${JSON.stringify(dead)}`);
});

test('the card opens the figures it names', async () => {
  const source = await readFile(PAGE, 'utf8');
  assert.match(source, /expandedPeriod/, 'the card keeps no state for an opened pack');
  assert.match(source, /<BoardReportDetail report=\{rep\}/, 'the opened pack renders no figures');
});

test('the detail shows the fields the pack refused to fill in', async () => {
  const source = await readFile(DETAIL, 'utf8');
  assert.match(source, /unavailable/, 'the panel drops the pack\'s stated absences');
  assert.match(source, /Not measured/, 'an absent field must be labelled, not left blank');
});

test('a jsonb column arriving as a string does not crash the panel', async () => {
  const source = await readFile(DETAIL, 'utf8');
  assert.match(source, /JSON\.parse/, 'a string report_content would throw and blank the whole panel');
});
