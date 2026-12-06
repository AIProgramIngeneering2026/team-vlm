"""SQLite adapter. Each mutation loads a fresh Job under a write transaction.

PNG BLOBs make state, result and history part of the SAME SQLite transaction.
Connections are short lived and never shared between worker/request threads.
"""
import io
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from PIL import Image as PILImage
from .contracts import Image
from .errors import DomainError
from .job import Job


def utcnow():
    return datetime.now(timezone.utc)


def encode(image):
    if image is None:
        return None
    stream = io.BytesIO()
    image.pixels().save(stream, format='PNG')
    return stream.getvalue()


def decode(data):
    if data is None:
        return None
    with PILImage.open(io.BytesIO(data)) as pixels:
        return Image(pixels)


class SQLiteJobRepository:
    def __init__(self, database, clock=utcnow):
        self.database, self.clock = str(database), clock

    def connect(self):
        connection = sqlite3.connect(self.database, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys=ON')
        return connection

    def _load(self, connection, job_id):
        row = connection.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
        if row is None:
            raise KeyError(job_id)
        job = Job.restore(json.loads(row['snapshot']), decode(row['input_png']), decode(row['result_png']))
        job.times = {key: row[key] for key in ('created_at', 'started_at', 'finished_at', 'updated_at', 'result_expires_at')}
        return job

    def get(self, job_id):
        connection = self.connect()
        try:
            return self._load(connection, job_id)
        finally:
            connection.close()

    def all(self):
        connection = self.connect()
        try:
            return tuple(self._load(connection, row[0]) for row in connection.execute('SELECT id FROM jobs'))
        finally:
            connection.close()

    def _insert(self, connection, job):
        now = self.clock().isoformat()
        connection.execute('INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?)',
                           (job.id, json.dumps(job.snapshot()), encode(job.image), encode(job.result),
                            now, None, None, now, None))
        self._history(connection, job, now)

    def _history(self, connection, job, now):
        connection.execute('INSERT INTO job_history(job_id,status,recorded_at) VALUES (?,?,?)',
                           (job.id, job.status, now))

    def add(self, job):
        connection = self.connect()
        try:
            with connection:
                self._insert(connection, job)
        finally:
            connection.close()

    def _replay(self, connection, key, fingerprint):
        row = connection.execute('SELECT * FROM idempotency_keys WHERE key=? AND expires_at>?',
                                 (key, self.clock().isoformat())).fetchone()
        if row is None:
            return None
        if row['fingerprint'] != fingerprint:
            raise DomainError('idempotency_key_conflict', 'Key already used with different content')
        return self._load(connection, row['job_id'])

    def replay(self, key, fingerprint):
        connection = self.connect()
        try:
            return self._replay(connection, key, fingerprint)
        finally:
            connection.close()

    def create_once(self, job, key, fingerprint):
        connection = self.connect()
        try:
            with connection:
                connection.execute('BEGIN IMMEDIATE')
                existing = self._replay(connection, key, fingerprint)
                if existing is not None:
                    return existing, False
                connection.execute('DELETE FROM idempotency_keys WHERE key=?', (key,))
                self._insert(connection, job)
                expiry = (self.clock() + timedelta(hours=24)).isoformat()
                connection.execute('INSERT INTO idempotency_keys VALUES (?,?,?,?)', (key, fingerprint, job.id, expiry))
            return self.get(job.id), True
        finally:
            connection.close()

    def mutate(self, job_id, action):
        connection = self.connect()
        try:
            with connection:
                connection.execute('BEGIN IMMEDIATE')
                job = self._load(connection, job_id)
                previous = job.status
                action(job)  # Domain Job owns ALL transition rules.
                now = self.clock()
                times = dict(job.times, updated_at=now.isoformat())
                if previous == 'created' and job.status == 'running':
                    times['started_at'] = now.isoformat()
                if job.status in ('done', 'failed', 'cancelled'):
                    times['finished_at'] = now.isoformat()
                if job.status == 'done':
                    times['result_expires_at'] = (now + timedelta(days=7)).isoformat()
                connection.execute('UPDATE jobs SET snapshot=?,result_png=?,started_at=?,finished_at=?,updated_at=?,result_expires_at=? WHERE id=?',
                                   (json.dumps(job.snapshot()), encode(job.result), times['started_at'], times['finished_at'],
                                    times['updated_at'], times['result_expires_at'], job_id))
                self._history(connection, job, now.isoformat())
            return self.get(job_id)
        finally:
            connection.close()
