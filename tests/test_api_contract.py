import json
from pathlib import Path
from jsonschema import Draft202012Validator, FormatChecker
from postcard.api_contract import ERROR_SCHEMA, JOB_SCHEMA, contract
from test_api import APIHarness, multipart


class ContractTests(APIHarness):
    def test_generated_artifacts_match_code(self):
        root = Path(__file__).resolve().parent.parent
        for name in ('openapi.json', 'openapi.yaml'):
            self.assertEqual(json.loads((root / 'docs/api' / name).read_text(encoding='utf-8')), contract())
        Draft202012Validator.check_schema(JOB_SCHEMA)
        Draft202012Validator.check_schema(ERROR_SCHEMA)
        self.assertEqual(self.request('GET', '/openapi.json')[2], contract())

    def test_real_api_responses_match_contract(self):
        validator = Draft202012Validator(JOB_SCHEMA, format_checker=FormatChecker())
        status, _, job = self.create()
        self.assertIn(str(status), contract()['paths']['/jobs']['post']['responses'])
        validator.validate(job)
        validator.validate(self.wait_done(job['id']))
        validator.validate(self.create()[2])
        for response in (self.create(key=None), self.create(image=b'invalid'),
                         self.create(image=__import__('test_api').png('blue')),
                         self.request('GET', '/jobs/not-found')):
            self.assertGreaterEqual(response[0], 400)
            Draft202012Validator(ERROR_SCHEMA).validate(response[2])

    def test_request_schema_and_runtime_reject_invalid_values(self):
        schema = contract()['paths']['/jobs']['post']['requestBody']['content']['multipart/form-data']['schema']
        validator = Draft202012Validator(schema['properties']['operations'])
        for operations in ([], [{'operation': 'frame', 'params': {'width': -1}}],
                           [{'operation': 'frame', 'params': {'width': True}}],
                           [{'operation': 'filter', 'params': {'name': 'bad'}}],
                           [{'operation': 'stamp', 'params': {'style': 'bad'}}], [{'operation': 'frame', 'status': 'done'}]):
            with self.subTest(operations=operations):
                self.assertFalse(validator.is_valid(operations))
                self.assertEqual(self.create(operations=operations)[0], 422)
