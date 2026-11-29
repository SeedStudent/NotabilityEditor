"""Single-writer, durable local checkpoints; connections never cross threads."""
import json
import sqlite3
from contextlib import contextmanager


@contextmanager
def connection(folder):
    db = sqlite3.connect(str(folder / 'checkpoints.sqlite3'), timeout=5,
                         isolation_level=None)
    try:
        mode = db.execute('PRAGMA journal_mode=WAL').fetchone()[0]
        if mode.lower() != 'wal':
            raise OSError('无法启用本机事务日志')
        db.execute('PRAGMA synchronous=FULL')
        db.execute('CREATE TABLE IF NOT EXISTS checkpoint '
                   '(id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, payload BLOB NOT NULL)')
        yield db
    finally:
        db.close()


class CheckpointStore:
    """Session-owned connection, serialized by SaveSession.mutex.

    Keeping WAL open avoids a checkpoint + database fsync on every short save.
    SQLite FULL still flushes the committed WAL before acknowledging a save.
    """
    def __init__(self,folder):
        self.folder=folder
        self.db=None

    def open(self):
        if self.db is None:
            db=sqlite3.connect(str(self.folder/'checkpoints.sqlite3'),timeout=5,
                               isolation_level=None,check_same_thread=False)
            try:
                if db.execute('PRAGMA journal_mode=WAL').fetchone()[0].lower()!='wal':
                    raise OSError('无法启用本机事务日志')
                db.execute('PRAGMA synchronous=FULL')
                db.execute('CREATE TABLE IF NOT EXISTS checkpoint '
                           '(id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, payload BLOB NOT NULL)')
            except BaseException:
                db.close();raise
            self.db=db
        return self.db

    def close(self):
        if self.db is not None:
            self.db.close();self.db=None


def commit(folder, payload, *, store=None):
    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode('utf8')
    from contextlib import nullcontext
    with (nullcontext(store.open()) if store is not None else connection(folder)) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            db.execute('INSERT INTO checkpoint VALUES(1,?,?) '
                       'ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,payload=excluded.payload '
                       'WHERE checkpoint.revision <= excluded.revision',
                       (payload['revision'], encoded))
            db.execute('COMMIT')
        except BaseException:
            if db.in_transaction:
                db.execute('ROLLBACK')
            raise


def read(folder):
    # Existing database only: a missing/corrupt checkpoint is a recovery issue.
    db = sqlite3.connect((folder / 'checkpoints.sqlite3').as_uri() + '?mode=rw',
                         uri=True, timeout=5)
    try:
        row = db.execute('SELECT revision,payload FROM checkpoint WHERE id=1').fetchone()
        if row is None:
            raise ValueError('本机检查点缺失')
        value = json.loads(row[1])
        if value.get('revision') != row[0]:
            raise ValueError('本机检查点版本不一致')
        return value
    finally:
        db.close()
