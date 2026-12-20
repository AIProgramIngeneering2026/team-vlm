from unittest.mock import patch
from test_api import APIHarness

class HealthTests(APIHarness):
    def test_db_failure_and_recovery(self):
        self.assertEqual(self.request('GET','/health/ready')[0],200)
        with patch.object(self.app.repository,'connect',side_effect=OSError('private db password')):
            self.assertEqual(self.request('GET','/health/ready')[0],503)
            self.assertEqual(self.request('GET','/health/live')[0],200)
        self.assertEqual(self.request('GET','/health/ready')[0],200)
