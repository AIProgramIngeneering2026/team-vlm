import io
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event, Thread
from unittest.mock import patch
from PIL import Image as PILImage
from postcard.contracts import Image, ToolResult
from postcard.job import Job
from postcard.errors import ToolExecutionError
from postcard.migrations import migrate
from postcard.sqlite_repository import SQLiteJobRepository
from test_api import APIHarness, png


class P5IntegrationTests(APIHarness):
    def test_durable_tool_failure_expected_and_unexpected_persists_failed(self):
        self.stop()
        self.start(worker=False)
        for index, (failure, code) in enumerate([
            (ToolExecutionError('processing_failed', 'Cannot process'), 'processing_failed'),
            (RuntimeError('private exception details'), 'internal_error'),
        ]):
            with self.subTest(code=code):
                class BrokenTool:
                    name = 'broken' + str(index)
                    def validate(self, params):
                        pass
                    def run(self, image, params, ctx):
                        raise failure
                self.app.dispatcher.registry.register(BrokenTool())
                _, _, job = self.create(key='failure_key_' + str(index),
                                        operations=[{'operation': BrokenTool.name}])
                if code == 'internal_error':
                    with self.assertLogs('postcard.durable_dispatcher', level='ERROR'):
                        self.app.dispatcher.run(job['id'])
                else:
                    self.app.dispatcher.run(job['id'])
                persisted = SQLiteJobRepository(self.database).get(job['id'])
                self.assertEqual(persisted.status, 'failed')
                self.assertEqual(persisted.error['code'], code)
                self.assertIsNone(persisted.result)
                self.assertNotIn('private', str(persisted.error))

    def test_api_happy_path_result_matches_persisted_pixels(self):
        status, _, created = self.create()
        self.assertEqual(status, 202)
        done = self.wait_done(created['id'])
        status, _, data = self.request('GET', '/jobs/' + done['id'] + '/result')
        self.assertEqual(status, 200)
        with PILImage.open(io.BytesIO(data)) as pixels:
            self.assertEqual(pixels.size, (30, 20))
            r, g, b = pixels.getpixel((15, 10))
            self.assertEqual((r, g), (g, b))
            stored = SQLiteJobRepository(self.database).get(done['id'])
            self.assertEqual(pixels.tobytes(), stored.result.pixels().tobytes())

    def test_api_replay_same_body_and_conflict_preserves_single_job(self):
        self.stop()
        self.start(worker=False)
        first = self.create()
        replay = self.create()
        conflict = self.create(image=png('blue'))
        self.assertEqual((first[0], replay[0], conflict[0]), (202, 200, 409))
        self.assertEqual(first[2], replay[2])
        self.assertEqual(replay[1]['Idempotent-Replayed'], 'true')
        self.assertEqual(conflict[2]['code'], 'idempotency_key_conflict')
        self.assertEqual(len(self.app.repository.all()), 1)

    def test_api_three_errors_correct_status_and_uniform_schema(self):
        cases = [(self.create(key=None), 400, 'missing_idempotency_key'),
                 (self.create(image=b'bad'), 422, 'invalid_image'),
                 (self.request('GET', '/jobs/missing'), 404, 'job_not_found')]
        for (status, _, body), expected, code in cases:
            with self.subTest(code=code):
                self.assertEqual(status, expected)
                self.assertEqual(set(body), {'code', 'message', 'details'})
                self.assertEqual(body['code'], code)
                self.assertIsInstance(body['message'], str)
                self.assertIsInstance(body['details'], dict)
        self.assertEqual(self.app.repository.all(), ())

    def test_migrations_empty_database_creates_tables_and_is_repeatable(self):
        database = Path(self.temp.name) / 'empty.sqlite3'
        self.assertFalse(database.exists())
        migrate(database)
        migrate(database)
        with closing(sqlite3.connect(database)) as conn:
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue({'jobs', 'job_history', 'idempotency_keys', 'schema_versions'} <= tables)
            self.assertEqual(conn.execute('SELECT count(*) FROM schema_versions').fetchone()[0], 1)
        self.assertEqual(SQLiteJobRepository(database).all(), ())

    def test_key_ttl_exact_expiry_allows_new_job(self):
        self.stop()
        self.start(worker=False)
        now = datetime(2026, 12, 6, tzinfo=timezone.utc)
        self.app.repository.clock = lambda: now
        first = self.create()[2]
        now += timedelta(hours=24) - timedelta(microseconds=1)
        self.assertEqual(self.create()[2]['id'], first['id'])
        now += timedelta(microseconds=1)
        status, _, second = self.create()
        self.assertEqual(status, 202)
        self.assertNotEqual(second['id'], first['id'])

    def test_create_once_key_insert_failure_rolls_back_job_and_history(self):
        repo = self.app.repository
        with closing(repo.connect()) as conn, conn:
            conn.execute("CREATE TRIGGER reject_key BEFORE INSERT ON idempotency_keys BEGIN SELECT RAISE(ABORT, 'disk failure'); END")
        candidate = Job('rollback', Image(PILImage.new('RGB', (2, 2))), [], owner_id='alice')
        with self.assertRaises(sqlite3.IntegrityError):
            repo.create_once(candidate, 'rollback_key', 'digest')
        with closing(repo.connect()) as conn:
            for table in ('jobs', 'job_history', 'idempotency_keys'):
                self.assertEqual(conn.execute('SELECT count(*) FROM ' + table).fetchone()[0], 0)
            conn.execute('DROP TRIGGER reject_key')
            conn.commit()
        self.assertTrue(repo.create_once(candidate, 'rollback_key', 'digest')[1])

    def test_migration_invalid_sql_rolls_back_schema_and_version(self):
        database = Path(self.temp.name) / 'failed.sqlite3'
        script = Path(self.temp.name) / '999_failure.sql'
        script.write_text('CREATE TABLE provisional(id INTEGER); INVALID SQL;', encoding='utf-8')
        with patch('postcard.migrations.Path.glob', return_value=[script]):
            with self.assertRaises(sqlite3.OperationalError):
                migrate(database)
        with closing(sqlite3.connect(database)) as conn:
            self.assertEqual(conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(), [])
        migrate(database)
        self.assertEqual(SQLiteJobRepository(database).all(), ())

    def test_durable_cancel_during_tool_persists_cancelled_without_result(self):
        self.stop()
        self.start(worker=False)
        entered, release = Event(), Event()
        class BlockingTool:
            name = 'blocking'
            def validate(self, params):
                pass
            def run(self, image, params, ctx):
                entered.set()
                if not release.wait(5):
                    raise RuntimeError('Test timeout')
                return ToolResult.ok(image)
        dispatcher = self.app.dispatcher
        dispatcher.registry.register(BlockingTool())
        _, _, job = self.create(operations=[{'operation': 'blocking'}])
        errors = []
        def run():
            try:
                dispatcher.run(job['id'])
            except BaseException as error:
                errors.append(error)
        worker = Thread(target=run)
        worker.start()
        try:
            self.assertTrue(entered.wait(5))
            status, _, response = self.request('POST', '/jobs/' + job['id'] + '/cancel')
            self.assertEqual(status, 200)
            self.assertTrue(response['cancel_requested'])
        finally:
            release.set()
            worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        persisted = SQLiteJobRepository(self.database).get(job['id'])
        self.assertEqual(persisted.status, 'cancelled')
        self.assertIsNone(persisted.result)

    def test_durable_cancel_before_finish_commit_preserves_cancelled(self):
        self.stop()
        self.start(worker=False)
        _, _, job = self.create()
        repo = self.app.repository
        original = repo.mutate
        cancelled = []

        def cancel_before_finish(job_id, action):
            # Inject the exact interleaving after the last cancellation check,
            # before finish acquires its SQLite transaction. Storage stays real.
            if 'finish' in action.__code__.co_names:
                original(job_id, lambda current: current.cancel())
                cancelled.append(job_id)
            return original(job_id, action)

        with patch.object(repo, 'mutate', side_effect=cancel_before_finish):
            self.app.dispatcher.run(job['id'])

        self.assertEqual(cancelled, [job['id']])
        persisted = SQLiteJobRepository(self.database).get(job['id'])
        self.assertEqual(persisted.status, 'cancelled')
        self.assertIsNone(persisted.result)
        with closing(repo.connect()) as conn:
            states = [row[0] for row in conn.execute(
                'SELECT status FROM job_history WHERE job_id=? ORDER BY seq', (job['id'],))]
        self.assertNotIn('done', states)
        self.assertEqual(states[-1], 'cancelled')

    def test_key_expiry_other_owner_same_key_cannot_replay_foreign_job(self):
        from test_api import multipart
        self.stop()
        self.start(worker=False)
        now = datetime(2026, 12, 6, tzinfo=timezone.utc)
        self.app.repository.clock = lambda: now
        alice = self.create()[2]
        body, headers = multipart()
        headers.update({'Idempotency-Key': 'example_key', 'Authorization': 'Bearer ' + 'b' * 32})
        status, _, bob = self.request('POST', '/jobs', body, headers)
        self.assertEqual(status, 202)
        now += timedelta(hours=24)
        status, _, second = self.request('POST', '/jobs', body, headers)
        self.assertEqual(status, 202)
        self.assertNotEqual(second['id'], bob['id'])
        self.assertNotEqual(second['id'], alice['id'])
        status, _, error = self.request('GET', '/jobs/' + alice['id'],
                                        headers={'Authorization': 'Bearer ' + 'b' * 32})
        self.assertEqual((status, error['code']), (404, 'job_not_found'))
