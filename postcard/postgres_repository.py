"""PostgreSQL adapter reuses snapshot encoding and transactional domain operations.
Short transactions serialize writers; one application instance is supported.
"""
from .sqlite_repository import SQLiteJobRepository

class Row(dict):
    def __getitem__(self, key):
        return list(self.values())[key] if isinstance(key, int) else super().__getitem__(key)

class Cursor:
    def __init__(self, cursor): self.cursor = cursor
    def fetchone(self):
        value = self.cursor.fetchone()
        return None if value is None else Row(value)
    def __iter__(self): return (Row(row) for row in self.cursor)

class Connection:
    def __init__(self, dsn):
        import psycopg
        from psycopg.rows import dict_row
        self.raw = psycopg.connect(dsn, connect_timeout=2, row_factory=dict_row,
                                   options='-c statement_timeout=3000 -c lock_timeout=3000')
    def execute(self, sql, params=()):
        if sql == 'BEGIN IMMEDIATE':
            sql = 'LOCK TABLE jobs, idempotency_keys IN EXCLUSIVE MODE'
        return Cursor(self.raw.execute(sql.replace('?', '%s'), params))
    def __enter__(self): return self
    def __exit__(self, kind, value, tb):
        self.raw.rollback() if kind else self.raw.commit()
    def close(self): self.raw.close()

class PostgresJobRepository(SQLiteJobRepository):
    def connect(self): return Connection(self.database)

def migrate(dsn):
    from pathlib import Path
    connection = Connection(dsn)
    try:
        with connection:
            connection.execute('SELECT pg_advisory_xact_lock(7004)')
            connection.execute('CREATE TABLE IF NOT EXISTS schema_versions (version TEXT PRIMARY KEY)')
            directory = Path(__file__).resolve().parent.parent / 'migrations_postgres'
            for path in sorted(directory.glob('*.sql')):
                if not connection.execute('SELECT 1 FROM schema_versions WHERE version=?', (path.name,)).fetchone():
                    for statement in path.read_text().split(';'):
                        if statement.strip(): connection.execute(statement)
                    connection.execute('INSERT INTO schema_versions VALUES (?)', (path.name,))
    finally: connection.close()
