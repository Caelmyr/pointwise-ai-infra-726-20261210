from base64 import b64decode, b64encode
from dataclasses import dataclass, field

START = 30
END = 10


@dataclass(frozen=True, slots=True)
class Frame:
    start: int
    stop: int
    payload: bytes

    def serial(self):
        return {'start': self.start, 'stop': self.stop, 'encoded': b64encode(self.payload).decode('ascii')}


@dataclass(frozen=True, slots=True)
class Issue:
    start: int
    stop: int
    code: str

    def serial(self):
        return {'code': self.code, 'start': self.start, 'stop': self.stop}


@dataclass(slots=True)
class Cursor:
    offset: int = 0
    start: int | None = None
    payload: bytearray = field(default_factory=bytearray)
    discarding: bool = False
    noise_start: int | None = None
    high_water: int = 0

    @property
    def pending(self):
        return len(self.payload)

    def snapshot(self):
        return {'offset': self.offset, 'start': self.start, 'payload': b64encode(self.payload).decode('ascii'),
                'discarding': self.discarding, 'noise_start': self.noise_start, 'high_water': self.high_water}

    @classmethod
    def restore(cls, state):
        cursor = cls(state['offset'], state['start'], bytearray(b64decode(state['payload'], validate=True)),
                     state['discarding'], state['noise_start'], state['high_water'])
        if cursor.offset < 0 or (cursor.start is not None and not 0 <= cursor.start < cursor.offset):
            raise ValueError('invalid frame position')
        if cursor.start is None and (cursor.payload or cursor.discarding):
            raise ValueError('nonempty carry without delimiter')
        if cursor.noise_start is not None and not 0 <= cursor.noise_start < cursor.offset:
            raise ValueError('invalid noise position')
        if cursor.high_water < cursor.pending or cursor.discarding and cursor.payload:
            raise ValueError('invalid frame carry')
        return cursor


@dataclass(frozen=True, slots=True)
class Parsed:
    frames: tuple[Frame, ...]
    issues: tuple[Issue, ...]
    read: int

    def serial(self):
        return {'frames': len(self.frames), 'issues': [issue.serial() for issue in self.issues], 'read': self.read}
