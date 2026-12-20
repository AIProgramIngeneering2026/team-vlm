"""Allowlisted JSON events: never serialize requests, params or exceptions."""
import json
import logging
from contextvars import ContextVar
from datetime import datetime, timezone

correlation = ContextVar('correlation', default=None)
logger = logging.getLogger('postcard.events')
def event(operation, *, job_id=None, outcome=None, code=None, level='INFO'):
    logger.log(getattr(logging, level), json.dumps(dict(
        time=datetime.now(timezone.utc).isoformat(), level=level,
        correlation_id=correlation.get(), job_id=job_id,
        operation=operation, outcome=outcome, code=code)))
def configure():
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter('%(message)s'))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
