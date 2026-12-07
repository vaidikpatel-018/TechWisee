"""Offline regression coverage for destructive PostgreSQL test fixtures."""

from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from sqlalchemy.engine import URL

from backend.db.config import load_dotenv_file
import postgres_test_safety as safety
import run_offline
import test_postgres_integration_step4b as step4b
import test_postgres_integration_step4c as step4c
import test_postgres_parity_step5a as step5a


def _url(role=safety.MIGRATOR, **overrides):
    fields = dict(
        drivername="postgresql+psycopg",
        username=role,
        password="placeholder",
        host="127.0.0.1",
        port=5432,
        database=safety.TEST_DATABASE,
    )
    fields.update(overrides)
    return URL.create(**fields)


_SERVER = ("127.0.0.1/32", 5432, datetime(2026, 12, 5, tzinfo=timezone.utc), 16385)


def _connection(database=safety.TEST_DATABASE, role=safety.MIGRATOR, identity=_SERVER):
    connection = MagicMock()
    cursor = connection.cursor.return_value.__enter__.return_value
    cursor.fetchone.return_value = (database, role, role, *identity)
    return connection, cursor


class PostgresTestSafetyTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"PGHOSTADDR": "", "PGSERVICE": ""})
        env.start()
        self.addCleanup(env.stop)

    def test_unset_test_url_skips_without_a_connection_attempt(self):
        with (
            patch.dict(sys._xoptions, {safety.POSTGRES_TEST_MODE: "live"}),
            patch.object(safety, "load_test_database_url", return_value=None),
            patch.object(safety, "create_engine") as engine,
        ):
            with self.assertRaises(unittest.SkipTest):
                safety.load_verified_test_database()
        engine.assert_not_called()

    def test_dotenv_cannot_activate_any_live_fixture(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, clear=True), patch.dict(sys._xoptions, clear=True):
            dotenv = Path(tmp) / ".env"
            dotenv.write_text(
                f"TECHWISEE_TEST_DATABASE_URL={_url().render_as_string(hide_password=False)}\n"
                "TECHWISEE_POSTGRES_TESTS=live\n",
                encoding="utf-8",
            )
            load_dotenv_file(dotenv)
            self.assertIn("TECHWISEE_TEST_DATABASE_URL", os.environ)
            with (
                patch.object(safety, "load_test_database_url") as load,
                patch.object(safety, "_probe") as probe,
            ):
                for suite in (step4b.Step4BPostgresIntegrationTests, step4c.Step4CDemoMigrationIntegrationTests,
                              step5a.PostgresParityStep5ATests):
                    with self.subTest(suite=suite.__name__), self.assertRaisesRegex(unittest.SkipTest, "-X"):
                        suite.setUpClass()
            load.assert_not_called()
            probe.assert_not_called()

    def test_deliberate_opt_in_runs_existing_preflight(self):
        with (
            patch.dict(sys._xoptions, {safety.POSTGRES_TEST_MODE: "live"}),
            patch.object(safety, "load_test_database_url", return_value=_url(database="techwisee")),
            patch.object(safety, "_probe") as probe,
            self.assertRaisesRegex(safety.UnsafeTestDatabaseError, "exact database name"),
        ):
            safety.load_verified_test_database()
        probe.assert_not_called()

    def test_explicit_offline_runner_overrides_live_flag_and_blocks_driver(self):
        import psycopg

        def inspect_discovery(*args, **kwargs):
            self.assertEqual(os.environ["TECHWISEE_STORAGE_BACKEND"], "memory")
            self.assertEqual(os.environ["TECHWISEE_TEST_DATABASE_URL"], "")
            with self.assertRaises(unittest.SkipTest):
                safety.load_verified_test_database()
            for connect in (psycopg.connect, psycopg.Connection.connect, psycopg.AsyncConnection.connect):
                with self.subTest(connect=connect), self.assertRaisesRegex(AssertionError, "Offline tests cannot"):
                    connect()
            return unittest.TestSuite()

        with (
            patch.dict(sys._xoptions, {safety.POSTGRES_TEST_MODE: "live"}),
            patch.dict(os.environ, {"TECHWISEE_STORAGE_BACKEND": "postgres", "TECHWISEE_TEST_DATABASE_URL": "fixture"}),
            patch.object(unittest.defaultTestLoader, "discover", side_effect=inspect_discovery),
            patch.object(unittest, "TextTestRunner") as runner,
        ):
            runner.return_value.run.return_value.wasSuccessful.return_value = True
            self.assertEqual(run_offline.main([]), 0)
            self.assertEqual(sys._xoptions[safety.POSTGRES_TEST_MODE], "live")
            self.assertEqual(os.environ["TECHWISEE_STORAGE_BACKEND"], "postgres")

    def test_exact_database_name_required_even_with_legacy_override(self):
        with patch.dict(os.environ, {"TECHWISEE_ALLOW_TEST_DB_RESET": "1"}), patch.object(safety, "create_engine") as engine:
            for name in ("techwisee", "test", "techwisee_test_backup", "TECHWISEE_TEST", None):
                with self.subTest(database=name), self.assertRaisesRegex(safety.UnsafeTestDatabaseError, "exact database name"):
                    safety.VerifiedTestDatabase(_url(database=name))
        engine.assert_not_called()

    def test_routing_overrides_and_implicit_hosts_are_rejected(self):
        unsafe_urls = [
            _url(host=None),
            _url(host="host-a,host-b"),
            _url(query={"host": "other-server"}),
            _url(query={"hostaddr": "127.0.0.2"}),
            _url(query={"service": "other-server"}),
            _url(query={"dbname": "techwisee"}),
        ]
        with patch.object(safety, "create_engine") as engine:
            for index, url in enumerate(unsafe_urls):
                with self.subTest(case=index), self.assertRaises(safety.UnsafeTestDatabaseError):
                    safety.VerifiedTestDatabase(url)
            with patch.dict(os.environ, {"PGHOSTADDR": "127.0.0.2"}):
                with self.assertRaises(safety.UnsafeTestDatabaseError):
                    safety.VerifiedTestDatabase(_url())
        engine.assert_not_called()

    def test_role_host_and_port_mismatches_fail_before_connecting(self):
        with patch.object(safety, "create_engine") as engine:
            with self.assertRaisesRegex(safety.UnsafeTestDatabaseError, "different PostgreSQL host or port"):
                safety.VerifiedTestDatabase(_url(), read_only_url=_url(safety.READ_ONLY, host="other-server"))
            with self.assertRaisesRegex(safety.UnsafeTestDatabaseError, "different PostgreSQL host or port"):
                safety.VerifiedTestDatabase(_url(), ingest_url=_url(safety.INGEST, port=5433))
            with self.assertRaisesRegex(safety.UnsafeTestDatabaseError, "must use the techwisee_ingest role"):
                safety.VerifiedTestDatabase(_url(), ingest_url=_url())
        engine.assert_not_called()

    def test_preflight_queries_actual_database_and_role_using_only_select(self):
        for row_changes, message in (
            ({"database": "techwisee"}, "not techwisee_test"),
            ({"role": safety.INGEST}, "role is not techwisee_migrator"),
            ({"identity": (None, *_SERVER[1:])}, "Could not establish"),
        ):
            with self.subTest(row_changes=row_changes):
                conn, cursor = _connection(**row_changes)
                with patch.object(safety, "create_engine") as create_engine:
                    engine = create_engine.return_value
                    engine.raw_connection.return_value = conn
                    with self.assertRaisesRegex(safety.UnsafeTestDatabaseError, message):
                        safety.VerifiedTestDatabase(_url())
                cursor.execute.assert_called_once()
                query = cursor.execute.call_args.args[0].strip()
                self.assertTrue(query.startswith("SELECT pg_catalog.current_database()"))
                conn.rollback.assert_called_once()
                conn.close.assert_called_once()
                engine.dispose.assert_called_once()

    def test_matching_role_urls_connect_only_to_the_disposable_database(self):
        admin_url = _url()
        ro_url = _url(safety.READ_ONLY, port=None, database="techwisee")
        ingest_url = _url(safety.INGEST, database="techwisee")
        with patch.object(safety, "_probe", return_value=_SERVER) as probe:
            target = safety.VerifiedTestDatabase(admin_url, read_only_url=ro_url, ingest_url=ingest_url)
        self.assertEqual(
            [call.args for call in probe.call_args_list],
            [
                (admin_url, safety.MIGRATOR),
                (ro_url.set(database=safety.TEST_DATABASE, port=5432), safety.READ_ONLY),
                (ingest_url.set(database=safety.TEST_DATABASE), safety.INGEST),
            ],
        )
        self.assertEqual(target.url_for(safety.INGEST).database, safety.TEST_DATABASE)

    def test_effective_server_and_database_mismatches_fail_preflight(self):
        different_server = ("127.0.0.2/32", *_SERVER[1:])
        different_database = (*_SERVER[:-1], 16386)
        for identity in (different_server, different_database):
            with self.subTest(identity=identity), patch.object(safety, "_probe", side_effect=[_SERVER, identity]):
                with self.assertRaisesRegex(safety.UnsafeTestDatabaseError, "different servers or databases"):
                    safety.VerifiedTestDatabase(_url(), ingest_url=_url(safety.INGEST))

    def test_both_suites_block_setup_before_alembic_when_preflight_rejects(self):
        for suite in (step4b.Step4BPostgresIntegrationTests, step4c.Step4CDemoMigrationIntegrationTests):
            with self.subTest(suite=suite.__name__):
                module = suite.__module__
                with (
                    patch(f"{module}.load_verified_test_database", side_effect=safety.UnsafeTestDatabaseError),
                    patch(f"{module}.create_engine") as engine,
                    patch(f"{module}.command") as command,
                    self.assertRaises(safety.UnsafeTestDatabaseError),
                ):
                    suite.setUpClass()
                engine.assert_not_called()
                self.assertEqual(command.mock_calls, [])

    def test_checkout_rechecks_identity_after_successful_preflight(self):
        with patch.object(safety, "_probe", return_value=_SERVER):
            target = safety.VerifiedTestDatabase(_url())
        engine = MagicMock(url=target.url_for(safety.MIGRATOR))
        with patch.object(safety.event, "listen") as listen:
            target.guard_engine(engine)
        checked_engine, event_name, callback = listen.call_args.args
        self.assertIs(checked_engine, engine)
        self.assertEqual(event_name, "checkout")
        callback(_connection()[0], None, None)
        with self.assertRaisesRegex(safety.UnsafeTestDatabaseError, "different servers or databases"):
            callback(_connection(identity=(*_SERVER[:-1], 16386))[0], None, None)

    def test_pipeline_rejects_unverified_url_before_opening_an_engine(self):
        with patch.object(safety, "_probe", return_value=_SERVER):
            target = safety.VerifiedTestDatabase(_url())
        factory = MagicMock()
        with self.assertRaises(safety.UnsafeTestDatabaseError):
            with target.migration_engine(factory, _url(database="techwisee")):
                self.fail("An unverified engine was yielded.")
        factory.assert_not_called()

        @contextmanager
        def pipeline_factory(url, *, readonly):
            self.assertTrue(readonly)
            yield MagicMock(url=url)

        with patch.object(safety.event, "listen") as listen:
            with target.migration_engine(pipeline_factory, _url(), readonly=True) as engine:
                self.assertIs(listen.call_args.args[0], engine)

    def test_alembic_receives_guarded_connection_only_during_migrations(self):
        engine = MagicMock()
        config = MagicMock(attributes={})
        with safety.alembic_test_connection(config, engine) as conn:
            self.assertIs(config.attributes["connection"], conn)
        self.assertNotIn("connection", config.attributes)
        engine.connect.return_value.execution_options.assert_called_once_with(isolation_level="READ COMMITTED")

    def test_each_suite_restores_grants_after_every_upgrade(self):
        for module, suite, phases in (
            (step4b, step4b.Step4BPostgresIntegrationTests, ("down", "up", "grants", "down", "up", "grants")),
            (step4c, step4c.Step4CDemoMigrationIntegrationTests, ("up", "grants")),
        ):
            with self.subTest(suite=suite.__name__):
                events = []
                conn = object()
                with (
                    patch.object(module, "load_verified_test_database"),
                    patch.object(module, "create_engine"),
                    patch.object(module, "alembic_test_connection", return_value=nullcontext(conn)),
                    patch.object(module, "command") as command,
                    patch.object(module, "restore_test_role_grants", side_effect=lambda _: events.append("grants")) as grants,
                ):
                    command.upgrade.side_effect = lambda *_: events.append("up")
                    command.downgrade.side_effect = lambda *_: events.append("down")
                    try:
                        suite.setUpClass()
                    finally:
                        suite.doClassCleanups()
                self.assertEqual(tuple(events), phases)
                self.assertTrue(all(call.args == (conn,) for call in grants.call_args_list))

    def test_restored_grants_keep_history_append_only_and_protect_alembic(self):
        conn = MagicMock()
        conn.execute.return_value.scalar_one.return_value = False  # analytics is optional
        safety.restore_test_role_grants(conn)
        statements = [str(call.args[0]) for call in conn.execute.call_args_list]
        grants = [sql for sql in statements if sql.startswith("GRANT")]
        self.assertIn("GRANT SELECT, INSERT ON TABLE public.price_observations TO techwisee_ingest", grants)
        self.assertTrue(all("alembic_version" not in sql and "techwisee_analytics" not in sql for sql in grants))
        self.assertTrue(all("price_observations" not in sql for sql in grants if "UPDATE" in sql))
        self.assertTrue(all("DELETE" not in sql and "TRUNCATE" not in sql for sql in grants))


if __name__ == "__main__":
    unittest.main()
