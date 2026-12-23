/**
 * A FAILED READ MUST NOT WEAR AN EMPTY RESULT'S CLOTHES.
 *
 * Fifty-one pages wrap their reads in .catch(() => []) and render "no rows" from it. That is fine for an optional
 * panel and a false statement for a required one: a 500, a timeout or a connection that never opened then looks
 * exactly like a measured zero, which in a security product is the difference between "0 open critical findings"
 * and "we cannot see open critical findings".
 *
 * The adapter sees every request before that catch does, so it records a failed GET and the platform banner states
 * it. A 404 from the store route is NOT a failure: it is a stated absence with its own reason, which the banner
 * already reports on its own line.
 */
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

const ADAPTER = new URL('../src/api/base44Client.js', import.meta.url);
const BANNER = new URL('../src/components/platform/DataAvailabilityBanner.jsx', import.meta.url);

const respond = (status, payload) => ({
  ok: status >= 200 && status < 300,
  status,
  text: async () => JSON.stringify(payload ?? {}),
});

async function adapter() {
  const mod = await import('../src/api/base44Client.js');
  mod.clearFailedReads();
  return mod;
}

test('a 500 on a read is recorded and still thrown', async () => {
  const mod = await adapter();
  globalThis.fetch = async () => respond(500, { detail: 'the planner is unavailable' });
  await assert.rejects(() => mod.base44.entities.Incident.list('-created_date', 10), /planner is unavailable/);
  const failures = mod.failedReads();
  assert.equal(failures.length, 1, 'a swallowed 500 must still leave a record');
  assert.equal(failures[0].status, 500);
  assert.match(failures[0].detail, /planner is unavailable/);
});

test('a transport failure with no response is recorded as no response, not as a status', async () => {
  const mod = await adapter();
  globalThis.fetch = async () => { throw new TypeError('Failed to fetch'); };
  await assert.rejects(() => mod.base44.entities.Incident.list('-created_date', 10), /could not be sent/);
  const [failure] = mod.failedReads();
  assert.equal(failure.status, null, 'a request that never completed has no HTTP status');
  assert.match(failure.detail, /Failed to fetch/);
});

test('a 404 from the store route is an absence with a reason, never a failure', async () => {
  const mod = await adapter();
  globalThis.fetch = async () => respond(404, { detail: { reason: 'no_tenant_scoped_store' } });
  const rows = await mod.base44.entities.IncidentTimeline.list('-occurred_at', 10);
  assert.deepEqual(rows, [], 'an absence is still an empty list');
  assert.deepEqual(mod.failedReads(), [], 'a stated absence must not also be filed as a fault');
  assert.equal(mod.unavailableReasons().IncidentTimeline, 'no_tenant_scoped_store');
});

test('a failed write is not filed as a failed read', async () => {
  const mod = await adapter();
  globalThis.fetch = async () => respond(503, { detail: 'read only' });
  await assert.rejects(() => mod.base44.entities.Notification.create({ title: 'x' }));
  assert.deepEqual(mod.failedReads(), [], 'the registry is about reads showing as empty, not about writes');
});

test('one route failing twice is one record, so a polling page cannot flood the banner', async () => {
  const mod = await adapter();
  globalThis.fetch = async () => respond(502, { detail: 'bad gateway' });
  for (let i = 0; i < 3; i += 1) {
    await mod.base44.entities.Incident.list('-created_date', 10).catch(() => []);
  }
  assert.equal(mod.failedReads().length, 1);
});

test('the banner states a failure separately from an absence', async () => {
  const banner = await readFile(BANNER, 'utf8');
  assert.match(banner, /import \{[^}]*failedReads[^}]*\} from "@\/api\/base44Client"/);
  assert.match(banner, /setFailed\(failedReads\(\)\)/);
  assert.match(banner, /because the request failed, not because there is nothing to show/);
  /* The two conditions are independent: a page with no refused names and a failed read must still say so. */
  assert.match(banner, /if \(missing\.length === 0 && failed\.length === 0\) return null;/);
  /* And the collapsed marker keeps the fault visible rather than hiding it behind a click. */
  assert.match(banner, /reads? failed/);
});

test('the banner refreshes on the adapter event, not only on its timers', async () => {
  const banner = await readFile(BANNER, 'utf8');
  assert.match(banner, /addEventListener\("gds:read-failure", onFailure\)/);
  assert.match(banner, /removeEventListener\("gds:read-failure", onFailure\)/);
});
