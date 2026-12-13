from uuid import uuid4
from postcard.stamp import StampAdapter, StampTool
from test_api import APIHarness
from p6_fake import fake, stamp, GOOD


class StampContractTests(APIHarness):
    def execute(self, url, **policy):
        self.stop()
        self.start(worker=False)
        self.app.dispatcher.registry._tools['stamp'] = StampTool(StampAdapter(url, **policy))
        status, _, created = self.create(key=uuid4().hex, operations=[{'operation': 'stamp'}])
        self.assertEqual(status, 202)
        self.app.dispatcher.run(created['id'])
        job = self.app.repository.get(created['id'])
        result_status = self.request('GET', '/jobs/' + job.id + '/result')[0]
        return job, result_status

    def assert_failed(self, job, status, code):
        self.assertEqual(job.status, 'failed')
        self.assertEqual(job.error['code'], code)
        self.assertIsNone(job.result)
        self.assertNotEqual(status, 200)

    def test_success_real_http_to_persisted_job_pixels(self):
        with fake([GOOD]) as (url, calls):
            job, status = self.execute(url)
            self.assertEqual((job.status, status), ('done', 200))
            self.assertEqual(job.result.pixels().getpixel((29, 0)), (0, 0, 255))
            self.assertEqual(calls, ['/stamp.png'])

    def test_readable_png_wrong_http_contract(self):
        for reply in [(200, 'text/plain', stamp(), 0), (201, 'image/png', stamp(), 0),
                      (302, 'image/png', stamp(), 0)]:
            with self.subTest(status=reply[0], content_type=reply[1]), fake([reply]) as (url, calls):
                job, status = self.execute(url)
                self.assert_failed(job, status, 'external_contract')
                self.assertEqual(len(calls), 1)

    def test_wrong_dimensions_regression(self):
        with fake([(200, 'image/png', stamp((1, 1)), 0)]) as (url, calls):
            job, status = self.execute(url)
            self.assert_failed(job, status, 'external_content')
            self.assertEqual(len(calls), 1)

    def test_corrupt_png(self):
        with fake([(200, 'image/png', b'not png', 0)]) as (url, _):
            self.assert_failed(*self.execute(url), 'external_content')
