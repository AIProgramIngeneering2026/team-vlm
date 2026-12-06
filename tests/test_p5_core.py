import unittest
from datetime import datetime, timezone
from PIL import Image as PILImage
from postcard.contracts import Image, ToolContext
from postcard.dispatcher import Dispatcher
from postcard.errors import InvalidParams, InvalidTransition
from postcard.job import Job
from postcard.registry import Registry
from postcard.repository import MemoryJobRepository
from postcard.tools import FrameTool


class P5CoreTests(unittest.TestCase):
    def setUp(self):
        self.image = Image(PILImage.new('RGB', (12, 12), 'red'))
        self.registry = Registry()
        self.registry.register(FrameTool())
        self.repo = MemoryJobRepository()
        self.dispatcher = Dispatcher(self.registry, self.repo,
            ToolContext(None, None, datetime(2026, 12, 6, tzinfo=timezone.utc)))

    def test_validate_plan_malformed_structure_rejects_without_save(self):
        cases = [None, {}, [], [None], [{'name': 1}], [{'name': 'frame', 'params': []}],
                 [{'name': 'frame', 'extra': True}]]
        for plan in cases:
            with self.subTest(plan=plan):
                # Arrange: new repository, no pre-existing job.
                # Act
                with self.assertRaises(InvalidParams):
                    self.dispatcher.create(self.image, plan)
                # Assert
                self.assertEqual(self.repo.all(), ())

    def test_frame_width_boundaries_valid_values_draw_without_source_mutation(self):
        for width in (1, 15):
            with self.subTest(width=width):
                tool = FrameTool()
                tool.validate({'width': width})
                result = tool.run(self.image, {'width': width}, self.dispatcher.context)
                self.assertEqual(result.image.pixels().getpixel((0, 0)), (255, 255, 255))
                self.assertEqual(self.image.pixels().getpixel((0, 0)), (255, 0, 0))

    def test_frame_width_invalid_boundaries_rejects(self):
        for width in (0, 16, -1, True, 1.0, '5', None):
            with self.subTest(width=width):
                with self.assertRaises(InvalidParams) as caught:
                    FrameTool().validate({'width': width})
                self.assertEqual(caught.exception.details['field'], 'width')

    def test_acknowledge_cancel_without_request_preserves_running(self):
        job = Job('test', self.image, [])
        job.start()
        with self.assertRaises(InvalidTransition):
            job.acknowledge_cancel()
        self.assertEqual(job.status, 'running')
        self.assertFalse(job.cancel_requested)

    def test_job_failure_mutated_error_preserves_snapshot(self):
        job = Job('test', self.image, [])
        job.start()
        error = {'code': 'example', 'details': {'nested': [1]}}
        job.fail(error)
        error['details']['nested'].append(2)
        exposed = job.error
        exposed['details']['nested'].append(3)
        self.assertEqual(job.error['details']['nested'], [1])

    def test_registry_names_unsorted_registration_returns_sorted_copy(self):
        registry = Registry()
        registry.register(type('Tool', (), {'name': 'z'})())
        registry.register(type('Tool', (), {'name': 'a'})())
        names = registry.names()
        names.clear()
        self.assertEqual(registry.names(), ['a', 'z'])
