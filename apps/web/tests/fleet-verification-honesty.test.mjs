/**
 * A page titled "Verified" must have a verification verdict to point at.
 *
 * FleetStatusPanel read GET /agents/fleet/status, which returns the role table and NO verification
 * field, and headed the panel "Verified backend fleet status". The verdict exists - workers_verified,
 * tool_execution_verified, unverified_reasons, verification_status - on GET /bridge/health, which the
 * adapter already maps as gdsRabbaniBridge and which no shipped component called. So the page asserted
 * a fact it never read.
 *
 * These tests hold the two ends together: the verdict comes from the route that publishes it, and a
 * failed read is "not reported", never "verified".
 */
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

const SRC = new URL('../src/', import.meta.url);
const PANEL = new URL('components/settings/FleetStatusPanel.jsx', SRC);
const ADAPTER = new URL('api/base44Client.js', SRC);
const BRIDGE = new URL('../../../apps/api/gds_api/bridge/super_agent_bridge.py', import.meta.url);

const flat = (t) => t.replace(/\s+/g, ' ');

test('the panel no longer asserts verification in its heading', async () => {
  const text = await readFile(PANEL, 'utf8');
  assert.ok(!text.includes('Verified backend fleet status'), 'the heading still claims verification it does not read');
  assert.match(text, /Backend fleet status/);
});

test('the verdict is read from the route that publishes it', async () => {
  const panel = await readFile(PANEL, 'utf8');
  assert.match(panel, /base44\.functions\.invoke\("gdsRabbaniBridge"/);
  assert.match(panel, /verification_status/);
  assert.match(panel, /unverified_reasons/);
  assert.match(panel, /reasoning_engine/);

  const adapter = await readFile(ADAPTER, 'utf8');
  assert.match(adapter, /gdsRabbaniBridge: \{ path: '\/bridge\/health', method: 'GET' \}/);
});

test('the route really publishes the fields the panel reads', async () => {
  const bridge = await readFile(BRIDGE, 'utf8');
  const health = bridge.slice(bridge.indexOf('async def bridge_health'), bridge.indexOf('async def bridge_agents') > 0 ? bridge.indexOf('async def bridge_agents') : bridge.length);
  for (const field of ['verification_status', 'workers_verified', 'tool_execution_verified', 'unverified_reasons', 'reasoning_engine']) {
    assert.ok(health.includes(`"${field}"`), `bridge_health does not publish ${field}`);
  }
  assert.ok(!/Depends|_verify_auth/.test(health.slice(0, 400)), 'bridge health must stay unauthenticated, or the panel cannot read it');
});

test('a failed read is not reported, never verified', async () => {
  const panel = flat(await readFile(PANEL, 'utf8'));
  assert.match(panel, /verdict: "not_reported"/);
  assert.match(panel, /did not answer, so no verification verdict is available/);
  // The only place the word verified may appear as a default is the closed set the route can publish.
  // Every hardcoded verdict in the component must be the absence one: the published values only ever
  // arrive from the payload, so a literal "verified" would be a claim with no read behind it.
  const defaults = [...new Set([...panel.matchAll(/verdict:\s*"([a-z_]+)"/g)].map((m) => m[1]))];
  assert.deepEqual(defaults, ['not_reported'], `unexpected hardcoded verdict(s): ${defaults}`);
});

test('the three published verdicts and the fallback all have a label and a style', async () => {
  const text = await readFile(PANEL, 'utf8');
  const styleBlock = text.slice(text.indexOf('const VERDICT_STYLE'), text.indexOf('function observedLabel'));
  for (const verdict of ['verified', 'partially_verified', 'unverified', 'not_reported']) {
    assert.ok(new RegExp(`\\b${verdict}:`).test(styleBlock), `no style or label for ${verdict}`);
  }
  const labelBlock = text.slice(text.indexOf('const VERDICT_LABEL'), text.indexOf('function observedLabel'));
  assert.match(labelBlock, /partially_verified: "partially verified"/);
});

test('the unverified reasons are shown, not summarised away', async () => {
  const panel = flat(await readFile(PANEL, 'utf8'));
  assert.match(panel, /verification\.reasons\.map/);
  assert.match(panel, /verification\.reasons\.length > 0/);
});
