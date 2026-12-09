from dataclasses import dataclass
from ..judgment_wire.contracts import checksum, identifier

SCOPES = ('sample', 'batch')


@dataclass(frozen=True, slots=True)
class Release:
    channel: str
    version: int
    bundle: str
    bundle_content: str
    use: str
    seal: str
    scope: str = 'sample'

    @classmethod
    def create(cls, channel, version, bundle, use, scope='sample'):
        if use not in ('training', 'review'):
            raise ValueError('consumer use must be training or review')
        if scope not in SCOPES:
            raise ValueError('release scope must be sample or batch')
        return cls(identifier(channel), version, bundle.identity, bundle.content, use,
                   checksum(bundle.policy), scope)

    def serial(self):
        return {'channel': self.channel, 'version': self.version, 'bundle': self.bundle,
                'bundle_content': self.bundle_content, 'use': self.use, 'policy_hash': self.seal,
                'scope': self.scope}

    @property
    def identity(self):
        return checksum(self.serial())

    @classmethod
    def restore(cls, raw):
        return cls(raw['channel'], raw['version'], raw['bundle'], raw['bundle_content'], raw['use'],
                   raw['policy_hash'], raw.get('scope', 'sample'))
