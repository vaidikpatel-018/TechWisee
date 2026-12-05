"""Offline checks for rollback provenance dependencies and write guards."""

from contextlib import nullcontext
import unittest
from unittest.mock import MagicMock, patch

from sqlalchemy.dialects import postgresql

from backend.demo_migration import pipeline


class ProvenanceRollbackTests(unittest.TestCase):
    def setUp(self):
        self.run = pipeline.IngestionRun(id=1, source_id=2, run_key="seed-run", summary_json={})
        self.row = pipeline.FieldProvenance(
            id=3, source_id=2, created_by_run_id=1, ingestion_run_id=1,
            data_origin="demo", verification_status="unverified",
        )

    def _plan(self, *, incoming=0, lock=False):
        session = MagicMock()

        def execute(statement):
            result = MagicMock()
            column = statement.column_descriptions[0]
            if column["entity"] is pipeline.FieldProvenance:
                if column["name"] == "count":
                    result.scalar_one.return_value = incoming
                else:
                    result.scalars.return_value.all.return_value = [self.row]
            else:
                result.scalars.return_value.all.return_value = []
            return result

        session.execute.side_effect = execute
        return pipeline._analyze_rollback_plan(session, self.run, lock_rows=lock), session

    def test_owned_unlinked_provenance_is_eligible_and_locked_only_during_rollback(self):
        for lock in (False, True):
            with self.subTest(lock=lock):
                plan, session = self._plan(lock=lock)
                self.assertTrue(plan["can_rollback"])
                self.assertEqual(plan["eligible_deletions"]["field_provenance"], 1)
                sql = [str(call.args[0].compile(dialect=postgresql.dialect())) for call in session.execute.call_args_list]
                locked = [statement for statement in sql if "FOR UPDATE" in statement]
                if lock:
                    self.assertEqual(len(locked), 2)
                    self.assertIn("FROM product_variants", locked[0])
                    self.assertIn("FROM field_provenance", locked[1])
                else:
                    self.assertEqual(locked, [])

    def test_outgoing_supersession_and_wrong_source_block_rollback(self):
        self.row.superseded_by_id = 4
        self.row.source_id = 99
        plan, _ = self._plan()
        self.assertFalse(plan["can_rollback"])
        reasons = [b["reason"] for b in plan["blockers"]]
        self.assertTrue(any("supersession dependency" in reason for reason in reasons))
        self.assertTrue(any("modified or non-demo" in reason for reason in reasons))

    def test_incoming_external_supersession_blocks_rollback(self):
        plan, _ = self._plan(incoming=1)
        self.assertFalse(plan["can_rollback"])
        self.assertTrue(any("external provenance" in b["reason"] for b in plan["blockers"]))

    def test_blocked_plan_executes_no_delete(self):
        self.row.superseded_by_id = 4
        plan, _ = self._plan()
        session = self._attempt_rollback(plan, "supersession dependency")
        self.assertEqual(session.execute.call_count, 1)  # advisory lock only

    def test_unexpected_provenance_delete_count_aborts_before_other_deletes(self):
        plan, _ = self._plan(lock=True)
        session = self._attempt_rollback(plan, "ownership changed during rollback")
        self.assertEqual(session.execute.call_count, 2)
        delete = session.execute.call_args.args[0].compile(dialect=postgresql.dialect())
        self.assertIn("field_provenance.source_id", str(delete))
        self.assertIn("field_provenance.id IN", str(delete))
        self.assertIn("field_provenance.ingestion_run_id", str(delete))
        self.assertIn("field_provenance.superseded_by_id IS NULL", str(delete))

    def _attempt_rollback(self, plan, error):
        session = MagicMock()
        session.execute.return_value.rowcount = 0
        with (
            patch.object(pipeline, "resolve_migration_target_url"),
            patch.object(pipeline, "_managed_engine", return_value=nullcontext(object())),
            patch.object(pipeline, "Session", return_value=nullcontext(session)),
            patch.object(pipeline, "_validate_target_and_schema"),
            patch.object(pipeline, "_resolve_target_seed_run", return_value=self.run),
            patch.object(pipeline, "_analyze_rollback_plan", return_value=plan) as analyze,
            self.assertRaisesRegex(pipeline.RollbackRefusedError, error),
        ):
            pipeline.rollback_demo_migration(target_db="techwisee_test", run_key="seed-run", confirm_rollback=True)
        analyze.assert_called_once_with(session, self.run, lock_rows=True)
        self.assertIsNone(self.run.status)
        return session


if __name__ == "__main__":
    unittest.main()
