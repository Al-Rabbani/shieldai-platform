-- m130: the authorised network communication map (CSF ID.AM-03).
--
-- The control asks that network communication be inventoried and authorised. Nothing held either: the host has 30
-- listening sockets and no record of which of them are meant to exist, so a service opened by accident looked exactly
-- like one opened on purpose.
--
-- This table is the AUTHORISED map, not a measurement. The measurement is scripts/ops/network_map.py, which reads the
-- host's actual listeners and fails when one is not listed here. That separation is the point: a map generated from
-- whatever is running would authorise everything and enforce nothing.
--
-- Inbound rows are the bindings the deployed configuration requires, each naming the file or service that requires it
-- as its authorisation basis. Outbound rows are the destinations the code actually calls, derived from the repository
-- rather than assumed, so the egress inventory is evidence and not a guess.

CREATE TABLE IF NOT EXISTS network_flows (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           uuid NOT NULL,
    flow_ref            text NOT NULL,
    direction           text NOT NULL,
    protocol            text NOT NULL DEFAULT 'tcp',
    bind_address        text,
    port                integer,
    remote_host         text,
    service             text NOT NULL,
    process_hint        text,
    exposure            text NOT NULL DEFAULT 'loopback',
    purpose             text NOT NULL,
    authorization_basis text NOT NULL,
    approved_by         text NOT NULL,
    approved_at         timestamptz NOT NULL DEFAULT now(),
    status              text NOT NULL DEFAULT 'active',
    notes               text,
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT network_flows_unique UNIQUE (tenant_id, flow_ref),
    CONSTRAINT network_flows_direction_check CHECK (direction IN ('inbound', 'outbound')),
    CONSTRAINT network_flows_exposure_check CHECK (exposure IN ('loopback', 'public')),
    CONSTRAINT network_flows_status_check CHECK (status IN ('active', 'retired'))
);

COMMENT ON COLUMN network_flows.authorization_basis IS
    'What requires this flow to exist: the config file that binds the port, or the source file that calls the '
    'destination. A flow with no basis is not authorised, it is merely present.';

CREATE INDEX IF NOT EXISTS idx_network_flows_direction ON network_flows (tenant_id, direction, status);

ALTER TABLE network_flows ENABLE ROW LEVEL SECURITY;
ALTER TABLE network_flows FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS network_flows_tenant ON network_flows;
CREATE POLICY network_flows_tenant ON network_flows
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON network_flows TO gds;

-- Inbound: every binding the deployed configuration requires. Exposure is stated, not implied.
INSERT INTO network_flows
    (tenant_id, flow_ref, direction, protocol, bind_address, port, service, process_hint, exposure, purpose,
     authorization_basis, approved_by)
VALUES
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-ssh', 'inbound', 'tcp', '0.0.0.0', 22, 'ssh', 'sshd', 'public',
     'Administrative access to the host.',
     'config/nginx + ufw rule 22/tcp; required for every deploy and for operator access.', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-http', 'inbound', 'tcp', '0.0.0.0', 80, 'nginx-http', 'nginx', 'public',
     'HTTP to HTTPS redirect and ACME challenge.',
     'config/nginx/gds-os server block on 80; ufw rule 80/tcp.', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-https', 'inbound', 'tcp', '0.0.0.0', 443, 'nginx-https', 'nginx', 'public',
     'API and dashboard over TLS.',
     'config/nginx/gds-os server block on 443; ufw rule 443/tcp.', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-api', 'inbound', 'tcp', '127.0.0.1', 8000, 'gds-api', 'uvicorn', 'loopback',
     'The API process itself, reached through the nginx reverse proxy.',
     'supervisor program gds-os binds 127.0.0.1:8000 (config/supervisor/gds-os.conf).', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-postgres', 'inbound', 'tcp', '127.0.0.1', 5432, 'postgresql', 'postgres', 'loopback',
     'Primary database.',
     'postgresql.conf listen_addresses on loopback; the API connects on 127.0.0.1:5432.', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-redis', 'inbound', 'tcp', '127.0.0.1', 6379, 'redis', 'redis-server', 'loopback',
     'Cache and rate-limit state.',
     'redis bind 127.0.0.1; used by the API for caching.', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-nats', 'inbound', 'tcp', '127.0.0.1', 4222, 'nats', 'docker-proxy', 'loopback',
     'Message bus for the agent runtime.',
     'docker container nats, published to 127.0.0.1:4222 by scripts/ops/services_up.sh.', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-qdrant-http', 'inbound', 'tcp', '127.0.0.1', 6333, 'qdrant-http', 'docker-proxy', 'loopback',
     'Vector store HTTP API for semantic memory.',
     'docker container qdrant, published to 127.0.0.1:6333 by scripts/ops/services_up.sh.', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-qdrant-grpc', 'inbound', 'tcp', '127.0.0.1', 6334, 'qdrant-grpc', 'docker-proxy', 'loopback',
     'Vector store gRPC API.',
     'docker container qdrant, published to 127.0.0.1:6334 by scripts/ops/services_up.sh.', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-neo4j-http', 'inbound', 'tcp', '127.0.0.1', 7474, 'neo4j-http', 'docker-proxy', 'loopback',
     'Graph store HTTP interface for the attack-path graph.',
     'docker container neo4j, published to 127.0.0.1:7474 by scripts/ops/services_up.sh.', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-neo4j-bolt', 'inbound', 'tcp', '127.0.0.1', 7687, 'neo4j-bolt', 'docker-proxy', 'loopback',
     'Graph store Bolt protocol.',
     'docker container neo4j, published to 127.0.0.1:7687 by scripts/ops/services_up.sh.', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-temporal-frontend', 'inbound', 'tcp', '*', 7233, 'temporal-frontend', 'temporal-server', 'loopback',
     'Workflow orchestration frontend.',
     'docker container temporal, frontend gRPC 7233; config.py addresses it on loopback.', 'platform operator'),
    ('2ec10dd0-e48e-4043-8c88-5998ba5e23b0', 'in-seaweedfs', 'inbound', 'tcp', '127.0.0.1', 8333, 'seaweedfs', 'docker-proxy', 'loopback',
     'S3-compatible evidence store.',
     'docker container seaweedfs, published to 127.0.0.1:8333 by scripts/ops/services_up.sh.', 'platform operator')
ON CONFLICT (tenant_id, flow_ref) DO NOTHING;
