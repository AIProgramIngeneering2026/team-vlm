"""Offline atomic copy to an empty, already migrated PostgreSQL database."""
import argparse
import sqlite3
from .postgres_repository import Connection

def transfer(source, target):
    src = sqlite3.connect(f'file:{source}?mode=ro', uri=True)
    dst = Connection(target)
    try:
        with dst:
            dst.execute('LOCK TABLE jobs, job_history, idempotency_keys IN EXCLUSIVE MODE')
            for table in ('jobs', 'job_history', 'idempotency_keys'):
                if dst.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone():
                    raise ValueError('Target must be empty')
                cursor = src.execute(f'SELECT * FROM {table}')
                columns = [item[0] for item in cursor.description]
                if table == 'job_history': columns.remove('seq')
                indexes = [next(i for i, d in enumerate(cursor.description) if d[0] == c) for c in columns]
                for row in cursor:
                    dst.execute(f"INSERT INTO {table} ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
                                tuple(row[i] for i in indexes))
    finally:
        src.close()
        dst.close()

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('source')
    parser.add_argument('target')
    args = parser.parse_args()
    transfer(args.source, args.target)
