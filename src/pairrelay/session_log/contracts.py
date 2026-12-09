from dataclasses import dataclass
from ..byte_frames.contracts import Cursor
from ..byte_frames.service import checked_limit
from ..judgment_wire.contracts import checksum, identifier


@dataclass(frozen=True, slots=True)
class Session:
    name: str
    limit: int
    next_sequence: int
    closed: bool
    cursor: Cursor

    @classmethod
    def open(cls, name, limit):
        return cls(identifier(name), checked_limit(limit), 0, False, Cursor())

    def store(self):
        return {'name': self.name, 'limit': self.limit, 'next_sequence': self.next_sequence, 'closed': self.closed,
                'cursor': self.cursor.snapshot()}

    @classmethod
    def restore(cls, raw):
        return cls(identifier(raw['name']), checked_limit(raw['limit']), raw['next_sequence'], raw['closed'], Cursor.restore(raw['cursor']))

    @property
    def identity(self):
        return checksum(self.store())


@dataclass(frozen=True, slots=True)
class Replay:
    name: str
    sequence: int
    offset: int
    pending: int
    events: tuple[int, ...]
    fault_count: int
    closed: bool
    retried: bool = False

    def serial(self):
        return {'stream': self.name, 'sequence': self.sequence, 'offset': self.offset, 'pending': self.pending,
                'stored_offsets': list(self.events), 'fault_count': self.fault_count, 'closed': self.closed, 'retried': self.retried}

    @classmethod
    def restore(cls, item):
        return cls(item['stream'], item['sequence'], item['offset'], item['pending'], tuple(item['stored_offsets']), item['fault_count'], item['closed'], item['retried'])
