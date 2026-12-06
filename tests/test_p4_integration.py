import io
import json
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from PIL import Image as PILImage
from postcard.api_contract import MAX_FILE, MAX_OPERATIONS_BYTES
from postcard.errors import InvalidTransition
from postcard.sqlite_repository import utcnow
from test_api import APIHarness, multipart, png


class P4IntegrationTests(APIHarness):
    def test_job_authenticated_owner_reads_and_foreign_owner_is_denied(self):
        responses = [self.request('GET', '/jobs/' + value) for value in ('invalid', 'j_' + 'f' * 32)]
        self.assertEqual([item[0] for item in responses], [404, 404])
        self.assertEqual(responses[0][2], responses[1][2])
        self.assertEqual(self.request('GET', '/jobs')[0], 405)
        _, _, job = self.create()
        # Harness authenticates Alice. Bob knowing the same id must be denied.
        self.assertEqual(self.request('GET', '/jobs/' + job['id'])[0], 200)
        status, _, error = self.request('GET', '/jobs/' + job['id'],
                                       headers={'Authorization': 'Bearer ' + 'b' * 32})
        self.assertEqual((status, error['code']), (404, 'job_not_found'))

    def test_n41_n44_no_arbitrary_state_or_admin_operation(self):
        self.assertEqual(self.create(operations=[{'operation': 'frame', 'status': 'done'}])[0], 422)
        _, _, job = self.create()
        self.wait_done(job['id'])
        # Reject the method without an unread body causing a Windows TCP reset.
        # Forged status at creation is already tested above.
        self.assertEqual(self.request('PATCH', '/jobs/' + job['id'])[0], 405)
        self.assertEqual(self.request('POST', '/jobs/' + job['id'] + '/finish')[0], 404)
        self.assertEqual(self.request('POST', '/jobs/' + job['id'] + '/cancel')[0], 409)
        self.assertEqual(self.request('GET', '/health')[2], {'status': 'ok', 'checks': {'database': 'ok', 'storage': 'ok'}})

    def test_n45_limits_and_errors_do_not_reserve_key(self):
        for operations in ([], [{'operation': 'frame'}] * 11,
                           [{'operation': 'frame', 'params': {'width': -1}}]):
            self.assertEqual(self.create(operations=operations)[0], 422)
        self.assertEqual(self.create(image=b'x' * (MAX_FILE + 1))[0], 413)
        self.assertEqual(self.create(operations=b' ' * (MAX_OPERATIONS_BYTES + 1))[0], 413)
        stream = io.BytesIO()
        PILImage.new('1', (5001, 5000)).save(stream, format='PNG')
        self.assertEqual(self.create(image=stream.getvalue())[0], 413)
        self.assertEqual(len(self.app.repository.all()), 0)
        self.assertEqual(self.create()[0], 202)  # Reuse the same key after all errors.

    def test_n47_n48_concurrent_replay_does_not_execute_twice(self):
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda _: self.create(), range(4)))
        self.assertEqual(sorted(result[0] for result in results), [200, 200, 200, 202])
        ids = {result[2]['id'] for result in results}
        self.assertEqual(len(ids), 1)
        job_id = ids.pop()
        self.wait_done(job_id)
        with closing(self.app.repository.connect()) as connection:
            count = connection.execute("SELECT count(*) FROM job_history WHERE job_id=? AND status='running'", (job_id,)).fetchone()[0]
        self.assertEqual(count, 1)
        with self.assertRaises(InvalidTransition):
            self.app.dispatcher.run(job_id)

    def test_n49_restart_preserves_key_and_result(self):
        _, _, job = self.create()
        self.wait_done(job['id'])
        before = self.request('GET', '/jobs/' + job['id'] + '/result')[2]
        self.stop()
        self.start()
        self.assertEqual(self.create()[2]['id'], job['id'])
        self.assertEqual(self.create(image=png('blue'))[0], 409)
        self.assertEqual(self.create(operations=[{'operation': 'frame'}])[0], 409)
        self.assertEqual(self.request('GET', '/jobs/' + job['id'] + '/result')[2], before)
        # A separate Python process, without any in-memory Job/cache, reads the same durable PNG.
        program = ('import sys; from postcard.sqlite_repository import SQLiteJobRepository,encode; '
                   'job=SQLiteJobRepository(sys.argv[1]).get(sys.argv[2]); '
                   'assert job.status=="done"; sys.stdout.buffer.write(encode(job.result))')
        result = subprocess.run([sys.executable, '-c', program, str(self.database), job['id']],
                                cwd=Path(__file__).resolve().parent.parent, capture_output=True, check=True, timeout=10)
        self.assertEqual(result.stdout, before)

    def test_canonical_json_and_key_expiration(self):
        operations = [{'operation': 'frame', 'params': {'width': 5, 'style': 'thin'}}]
        _, _, job = self.create(operations=operations)
        alternate = b'[ { "params": {"style":"thin", "width":5}, "operation":"frame" } ]'
        self.assertEqual(self.create(operations=alternate)[2]['id'], job['id'])
        self.wait_done(job['id'])
        self.app.repository.clock = lambda: utcnow() + timedelta(hours=25)
        status, _, second = self.create(operations=operations)
        self.assertEqual(status, 202)
        self.assertNotEqual(second['id'], job['id'])

    def test_expired_result_and_storage_error(self):
        _, _, job = self.create()
        self.wait_done(job['id'])
        self.app.repository.clock = lambda: utcnow() + timedelta(days=8)
        self.assertEqual(self.request('GET', '/jobs/' + job['id'] + '/result')[0], 410)
        original = self.app.repository.get
        def broken(_):
            raise sqlite3.OperationalError('SELECT secret FROM private_path')
        self.app.repository.get = broken
        try:
            with self.assertLogs('postcard.api', level='ERROR'):
                status, _, error = self.request('GET', '/jobs/' + job['id'])
            self.assertEqual(status, 503)
            self.assertNotIn('SELECT', json.dumps(error))
        finally:
            self.app.repository.get = original

    def test_created_queue_and_interrupted_running_on_startup(self):
        self.stop()
        self.start(worker=False)
        _, _, created = self.create('created_key')
        _, _, running = self.create('running_key')
        self.app.repository.mutate(running['id'], lambda job: job.start())
        self.stop()
        self.start()
        self.wait_done(created['id'])
        interrupted = self.request('GET', '/jobs/' + running['id'])[2]
        self.assertEqual(interrupted['status'], 'failed')
        self.assertEqual(interrupted['error']['code'], 'interrupted')
