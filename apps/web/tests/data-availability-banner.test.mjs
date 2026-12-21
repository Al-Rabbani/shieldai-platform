/**
 * A page must be able to tell a missing capability from a measured zero, and from a missing grant.
 *
 * The adapter publishes names, reasons and store-served names. The banner is the only place the app
 * says any of it out loud, so these tests hold the three together: a reason the platform can publish
 * without text here would reach a reader as a raw token, and a hardcoded count would go stale the way
 * the previous version's did ("491 names, 21 answered, 470 missing" was wrong within a day).
 */
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

const SRC = new URL('../src/', import.meta.url);
const REPO = new URL('../../../', import.meta.url);
const BANNER = new URL('components/platform/DataAvailabilityBanner.jsx', SRC);
const API = new URL('apps/api/gds_api/entity_read_api.py', REPO);
const ADAPTER = new URL('api/base44Client.js', SRC);

const strip = (t) => t.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

test('the banner reads all three of the adapter records', async () => {
  const text = await readFile(BANNER, 'utf8');
  assert.match(text, /import \{[^}]*unavailableEntities[^}]*\} from "@\/api\/base44Client"/);
  assert.match(text, /unavailableReasons/);
  assert.match(text, /storeServedEntities/);
  assert.match(text, /setReasons\(unavailableReasons\(\)\)/);
  assert.match(text, /setServed\(storeServedEntities\(\)\)/);
});

test('every ABSENCE reason the platform can publish has words in the banner', async () => {
  /* Only the 404 reasons reach the banner: a 404 becomes an empty list plus a recorded reason, while a
   * 400 is re-thrown as an error (asserted separately below). Splitting them matters - folding the two
   * together is how a filter failure would get filed as "this capability does not exist". */
  const api = await readFile(API, 'utf8');
  const published = new Set();
  for (const match of api.matchAll(/HTTPException\(\s*status\.HTTP_404_NOT_FOUND[\s\S]{0,120}?"reason":\s*"([a-z_]+)"/g)) {
    published.add(match[1]);
  }
  for (const match of api.matchAll(/return\s+None,\s*"([a-z_]+)"/g)) published.add(match[1]);
  // The adapter's own fallback when the platform refuses without stating a reason.
  const adapter = await readFile(ADAPTER, 'utf8');
  for (const match of adapter.matchAll(/return\s*'([a-z_]+)';/g)) published.add(match[1]);
  published.delete('served');

  assert.ok(published.size >= 3, `expected the API to publish reasons, found ${[...published]}`);

  const banner = await readFile(BANNER, 'utf8');
  const block = banner.slice(banner.indexOf('export const REASON_TEXT'), banner.indexOf('function reasonText'));
  const mapped = new Set([...block.matchAll(/^\s*([a-z_]+):/gm)].map((m) => m[1]));
  const missing = [...published].filter((reason) => !mapped.has(reason));
  assert.deepEqual(missing, [], `these reasons reach a page with no text: ${missing}`);
});

test('a 400 reason is re-thrown, never recorded as an absence', async () => {
  const api = await readFile(API, 'utf8');
  const badRequest = [...api.matchAll(/HTTPException\(\s*status\.HTTP_400_BAD_REQUEST[\s\S]{0,120}?"reason":\s*"([a-z_]+)"/g)]
    .map((m) => m[1]);
  assert.ok(badRequest.length >= 1, 'expected at least one 400 reason in the route');
  const adapter = await readFile(ADAPTER, 'utf8');
  // The store reader treats 404 as an absence and re-throws everything else.
  assert.match(adapter, /if \(error && error\.status === 404\)/);
  assert.match(adapter, /throw error;/);
});

test('an unrecognised reason is still visible rather than dropped', async () => {
  const banner = await readFile(BANNER, 'utf8');
  assert.match(banner, /unrecognised reason/);
});

test('the banner states no hardcoded entity count', async () => {
  const banner = await readFile(BANNER, 'utf8');
  for (const stale of ['491', '470']) {
    assert.ok(!banner.includes(stale), `the banner still quotes the stale figure ${stale}`);
  }
  // The counts it prints must come from the live records.
  assert.match(banner, /\{missing\.length\}/);
  assert.match(banner, /\{served\.length\}/);
});

test('the banner samples more than once, because store reads resolve after first paint', async () => {
  const banner = strip(await readFile(BANNER, 'utf8'));
  const delays = [...banner.matchAll(/\[([0-9,\s]+)\]\.map\(\(delay\)/g)];
  assert.equal(delays.length, 1, 'expected one timer list');
  const values = delays[0][1].split(',').map((v) => Number(v.trim())).filter(Boolean);
  assert.ok(values.length >= 2, `expected at least two samples, got ${values}`);
  assert.ok(Math.max(...values) >= 4000, 'the last sample must be late enough for a store read to land');
});
