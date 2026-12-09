from dataclasses import dataclass, field
from ..judgment_wire.contracts import Judgment, checksum


@dataclass(slots=True)
class Ballot:
    key: str
    template: Judgment | None = None
    votes: dict[str, dict[int, Judgment]] = field(default_factory=dict)
    seal: Judgment | None = None
    faults: set[str] = field(default_factory=set)
    events: int = 0

    @property
    def latest(self):
        return {actor: revisions[max(revisions)] for actor, revisions in sorted(self.votes.items())}

    @property
    def sealed(self):
        return self.seal is not None

    def snapshot(self):
        return {'pair': self.key, 'template': self.template.serial() if self.template else None,
                'votes': {actor: [row.serial() for _, row in sorted(revs.items())] for actor, revs in sorted(self.votes.items())},
                'seal': self.seal.serial() if self.seal else None, 'faults': sorted(self.faults), 'events': self.events}

    @property
    def identity(self):
        return checksum(self.snapshot())


@dataclass(frozen=True, slots=True)
class Folded:
    ballots: tuple[Ballot, ...]
    unique: int
    repeats: int
    conflicts: int

    def counts(self):
        return {'pairs': len(self.ballots), 'unique': self.unique, 'repeats': self.repeats, 'conflicts': self.conflicts}
