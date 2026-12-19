"""Bot assurance reads existing tenant records and preserves registry identity."""

import unittest
import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock

from fastapi import HTTPException
from sqlalchemy.dialects import postgresql

from gds_api.agents.registry import AGENT_REGISTRY
from gds_api.agents_router import _to_agent_out, get_bot_operations
from gds_api.security import CurrentUser


class BotOperationsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.user = CurrentUser(
            user_id=uuid.uuid4(),
            tenant_id=uuid.uuid4(),
            email="operator@example.org",
            role_id=uuid.uuid4(),
            role_name="operator",
            permissions=["missions:read"],
        )

    def test_bot_names_keep_registry_identity_and_declared_access(self):
        bots = [_to_agent_out(manifest) for manifest in AGENT_REGISTRY.values()]
        self.assertEqual(len({bot.bot_display_name for bot in bots}), len(AGENT_REGISTRY))
        for bot in bots:
            manifest = AGENT_REGISTRY[bot.name]
            self.assertTrue(bot.bot_display_name.endswith(" Bot"))
            self.assertEqual(bot.id, manifest.id)
            self.assertEqual(bot.stable_key, manifest.stable_key)
            self.assertEqual(bot.tool_names, list(manifest.tool_names))
            self.assertEqual(bot.approval_policy, manifest.approval_policy)

    async def test_evidence_queries_are_tenant_and_bot_scoped(self):
        now = datetime.now(UTC)
        task_id, mission_id, decision_id = (uuid.uuid4() for _ in range(3))
        db = AsyncMock()
        task = dict(id=task_id, mission_id=mission_id, status="awaiting_approval", created_at=now)
        decision = dict(
            id=decision_id, mission_id=mission_id, decision="REQUIRE_APPROVAL",
            execution_status=None, decided_at=now,
        )
        evidence = [Mock() for _ in range(3)]
        for mock, row in zip(evidence, (task, decision, None), strict=True):
            mock.mappings.return_value.first.return_value = row
        db.execute.side_effect = [Mock(), *evidence]

        result = await get_bot_operations("blue_team", self.user, db)

        self.assertEqual(result.latest_task.id, task_id)
        self.assertIsNone(result.latest_decision.execution_status)
        self.assertIsNone(result.latest_message)
        binding, *queries = db.execute.await_args_list
        self.assertEqual(binding.args[1], {"tid": str(self.user.tenant_id)})
        for call in queries:
            query = call.args[0].compile(dialect=postgresql.dialect())
            self.assertIn(self.user.tenant_id, query.params.values())
            self.assertIn("blue_team", query.params.values())
            self.assertIn(".tenant_id =", str(query))
            self.assertIn("LIMIT", str(query))
        self.assertNotIn("decision_trace", str(queries[1].args[0]))
        self.assertNotIn("payload", str(queries[2].args[0]))

    async def test_unknown_bot_does_not_query_the_database(self):
        db = AsyncMock()
        with self.assertRaises(HTTPException) as error:
            await get_bot_operations("unknown_bot", self.user, db)
        self.assertEqual(error.exception.status_code, 404)
        db.execute.assert_not_awaited()
