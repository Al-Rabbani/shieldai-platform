/**
 * The forensic timeline asks for a date range and the newest first.
 *
 * The trail route takes its range as two named bounds (occurred_from/occurred_to), because the adapter's
 * operator vocabulary for store-served entities has none. Without the translation the page's
 * {occurred_at: {$gte, $lte}} went out as an object, matched nothing, and came back as an empty list that
 * reads as a quiet week rather than a broken filter.
 */
import assert from 'node:assert/strict';
import test from 'node:test';

const respond = (seen) => async (url, init) => {
  seen.push({ url: String(url), method: (init && init.method) || 'GET' });
  return { ok: true, status: 200, text: async () => JSON.stringify({ items: [], count: 0 }) };
};

test('a date range becomes two named bounds', async () => {
  const seen = [];
  globalThis.fetch = respond(seen);
  const { base44 } = await import('../src/api/base44Client.js');
  await base44.entities.EvidenceActivity.filter(
    { occurred_at: { $gte: '2026-12-01T00:00:00.000Z', $lte: '2026-12-21T23:59:59.000Z' } },
    '-occurred_at',
    200,
  );
  assert.equal(seen.length, 1);
  assert.match(seen[0].url, /occurred_from=2026-12-01/, 'the lower bound never reached the route');
  assert.match(seen[0].url, /occurred_to=2026-12-21/, 'the upper bound never reached the route');
  assert.doesNotMatch(seen[0].url, /occurred_at=|%5Bobject/, 'the operator object was sent verbatim');
});

test('a create posts to the trail and an update is refused in words', async () => {
  const seen = [];
  globalThis.fetch = respond(seen);
  const { base44 } = await import('../src/api/base44Client.js');
  await base44.entities.EvidenceActivity.create({ action: 'upload', evidence_title: 'x' });
  assert.equal(seen[0].method, 'POST');
  assert.match(seen[0].url, /\/api\/evidence\/activity$/);

  await assert.rejects(
    () => base44.entities.EvidenceActivity.update('abc', { action: 'delete' }),
    (error) => {
      assert.match(String(error.message), /append-only/i);
      assert.equal(seen.length, 1, 'a refused update must not reach the network');
      return true;
    },
  );
});
