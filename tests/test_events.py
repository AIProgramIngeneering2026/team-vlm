import io
import json
import unittest

from postcard import events


class EventsTests(unittest.TestCase):
    def setUp(self):
        logger = events.logger
        self.saved = (list(logger.handlers), logger.level, logger.propagate)
        logger.handlers.clear()

    def tearDown(self):
        logger = events.logger
        logger.handlers[:] = self.saved[0]
        logger.setLevel(self.saved[1])
        logger.propagate = self.saved[2]

    def test_configure_emits_allowlisted_json_with_correlation(self):
        events.configure()
        stream = io.StringIO()
        events.logger.handlers[0].setStream(stream)
        token = events.correlation.set('c-1')
        try:
            events.event('http.completed', job_id='j_1', outcome='200')
        finally:
            events.correlation.reset(token)
        record = json.loads(stream.getvalue())
        self.assertEqual(record['correlation_id'], 'c-1')
        self.assertEqual(record['job_id'], 'j_1')
        self.assertEqual(record['operation'], 'http.completed')
        self.assertEqual(record['outcome'], '200')
        self.assertEqual(record['level'], 'INFO')
        self.assertFalse(events.logger.propagate)


if __name__ == '__main__':
    unittest.main()
