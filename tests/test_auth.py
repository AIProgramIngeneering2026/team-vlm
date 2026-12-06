import json
import unittest
from http.client import HTTPConnection
from unittest.mock import patch
from postcard.auth import BearerAuth
from email.message import Message
from test_api import APIHarness, multipart, png
from postcard.job import Job
from postcard.sqlite_repository import SQLiteJobRepository


class BearerAuthTests(unittest.TestCase):
    def test_tokens_for_same_owner_support_rotation(self):
        auth = BearerAuth({'a' * 32: 'alice', 'b' * 32: 'alice'})
        for token in ('a' * 32, 'b' * 32):
            headers = Message()
            headers['Authorization'] = 'bearer ' + token
            self.assertEqual(auth.authenticate(headers), 'alice')
        revoked = BearerAuth({'b' * 32: 'alice'})
        headers = Message()
        headers['Authorization'] = 'Bearer ' + 'a' * 32
        self.assertIsNone(revoked.authenticate(headers))

    def test_malformed_headers_are_rejected(self):
        auth = BearerAuth({'a' * 32: 'alice'})
        for value in ('Bearer', 'Bearer ' + 'a' * 31, 'Bearer ' + 'a' * 129,
                      'Bearer ' + 'я' * 32, 'Bearer ' + 'a' * 32 + ' extra'):
            with self.subTest(value=value):
                headers = Message()
                headers['Authorization'] = value
                self.assertIsNone(auth.authenticate(headers))


class OwnershipTests(APIHarness):
    def as_bob(self, method, path, body=None, headers=None):
        return self.request(method, path, body,
                            {**(headers or {}), 'Authorization': 'Bearer ' + 'b' * 32})

    def test_invalid_credentials_returns_401(self):
        _, _, job = self.create()
        for token in ('', 'Basic abc', 'Bearer ' + 'z' * 32, 'Bearer invalid!'):
            for method, suffix in (('GET', ''), ('GET', '/result'), ('POST', '/cancel')):
                with self.subTest(token=token, suffix=suffix):
                    status, headers, body = self.request(method, '/jobs/' + job['id'] + suffix,
                                                        headers={'Authorization': token})
                    self.assertEqual(status, 401)
                    self.assertEqual(headers['WWW-Authenticate'], 'Bearer')
                    self.assertEqual(body['code'], 'unauthorized')
        body, headers = multipart()
        headers.update({'Idempotency-Key': 'example_key', 'Authorization': ''})
        self.assertEqual(self.request('POST', '/jobs', body, headers)[0], 401)

    def test_missing_and_duplicate_authorization_headers_returns_401(self):
        for values in ([], ['Bearer ' + 'a' * 32, 'Bearer ' + 'b' * 32]):
            connection = HTTPConnection(*self.server.server_address, timeout=5)
            try:
                connection.putrequest('GET', '/jobs/j_' + 'f' * 32)
                for value in values:
                    connection.putheader('Authorization', value)
                connection.endheaders()
                response = connection.getresponse()
                self.assertEqual(response.status, 401)
                self.assertEqual(json.loads(response.read())['code'], 'unauthorized')
            finally:
                connection.close()

    def test_known_foreign_id_denies_read_result_and_cancel_without_mutation(self):
        self.stop()
        self.start(worker=False)
        _, _, job = self.create()
        missing = self.as_bob('GET', '/jobs/j_' + 'f' * 32)
        for method, suffix in (('GET', ''), ('GET', '/result'), ('POST', '/cancel')):
            with self.subTest(suffix=suffix):
                response = self.as_bob(method, '/jobs/' + job['id'] + suffix,
                                       headers={'X-Owner-ID': 'alice'})
                self.assertEqual(response[0], 404)
                self.assertEqual(response[2], missing[2])
        stored = self.app.repository.get(job['id'])
        self.assertEqual(stored.status, 'created')
        self.assertFalse(stored.cancel_requested)
        self.assertEqual(self.request('POST', '/jobs/' + job['id'] + '/cancel')[0], 200)

    def test_completed_foreign_job_does_not_expose_png(self):
        _, _, job = self.create()
        self.wait_done(job['id'])
        self.assertEqual(self.request('GET', '/jobs/' + job['id'] + '/result')[0], 200)
        status, _, error = self.as_bob('GET', '/jobs/' + job['id'] + '/result')
        self.assertEqual(status, 404)
        self.assertEqual(error['code'], 'job_not_found')

    def test_same_idempotency_key_is_independent_for_two_owners(self):
        alice = self.create()[2]
        body, headers = multipart()
        headers['Idempotency-Key'] = 'example_key'
        status, _, bob = self.as_bob('POST', '/jobs', body, headers)
        self.assertEqual(status, 202)
        self.assertNotEqual(alice['id'], bob['id'])
        self.assertEqual(self.as_bob('POST', '/jobs', body, headers)[2]['id'], bob['id'])
        self.assertEqual(self.create()[2]['id'], alice['id'])
        changed, changed_headers = multipart(png('blue'))
        changed_headers['Idempotency-Key'] = 'example_key'
        self.assertEqual(self.as_bob('POST', '/jobs', changed, changed_headers)[0], 409)

    def test_owner_survives_restart_and_legacy_job_is_denied(self):
        _, _, job = self.create()
        self.wait_done(job['id'])
        stored = self.app.repository.get(job['id'])
        legacy = Job('j_' + 'c' * 32, stored.image, stored.operations)
        self.app.repository.add(legacy)
        self.stop()
        self.start()
        fresh = SQLiteJobRepository(self.database).get(job['id'])
        self.assertEqual(fresh.owner_id, 'alice')
        self.assertEqual(self.request('GET', '/jobs/' + job['id'])[0], 200)
        self.assertEqual(self.as_bob('GET', '/jobs/' + job['id'])[0], 404)
        self.assertEqual(self.request('GET', '/jobs/' + legacy.id)[0], 404)
        snapshot = fresh.snapshot()
        del snapshot['owner_id']
        self.assertIsNone(Job.restore(snapshot, fresh.image).owner_id)

    def test_no_server_credentials_disables_protected_access(self):
        self.app.auth = BearerAuth({})
        self.assertEqual(self.create()[0], 401)
        self.assertEqual(self.request('GET', '/health')[0], 200)

    def test_invalid_configuration_rejected_and_environment_loaded(self):
        for value in ([], {'short': 'alice'}, {'x' * 32: ''}, {'x' * 32: 1}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                BearerAuth(value)
        with patch.dict('os.environ', {'POSTCARD_API_TOKENS': json.dumps({'x' * 32: 'alice'})}):
            headers = Message()
            headers['Authorization'] = 'Bearer ' + 'x' * 32
            self.assertEqual(BearerAuth().authenticate(headers), 'alice')
