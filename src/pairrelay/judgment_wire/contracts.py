from dataclasses import dataclass
from hashlib import sha256
import json
import re

ID = re.compile(r'[A-Za-z][A-Za-z0-9_./-]{0,79}\Z')
KINDS = ('pair', 'vote', 'seal')
CHOICES = {'left', 'right', 'tie', 'abstain'}
FIELDS = {'pair': {'left', 'right', 'prompt'}, 'vote': {'judge', 'rev', 'choice', 'note'}, 'seal': {'revisions'}}


def identifier(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError('invalid identity')
    return value


def text(value, maximum=4096):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError('invalid text value')
    try:
        value.encode('utf-8')
    except UnicodeEncodeError as error:
        raise ValueError('text contains an unpaired surrogate') from error
    return value


def positive(value):
    if type(value) is not int or not 1 <= value <= 2**31 - 1:
        raise ValueError('revision must be positive')
    return value


def stable(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def checksum(value):
    return sha256(stable(value).encode('utf-8')).hexdigest()


@dataclass(frozen=True, slots=True)
class Judgment:
    event: str
    pair: str
    kind: str
    terms: dict

    @classmethod
    def parse(cls, raw):
        if not isinstance(raw, dict):
            raise ValueError('event must be an object')
        key = raw.get('kind')
        if not isinstance(key, str) or key not in KINDS:
            raise ValueError('unknown event type')
        if raw.keys() != FIELDS[key] | {'event', 'pair', 'kind'}:
            raise ValueError('unexpected event fields')
        if key == 'pair':
            terms = {field: text(raw[field]) for field in sorted(FIELDS[key])}
            if terms['left'] == terms['right']:
                raise ValueError('pair alternatives are identical')
        elif key == 'vote':
            choice = raw['choice']
            if not isinstance(choice, str) or choice not in CHOICES:
                raise ValueError('unknown vote choice')
            terms = {'judge': identifier(raw['judge']), 'rev': positive(raw['rev']), 'choice': choice, 'note': text(raw['note'], 2048)}
        else:
            incoming = raw['revisions']
            if not isinstance(incoming, dict) or not 1 <= len(incoming) <= 64:
                raise ValueError('seal must contain between one and 64 judge revisions')
            terms = {'revisions': {identifier(judge): positive(rev) for judge, rev in sorted(incoming.items())}}
        return cls(identifier(raw['event']), identifier(raw['pair']), key, terms)

    def serial(self):
        return {'event': self.event, 'pair': self.pair, 'kind': self.kind, **self.terms}

    @property
    def fingerprint(self):
        document = self.serial()
        document.pop('event')
        return checksum(document)
