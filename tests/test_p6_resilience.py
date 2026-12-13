import time
import test_p6_contract
from test_api import APIHarness
from p6_fake import fake, GOOD, stamp


class StampResilienceTests(APIHarness):
    execute = test_p6_contract.StampContractTests.execute
    assert_failed = test_p6_contract.StampContractTests.assert_failed
    def test_attempt_deadline(self):
        with fake([(200, 'image/png', stamp(), .3)]) as (url, calls):
            start = time.monotonic()
            job, status = self.execute(url, attempt_timeout=.05, total_timeout=.5)
            elapsed = time.monotonic() - start
            self.assert_failed(job, status, 'external_timeout')
            self.assertLess(elapsed, .25)
            self.assertEqual(len(calls), 1)

    def test_total_deadline_caps_later_attempt(self):
        with fake([(503, 'text/plain', b'busy', .06),
                   (200, 'image/png', stamp(), .3)]) as (url, calls):
            start = time.monotonic()
            job, status = self.execute(url, attempt_timeout=.2, total_timeout=.12)
            self.assert_failed(job, status, 'external_timeout')
            self.assertLess(time.monotonic() - start, .3)
            self.assertEqual(len(calls), 2)

    def test_temporary_failure_then_success(self):
        with fake([(503, 'text/plain', b'busy', 0), GOOD]) as (url, calls):
            job, status = self.execute(url)
            self.assertEqual((job.status, status), ('done', 200))
            self.assertEqual(len(calls), 2)

    def test_permanent_failure_not_retried(self):
        with fake([(404, 'image/png', stamp(), 0), GOOD]) as (url, calls):
            self.assert_failed(*self.execute(url), 'external_contract')
            self.assertEqual(len(calls), 1)

    def test_retry_limit(self):
        with fake([(503, 'text/plain', b'busy', 0)]) as (url, calls):
            self.assert_failed(*self.execute(url), 'external_unavailable')
            self.assertEqual(len(calls), 2)
