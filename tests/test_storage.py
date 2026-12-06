import tempfile
import unittest
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from PIL import Image as PILImage
from postcard.contracts import Image, ToolContext
from postcard.durable_dispatcher import DurableDispatcher
from postcard.errors import DomainError
from postcard.job import Job
from postcard.migrations import migrate
from postcard.registry import Registry
from postcard.sqlite_repository import SQLiteJobRepository
from postcard.tools import FilterTool


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'test.sqlite3'
        migrate(self.path)
        self.repo = SQLiteJobRepository(self.path)
        self.image = Image(PILImage.new('RGB', (10, 10), 'red'))

    def job(self, name='test'):
        return Job(name, self.image, [{'name': 'filter', 'params': {'name': 'grayscale'}}])

    def test_empty_database_and_repeat_migration(self):
        migrate(self.path)
        with closing(self.repo.connect()) as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM schema_versions').fetchone()[0], 1)
        self.assertEqual(self.repo.all(), ())

    def test_concurrent_keys_and_persistent_conflict(self):
        def create(index):
            return SQLiteJobRepository(self.path).create_once(self.job(str(index)), 'key12345', 'digest')
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(create, range(2)))
        self.assertEqual(sum(created for _, created in results), 1)
        self.assertEqual(results[0][0].id, results[1][0].id)
        fresh = SQLiteJobRepository(self.path)
        self.assertEqual(fresh.replay('key12345', 'digest').id, results[0][0].id)
        with self.assertRaises(DomainError):
            fresh.create_once(self.job('third'), 'key12345', 'other')
        self.assertEqual(len(fresh.all()), 1)

    def test_result_survives_restart_and_recovery(self):
        registry = Registry()
        registry.register(FilterTool())
        dispatcher = DurableDispatcher(registry, self.repo, ToolContext(None, None, datetime.now(timezone.utc)))
        self.repo.add(self.job())
        dispatcher.run('test')
        fresh = SQLiteJobRepository(self.path).get('test')
        self.assertEqual(fresh.status, 'done')
        self.assertEqual(fresh.result.pixels().getpixel((0, 0))[0], fresh.result.pixels().getpixel((0, 0))[1])
        self.repo.add(self.job('lost'))
        self.repo.mutate('lost', lambda job: job.start())
        dispatcher.recover_after_restart()
        self.assertEqual(self.repo.get('lost').error['code'], 'interrupted')
        self.assertEqual(self.repo.get('test').status, 'done')

    def test_state_result_history_rollback(self):
        self.repo.add(self.job())
        self.repo.mutate('test', lambda job: job.start())
        with closing(self.repo.connect()) as connection:
            before = connection.execute('SELECT count(*) FROM job_history').fetchone()[0]
        original = self.repo._history
        def fail_after_history(connection, job, now):
            original(connection, job, now)
            raise RuntimeError('simulated disk failure')
        self.repo._history = fail_after_history
        with self.assertRaises(RuntimeError):
            self.repo.mutate('test', lambda job: job.finish(self.image))
        fresh = SQLiteJobRepository(self.path).get('test')
        self.assertEqual(fresh.status, 'running')
        self.assertIsNone(fresh.result)
        with closing(self.repo.connect()) as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM job_history').fetchone()[0], before)
