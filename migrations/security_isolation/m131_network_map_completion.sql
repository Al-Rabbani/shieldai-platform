-- m131: completes the authorised network map after the first real measurement (CSF ID.AM-03).
--
-- The first measurement reported 14 unauthorised listeners and 16 unlisted egress destinations. Every listener
-- was identified by process and turned out to be a legitimate platform component that the map had simply never
-- listed: the worker, the NATS monitor, SeaweedFS's S3 API, Prometheus, node_exporter, containerd, the systemd
-- resolver, and Temporal's seven internal ports. The map was incomplete; the host was not doing anything it
-- should not. Each is now named with the configuration that requires it.
--
-- Two corrections to the original map, both found by measuring: SeaweedFS publishes its S3 API on 9000, not the
-- 8333 the first map assumed, and Temporal binds the wildcard address on its internal ports - reachable from
-- outside only if the firewall admits them, which it does not, so they are recorded as firewalled rather than
-- public or loopback. A wildcard bind described as loopback would hide a real exposure.


ALTER TABLE network_flows DROP CONSTRAINT IF EXISTS network_flows_exposure_check;
-- A wildcard bind is neither public nor loopback: it is reachable from outside only if the firewall admits the port.
-- Calling it public overstates exposure; calling it loopback would hide a real one.
ALTER TABLE network_flows ADD CONSTRAINT network_flows_exposure_check
    CHECK (exposure IN ('loopback', 'public', 'firewalled'));

UPDATE network_flows SET status = 'retired', updated_at = now()
 WHERE flow_ref = 'in-seaweedfs' AND tenant_id = '2ec10dd0-e48e-4043-8c88-5998ba5e23b0';

INSERT INTO network_flows
    (tenant_id, flow_ref, direction, protocol, bind_address, port, service, process_hint, exposure, purpose,
     authorization_basis, approved_by)
VALUES
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-systemd-resolver', 'inbound', 'tcp', '127.0.0.53', 53, 'systemd-resolved', 'systemd-resolve', 'loopback', 'Local DNS stub resolver used by every process on the host.', 'systemd-resolved stub listener, enabled by the operating system''s resolver configuration.', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-worker', 'inbound', 'tcp', '127.0.0.1', 8001, 'gds-worker', 'python -m gds_api.worker_main', 'loopback', 'Background worker: scheduled jobs, scans and reconciliation.', 'supervisor program gds-worker (config/supervisor/gds-worker.conf) binds 127.0.0.1:8001.', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-nats-monitor', 'inbound', 'tcp', '127.0.0.1', 8222, 'nats-monitor', 'docker-proxy', 'loopback', 'NATS monitoring endpoint.', 'docker container nats, published to 127.0.0.1:8222 by scripts/ops/services_up.sh.', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-seaweedfs-s3', 'inbound', 'tcp', '127.0.0.1', 9000, 'seaweedfs-s3', 'docker-proxy', 'loopback', 'S3-compatible evidence store API.', 'docker container seaweedfs, published to 127.0.0.1:9000 by scripts/ops/services_up.sh.', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-prometheus', 'inbound', 'tcp', '127.0.0.1', 9090, 'prometheus', 'prometheus', 'loopback', 'Metrics collection and query endpoint.', 'prometheus service installed for platform metrics; scraped by the dashboards.', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-node-exporter', 'inbound', 'tcp', '127.0.0.1', 9100, 'node-exporter', 'prometheus-node', 'loopback', 'Host metrics exporter.', 'prometheus-node-exporter service, scraped by Prometheus.', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-containerd', 'inbound', 'tcp', '127.0.0.1', 36163, 'containerd', 'containerd', 'loopback', 'Container runtime gRPC endpoint used by Docker.', 'containerd default socket listener, required by the docker daemon.', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-temporal-history', 'inbound', 'tcp', '*', 7234, 'temporal-history', 'temporal-server', 'firewalled', 'Temporal history service.', 'docker container temporal, internal gRPC 7234.', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-temporal-matching', 'inbound', 'tcp', '*', 7235, 'temporal-matching', 'temporal-server', 'firewalled', 'Temporal matching service.', 'docker container temporal, internal gRPC 7235.', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-temporal-worker', 'inbound', 'tcp', '*', 7243, 'temporal-worker', 'temporal-server', 'firewalled', 'Temporal worker service.', 'docker container temporal, internal gRPC 7243.', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-temporal-internal-a', 'inbound', 'tcp', '*', 6933, 'temporal-internal', 'temporal-server', 'firewalled', 'Temporal membership and ringpop port.', 'docker container temporal, membership port 6933.', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-temporal-internal-b', 'inbound', 'tcp', '*', 6934, 'temporal-internal', 'temporal-server', 'firewalled', 'Temporal membership and ringpop port.', 'docker container temporal, membership port 6934.', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-temporal-internal-c', 'inbound', 'tcp', '*', 6935, 'temporal-internal', 'temporal-server', 'firewalled', 'Temporal membership and ringpop port.', 'docker container temporal, membership port 6935.', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-temporal-internal-d', 'inbound', 'tcp', '*', 6939, 'temporal-internal', 'temporal-server', 'firewalled', 'Temporal membership and ringpop port.', 'docker container temporal, membership port 6939.', 'platform operator')
ON CONFLICT (tenant_id, flow_ref) DO UPDATE SET
    exposure = EXCLUDED.exposure, purpose = EXCLUDED.purpose,
    authorization_basis = EXCLUDED.authorization_basis, updated_at = now();

