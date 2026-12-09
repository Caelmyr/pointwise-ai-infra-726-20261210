from dataclasses import dataclass
from ..judgment_wire.contracts import checksum
from ..verdict_gate.contracts import Verdict


@dataclass(frozen=True, slots=True)
class Preference:
    pair: str
    prompt: str
    chosen: str
    rejected: str
    revisions: dict
    selection: str
    confirmed: bool

    def serial(self):
        return {'pair': self.pair, 'prompt': self.prompt, 'chosen': self.chosen, 'rejected': self.rejected,
                'revisions': self.revisions, 'selection': self.selection, 'confirmed': self.confirmed}

    @classmethod
    def restore(cls, row):
        return cls(row['pair'], row['prompt'], row['chosen'], row['rejected'], row['revisions'], row['selection'], row['confirmed'])

    @property
    def identity(self):
        return checksum(self.serial())


@dataclass(frozen=True, slots=True)
class Bundle:
    stream: str
    offset: int
    evidence: str
    policy: dict
    rows: tuple[Preference, ...]
    verdicts: tuple[Verdict, ...]
    audit: dict

    def serial(self):
        return {'stream': self.stream, 'offset': self.offset, 'evidence': self.evidence, 'policy': self.policy,
                'rows': [row.serial() for row in self.rows], 'verdicts': [row.serial() for row in self.verdicts], 'audit': self.audit}

    @classmethod
    def restore(cls, row):
        return cls(row['stream'], row['offset'], row['evidence'], row['policy'], tuple(Preference.restore(entry) for entry in row['rows']),
                   tuple(Verdict.restore(entry) for entry in row['verdicts']), row['audit'])

    @property
    def identity(self):
        return checksum(self.serial())

    @property
    def content(self):
        doc = self.serial()
        doc.pop('offset')
        doc.pop('stream')
        return checksum(doc)
