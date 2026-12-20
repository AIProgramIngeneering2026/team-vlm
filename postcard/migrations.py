"""Explicit numbered SQL migrations; opening a repository never creates tables."""
import argparse
import sqlite3
from pathlib import Path


def migrate(database):
    if str(database).startswith(('postgresql://', 'postgres://')):
        from .postgres_repository import migrate as pg_migrate
        return pg_migrate(database)
    connection = sqlite3.connect(database, timeout=30, isolation_level=None)
    try:
        connection.execute('BEGIN IMMEDIATE')
        connection.execute('CREATE TABLE IF NOT EXISTS schema_versions (version TEXT PRIMARY KEY)')
        directory = Path(__file__).resolve().parent.parent / 'migrations'
        for path in sorted(directory.glob('[0-9]*.sql')):
            if connection.execute('SELECT 1 FROM schema_versions WHERE version=?', (path.name,)).fetchone():
                continue
            # Migrations contain simple DDL statements, without triggers or string semicolons.
            for statement in path.read_text(encoding='utf-8').split(';'):
                if statement.strip():
                    connection.execute(statement)
            connection.execute('INSERT INTO schema_versions VALUES (?)', (path.name,))
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--database', default='postcard.sqlite3')
    migrate(parser.parse_args().database)
