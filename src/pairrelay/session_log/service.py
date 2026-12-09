from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from ..byte_frames.contracts import Issue
from ..byte_frames.service import Scanner, inspect_cursor
from ..judgment_wire.contracts import Judgment, identifier, stable
from ..judgment_wire.service import read_frames
from .contracts import Replay, Session


class Sessions:
    def __init__(self, filename):
        if str(filename) != ':memory:':
            Path(filename).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(filename), isolation_level=None, timeout=10)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.executescript('''CREATE TABLE IF NOT EXISTS eval_streams(name TEXT PRIMARY KEY, state TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS eval_blocks(stream TEXT REFERENCES eval_streams(name), seq INTEGER NOT NULL, seal TEXT NOT NULL,
              result TEXT NOT NULL, PRIMARY KEY(stream,seq));
            CREATE TABLE IF NOT EXISTS eval_events(stream TEXT REFERENCES eval_streams(name), offset INTEGER NOT NULL, final_byte INTEGER NOT NULL,
              payload TEXT NOT NULL, PRIMARY KEY(stream,offset));
            CREATE TABLE IF NOT EXISTS eval_faults(stream TEXT REFERENCES eval_streams(name), start INTEGER NOT NULL,
              stop INTEGER NOT NULL, code TEXT NOT NULL, PRIMARY KEY(stream,start));''')

    def close(self):
        self.db.close()

    @contextmanager
    def atomic(self):
        self.db.execute('BEGIN IMMEDIATE')
        try:
            yield self.db
        except BaseException:
            self.db.rollback()
            raise
        else:
            self.db.commit()

    def begin(self, stream, limit=8192):
        model = Session.open(stream, limit)
        with self.atomic() as db:
            db.execute('INSERT OR IGNORE INTO eval_streams VALUES(?,?)', (stream, stable(model.store())))
            actual = self.read(stream)
            if actual.limit != limit:
                raise ValueError('existing stream uses another limit')
        return self.inspect(actual)

    def read(self, stream):
        row = self.db.execute('SELECT state FROM eval_streams WHERE name=?', (identifier(stream),)).fetchone()
        if not row:
            raise ValueError('unknown stream')
        return Session.restore(json.loads(row[0]))

    def feed(self, stream, sequence, binary, final=False):
        if type(sequence) is not int or sequence < 0 or not isinstance(binary, bytes) or type(final) is not bool:
            raise ValueError('invalid transport chunk')
        if len(binary) > 256 * 1024:
            raise ValueError('chunk limit exceeded')
        sig = sha256(bytes([final]) + binary).hexdigest()
        with self.atomic() as db:
            active = self.read(stream)
            known = db.execute('SELECT seal,result FROM eval_blocks WHERE stream=? AND seq=?', (stream, sequence)).fetchone()
            if known:
                if sig != known[0]:
                    raise ValueError('conflicting transport retry')
                return replace(Replay.restore(json.loads(known[1])), retried=True)
            if sequence != active.next_sequence or active.closed:
                raise ValueError(f'expected open sequence {active.next_sequence}')
            scanned = Scanner(active.limit, active.cursor).feed(binary, final)
            judgments, syntax = read_frames(scanned.frames)
            problems = scanned.issues + syntax
            db.executemany('INSERT INTO eval_events VALUES(?,?,?,?)',
                           ((stream, offset, stop, stable(judgment.serial())) for offset, stop, judgment in judgments))
            db.executemany('INSERT INTO eval_faults VALUES(?,?,?,?)',
                           ((stream, issue.start, issue.stop, issue.code) for issue in problems))
            receipt = Replay(stream, sequence, active.cursor.offset, active.cursor.pending, tuple(offset for offset, _, _ in judgments), len(problems), final)
            active = replace(active, next_sequence=sequence + 1, closed=final)
            db.execute('UPDATE eval_streams SET state=? WHERE name=?', (stable(active.store()), stream))
            db.execute('INSERT INTO eval_blocks VALUES(?,?,?,?)', (stream, sequence, sig, stable(receipt.serial())))
        return receipt

    def events(self, stream, until=None):
        current = self.read(stream)
        limit = current.cursor.offset if until is None else until
        if type(limit) is not int or not 0 <= limit <= current.cursor.offset:
            raise ValueError('invalid stream evidence cutoff')
        stmt = self.db.execute('SELECT offset,payload FROM eval_events WHERE stream=? AND final_byte<=? ORDER BY offset', (stream, limit))
        return tuple((offset, Judgment.parse(json.loads(item))) for offset, item in stmt)

    def issues(self, stream):
        self.read(stream)
        return tuple(Issue(start, stop, code) for start, stop, code in self.db.execute(
            'SELECT start,stop,code FROM eval_faults WHERE stream=? ORDER BY start', (stream,)))

    def inspect(self, current):
        return {'stream': current.name, 'sequence': current.next_sequence, 'closed': current.closed,
                'events': self.db.execute('SELECT count(*) FROM eval_events WHERE stream=?', (current.name,)).fetchone()[0],
                **inspect_cursor(current.cursor, current.limit)}

    def streams(self):
        return [self.inspect(Session.restore(json.loads(item))) for (item,) in self.db.execute('SELECT state FROM eval_streams ORDER BY name')]

    def reconcile(self, stream):
        state = self.read(stream)
        receipts = [Replay.restore(json.loads(row[0])) for row in self.db.execute('SELECT result FROM eval_blocks WHERE stream=? ORDER BY seq', (stream,))]
        event_offsets = [pos for pos, _ in self.events(stream)]
        indices = [chunk.sequence for chunk in receipts]
        offsets = [offset for receipt in receipts for offset in receipt.events]
        problems = self.issues(stream)
        valid = offsets == event_offsets and indices == list(range(state.next_sequence)) and sum(row.fault_count for row in receipts) == len(problems)
        return {'stream': stream, 'valid': valid, 'chunks': len(receipts), 'events': len(offsets), 'faults': len(problems), 'seal': state.identity}
