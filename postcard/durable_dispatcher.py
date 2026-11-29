"""Dispatcher variant using the repository's transactional mutation port."""
import logging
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
        image, warnings = job.image, []
        index, name = None, None
        try:
            for index, operation in enumerate(job.operations):
                if self._cancelled(job_id):
                    return
                name = operation['name']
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
            logger.exception('Worker failed for %s', job_id)
            self.repository.mutate(job_id, lambda current: current.fail(
                {'code': 'internal_error', 'message': 'Processing failed', 'details': {}}))

    def recover_after_restart(self):
        for job in self.repository.all():
            if job.status == 'running':
                self.repository.mutate(job.id, lambda current: current.restart())
