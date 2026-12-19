import unittest
import uuid
from unittest.mock import AsyncMock

from sqlalchemy.dialects import postgresql

from gds_api.defensive_handoffs import record_triage_handoff


class DefensiveHandoffTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = AsyncMock()
        self.context = {
            "tenant_id": uuid.uuid4(), "mission_id": uuid.uuid4(), "task_id": uuid.uuid4(),
        }
        self.result = {
            "success": True, "tool": "triage_finding", "status": "open",
            "severity": "critical", "finding_id": "123",
            "title": "Source title must stay out of the handoff",
        }

    async def test_defensive_review_is_durable_and_retry_safe(self):
        for _ in range(2):
            await record_triage_handoff(self.db, **self.context, result=self.result)
        first, second = [
            call.args[0].compile(dialect=postgresql.dialect())
            for call in self.db.execute.await_args_list
        ]
        self.assertIn("ON CONFLICT (id) DO NOTHING", str(first))
        self.assertEqual(first.params, second.params)
        for key, value in self.context.items():
            self.assertEqual(first.params[key], value)
        self.assertEqual(first.params["sender_agent"], "blue_team")
        self.assertEqual(first.params["recipient_agent"], "incident_response")
        self.assertEqual(first.params["payload"], {"finding_id": 123, "severity": "critical"})
        self.db.commit.assert_not_awaited()

    async def test_ignores_unsuccessful_low_priority_or_unrecognised_results(self):
        for invalid in (
            {"success": False}, {"severity": "medium"}, {"status": "resolved"},
            {"tool": "list_open_findings"}, {"finding_id": True}, {"finding_id": "9" * 20},
        ):
            with self.subTest(invalid=invalid):
                await record_triage_handoff(self.db, **self.context, result=self.result | invalid)
        self.db.execute.assert_not_awaited()
