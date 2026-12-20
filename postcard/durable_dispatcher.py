"""Dispatcher variant using the repository's transactional mutation port."""
import logging
from .events import event
from .dispatcher import Dispatcher
from .errors import InvalidTransition, ToolExecutionError

logger = logging.getLogger(__name__)


class DurableDispatcher(Dispatcher):
    def _cancelled(self, job_id):
        job = self.repository.get(job_id)
        if job.cancel_requested:
            self.repository.mutate(job_id, lambda current: current.acknowledge_cancel())
            return True
        return False

    def run(self, job_id):
        job = self.repository.mutate(job_id, lambda current: current.start())
        event('job.started', job_id=job_id, outcome='running')
        try:
            return self._run(job)
        finally:
            job = self.repository.get(job_id)
            event('job.completed', job_id=job_id, outcome=job.status,
                  code=job.error.get('code') if job.error else None)

    def _run(self, job):
        job_id = job.id
        image, warnings = job.image, []
        index, name = None, None
        try:
            for index, operation in enumerate(job.operations):
                if self._cancelled(job_id):
                    return
                name = operation['name']
                event('tool.started', job_id=job_id, outcome=name)
                result = self.registry.get(name).run(image, operation.get('params', {}), self.context)
                image = result.image
                warnings.extend(result.warnings)
            if self._cancelled(job_id):
                return
            try:
                self.repository.mutate(job_id, lambda current: current.finish(image, warnings))
            except InvalidTransition:
                if not self._cancelled(job_id):
                    raise
        except ToolExecutionError as error:
            self.repository.mutate(job_id, lambda current: current.fail(
                {'code': error.code, 'message': error.message,
                 'details': {**error.details, 'operation_index': index, 'operation': name}}))
        except Exception:
            logger.error('Worker failed')
            event('job.error', job_id=job_id, code='internal_error', level='ERROR')
            self.repository.mutate(job_id, lambda current: current.fail(
                {'code': 'internal_error', 'message': 'Processing failed', 'details': {}}))

    def recover_after_restart(self):
        for job in self.repository.all():
            if job.status == 'running':
                self.repository.mutate(job.id, lambda current: current.restart())
