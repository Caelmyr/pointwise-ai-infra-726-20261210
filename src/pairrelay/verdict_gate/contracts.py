from dataclasses import dataclass
from ..judgment_wire.contracts import checksum


@dataclass(frozen=True, slots=True)
class Rule:
    jurors: int
    margin: int

    @classmethod
    def parse(cls, jurors=2, margin=1):
        if type(jurors) is not int or not 1 <= jurors <= 64:
            raise ValueError('jurors must be between 1 and 64')
        if type(margin) is not int or not 1 <= margin <= jurors:
            raise ValueError('margin must be between 1 and juror requirement')
        return cls(jurors, margin)

    def serial(self):
        return {'jurors': self.jurors, 'margin': self.margin}

    @property
    def identity(self):
        return checksum(self.serial())


@dataclass(frozen=True, slots=True)
class Verdict:
    pair: str
    outcome: str
    winner: str | None
    left: int
    right: int
    ties: int
    abstentions: int
    reasons: tuple[str, ...]
    revisions: dict
    stable_evidence: bool

    @property
    def eligible(self):
        return self.outcome == 'ready'

    def serial(self):
        return {'pair': self.pair, 'outcome': self.outcome, 'winner': self.winner,
                'votes': {'left': self.left, 'right': self.right, 'tie': self.ties, 'abstain': self.abstentions},
                'reasons': list(self.reasons), 'revisions': self.revisions, 'stable_evidence': self.stable_evidence}

    @classmethod
    def restore(cls, item):
        votes = item['votes']
        return cls(item['pair'], item['outcome'], item['winner'], votes['left'], votes['right'], votes['tie'], votes['abstain'],
                   tuple(item['reasons']), item['revisions'], item['stable_evidence'])
