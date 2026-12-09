from dataclasses import dataclass
from ..judgment_wire.contracts import checksum, identifier


@dataclass(frozen=True, slots=True)
class Release:
    channel: str
    version: int
    bundle: str
    bundle_content: str
    use: str
    seal: str

    @classmethod
    def create(cls, channel, version, bundle, use):
        if use not in ('training', 'review'):
            raise ValueError('consumer use must be training or review')
        return cls(identifier(channel), version, bundle.identity, bundle.content, use, checksum(bundle.policy))

    def serial(self):
        return {'channel': self.channel, 'version': self.version, 'bundle': self.bundle,
                'bundle_content': self.bundle_content, 'use': self.use, 'policy_hash': self.seal}

    @property
    def identity(self):
        return checksum(self.serial())

    @classmethod
    def restore(cls, raw):
        return cls(raw['channel'], raw['version'], raw['bundle'], raw['bundle_content'], raw['use'], raw['policy_hash'])
