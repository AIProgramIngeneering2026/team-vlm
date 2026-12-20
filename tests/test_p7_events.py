import json
import os
import time
from unittest.mock import patch
from test_api import APIHarness, multipart
from p6_fake import fake
from postcard.errors import InvalidTransition

class EventTests(APIHarness):
    def test_cancelled_queued_job_has_no_false_start_event(self):
        self.stop()
        self.start(worker=False)
        _, _, job = self.create()
        self.request('POST', '/jobs/' + job['id'] + '/cancel')
        with self.assertNoLogs('postcard.events', level='INFO'):
            with self.assertRaises(InvalidTransition):
                self.app.dispatcher.run(job['id'])

    def test_success_and_request_correlation(self):
        with self.assertLogs('postcard.events', level='INFO') as captured:
            status, headers, job = self.create()
            self.assertEqual(status, 202)
            self.wait_done(job['id'])
            _, later, _ = self.request('GET', '/jobs/' + job['id'])
        events = [json.loads(record.getMessage()) for record in captured.records]
        linked = [e for e in events if e['job_id'] == job['id']]
        self.assertNotEqual(headers['X-Correlation-ID'], later['X-Correlation-ID'])
        for operation in ('job.started', 'job.completed'):
            event = next(e for e in linked if e['operation'] == operation)
            self.assertEqual(event['correlation_id'], headers['X-Correlation-ID'])
            self.assertIn('time', event)
            self.assertIn('level', event)
        self.assertEqual(next(e for e in linked if e['operation']=='job.completed')['outcome'], 'done')
        self.assertTrue(any(e['correlation_id']==later['X-Correlation-ID'] for e in linked))

    def test_external_failure_and_secret_absent(self):
        self.stop()
        secret = 'ARTIFICIAL_SECRET_9384'
        with fake([(503, 'text/plain', secret.encode(), 0)]) as (url, calls):
            with patch.dict(os.environ, POSTCARD_STAMP_URL=url):
                self.start()
            with self.assertLogs('postcard.events', level='INFO') as captured:
                body, headers = multipart(operations=[{'operation':'stamp','params':{}}])
                headers.update({'Idempotency-Key':'safe-key', 'X-Correlation-ID':secret,
                                'X-Private':secret})
                _, created, job = self.request('POST','/jobs',body,headers)
                deadline = time.monotonic()+5
                while time.monotonic()<deadline:
                    _, _, result = self.request('GET','/jobs/'+job['id'])
                    if result['status']=='failed': break
                    time.sleep(.01)
                self.app.pending.join()
            self.assertEqual(result['status'], 'failed')
            self.assertEqual(result['error']['code'], 'external_unavailable')
            self.assertEqual(len(calls), 2)
        events = [json.loads(record.getMessage()) for record in captured.records]
        self.assertNotIn(secret, json.dumps(events))
        completed = next(e for e in events if e['operation']=='job.completed')
        self.assertEqual(completed['correlation_id'],created['X-Correlation-ID'])
        self.assertEqual(completed['code'],'external_unavailable')
        self.assertEqual(completed['outcome'],'failed')
        # Also test credentials and user document metadata on the real HTTP path.
        from PIL.PngImagePlugin import PngInfo
        from PIL import Image
        import io
        metadata=PngInfo(); metadata.add_text('private',secret)
        image=io.BytesIO(); Image.new('RGB',(20,20)).save(image,format='PNG',pnginfo=metadata)
        with self.assertLogs('postcard.events', level='INFO') as captured:
            self.create(key='metadata',image=image.getvalue())
            self.app.pending.join()
            self.request('GET','/jobs',headers={'Authorization':'Bearer '+secret})
        self.assertNotIn(secret, '\n'.join(record.getMessage() for record in captured.records))