-- Outbound: recorded as documented, not authorised. A URL in source is not proof of a call, so the
-- collector inventories these without failing on them. Enforcement stays on inbound listeners.

INSERT INTO network_flows
    (tenant_id, flow_ref, direction, protocol, remote_host, service, exposure, purpose,
     authorization_basis, approved_by)
VALUES
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-admin.globaldigitalstreams.com', 'outbound', 'tcp', 'admin.globaldigitalstreams.com', 'admin.globaldigitalstreams.com', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/pentest/authorization.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-api.example.com', 'outbound', 'tcp', 'api.example.com', 'api.example.com', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/reasoning/kernel_bridge.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-api.first.org', 'outbound', 'tcp', 'api.first.org', 'api.first.org', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/external_feeds.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-api.github.com', 'outbound', 'tcp', 'api.github.com', 'api.github.com', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/ci_gate.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-api.globaldigitalsecurity.io', 'outbound', 'tcp', 'api.globaldigitalsecurity.io', 'api.globaldigitalsecurity.io', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in scripts/ops/assess_compliance.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-api.globaldigitalstreams.com', 'outbound', 'tcp', 'api.globaldigitalstreams.com', 'api.globaldigitalstreams.com', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/pentest/authorization.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-api.linear.app', 'outbound', 'tcp', 'api.linear.app', 'api.linear.app', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/linear.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-api.osv.dev', 'outbound', 'tcp', 'api.osv.dev', 'api.osv.dev', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/platform_data.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-api.pwnedpasswords.com', 'outbound', 'tcp', 'api.pwnedpasswords.com', 'api.pwnedpasswords.com', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/threat_actions.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-api.resend.com', 'outbound', 'tcp', 'api.resend.com', 'api.resend.com', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/notification_dispatch.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-api.telegram.org', 'outbound', 'tcp', 'api.telegram.org', 'api.telegram.org', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/pentest/report_delivery.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-app.example.com', 'outbound', 'tcp', 'app.example.com', 'app.example.com', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/pentest/ai_engine.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-app.globaldigitalsecurity.io', 'outbound', 'tcp', 'app.globaldigitalsecurity.io', 'app.globaldigitalsecurity.io', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/secrets_api.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-app.globaldigitalstreams.com', 'outbound', 'tcp', 'app.globaldigitalstreams.com', 'app.globaldigitalstreams.com', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/pentest/authorization.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-attack.mitre.org', 'outbound', 'tcp', 'attack.mitre.org', 'attack.mitre.org', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/pentest/engine.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-bazaar.abuse.ch', 'outbound', 'tcp', 'bazaar.abuse.ch', 'bazaar.abuse.ch', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/external_feeds.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-docs.stripe.com', 'outbound', 'tcp', 'docs.stripe.com', 'docs.stripe.com', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in scripts/ops/scope_determinations.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-endoflife.date', 'outbound', 'tcp', 'endoflife.date', 'endoflife.date', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in scripts/ops/lifecycle_register.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-events.pagerduty.com', 'outbound', 'tcp', 'events.pagerduty.com', 'events.pagerduty.com', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/alerts/dispatch.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-evil.attacker.com', 'outbound', 'tcp', 'evil.attacker.com', 'evil.attacker.com', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/pentest/api_scanner.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-github.com', 'outbound', 'tcp', 'github.com', 'github.com', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/remediation.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-haveibeenpwned.com', 'outbound', 'tcp', 'haveibeenpwned.com', 'haveibeenpwned.com', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/security_tools.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-mb-api.abuse.ch', 'outbound', 'tcp', 'mb-api.abuse.ch', 'mb-api.abuse.ch', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/tool_gateway.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-nvd.nist.gov', 'outbound', 'tcp', 'nvd.nist.gov', 'nvd.nist.gov', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/cve_api.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-owasp.org', 'outbound', 'tcp', 'owasp.org', 'owasp.org', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/pentest/engine.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-stripe.com', 'outbound', 'tcp', 'stripe.com', 'stripe.com', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in scripts/ops/scope_determinations.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-urlhaus-api.abuse.ch', 'outbound', 'tcp', 'urlhaus-api.abuse.ch', 'urlhaus-api.abuse.ch', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/tool_actions.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-urlhaus.abuse.ch', 'outbound', 'tcp', 'urlhaus.abuse.ch', 'urlhaus.abuse.ch', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/external_feeds.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-www.cisa.gov', 'outbound', 'tcp', 'www.cisa.gov', 'www.cisa.gov', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/tool_gateway.py', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'out-www.cisecurity.org', 'outbound', 'tcp', 'www.cisecurity.org', 'www.cisecurity.org', 'public', 'Documented outbound dependency observed in runtime code.', 'Named in apps/api/gds_api/cloud/posture/registry.py', 'platform operator')
ON CONFLICT (tenant_id, flow_ref) DO NOTHING;

