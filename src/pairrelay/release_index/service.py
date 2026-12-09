import json
from ..judgment_wire.contracts import checksum, identifier, stable
from ..preference_export.contracts import Bundle
from ..preference_export.service import dataset, difference, review, verify, reconcile_export, stage_receipts, export_manifest, batch_chapters, find_preference, batch_gate, readback
from .contracts import Release, SCOPES


class Releases:
    def __init__(self, sessions):
        self.sessions = sessions
        self.db = sessions.db
        self.db.executescript('''CREATE TABLE IF NOT EXISTS preference_bundles(id TEXT PRIMARY KEY, stream TEXT NOT NULL, content TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS preference_releases(channel TEXT NOT NULL, version INTEGER NOT NULL, hash TEXT NOT NULL,
                content TEXT NOT NULL, PRIMARY KEY(channel,version));''')

    def store(self, bundle):
        if not verify(bundle)['valid']:
            raise ValueError('bundle verification failed')
        with self.sessions.atomic() as db:
            db.execute('INSERT OR IGNORE INTO preference_bundles VALUES(?,?,?)', (bundle.identity, bundle.stream, stable(bundle.serial())))
        return {'bundle': bundle.identity, 'content': bundle.content, **bundle.serial()}

    def bundle(self, identity):
        if not isinstance(identity, str):
            raise ValueError('invalid bundle identity')
        row = self.db.execute('SELECT content FROM preference_bundles WHERE id=?', (identity,)).fetchone()
        if not row:
            raise ValueError('unknown bundle')
        artifact = Bundle.restore(json.loads(row[0]))
        if artifact.identity != identity:
            raise ValueError('bundle was altered')
        return artifact

    def active(self, channel):
        return self.db.execute('SELECT coalesce(max(version),0) FROM preference_releases WHERE channel=?', (identifier(channel),)).fetchone()[0]

    def gate(self, bundle):
        candidate = self.bundle(bundle)
        report = batch_gate(candidate)
        if candidate.policy.get('mode') != 'sealed':
            report['rejected_reason'] = 'batch-gate-requires-sealed-mode'
        return report

    def publish(self, channel, expected, bundle, use='training', scope='sample'):
        if scope not in SCOPES:
            raise ValueError('release scope must be sample or batch')
        candidate = self.bundle(bundle)
        stream_offsets = self.sessions.events(candidate.stream, candidate.offset)
        evidence = checksum([[position, event.serial()] for position, event in stream_offsets])
        if evidence != candidate.evidence:
            raise ValueError('published evidence differs')
        with self.sessions.atomic() as db:
            version = self.active(channel)
            if type(expected) is not int or expected != version:
                raise ValueError(f'stale channel version {version}')
            proposed = Release.create(channel, version + 1, candidate, use, scope)
            if version:
                old = self.pin(channel, version)
                if old.bundle == bundle and old.use == use and old.scope == scope:
                    return old
                if old.use != use:
                    raise ValueError('channel use cannot change')
                if old.scope != scope:
                    raise ValueError('channel release scope cannot change')
            if scope == 'batch':
                if use != 'training':
                    raise ValueError('batch scope is reserved for the stable training set')
                if candidate.policy.get('mode') != 'sealed':
                    raise ValueError('batch training release requires a sealed bundle')
                blocked = batch_gate(candidate)
                if not blocked['open']:
                    raise ValueError('batch gate blocked: ' + ', '.join(row['pair'] for row in blocked['blocking']))
            db.execute('INSERT INTO preference_releases VALUES(?,?,?,?)', (channel, proposed.version, proposed.identity, stable(proposed.serial())))
        return proposed

    def readback(self, channel, version=None):
        current = self.pin(channel, version)
        candidate = self.bundle(current.bundle)
        report = readback(candidate)
        report['release'] = current.serial()
        report['release_identity'] = current.identity
        report['evidence_intact'] = (current.bundle_content == candidate.content
                                     and current.seal == checksum(candidate.policy))
        return report

    def pin(self, channel, version=None):
        at = self.active(channel) if version is None else version
        if type(at) is not int or at <= 0:
            raise ValueError('no release for channel')
        record = self.db.execute('SELECT hash,content FROM preference_releases WHERE channel=? AND version=?', (identifier(channel), at)).fetchone()
        if record is None:
            raise ValueError('no release for channel')
        release = Release.restore(json.loads(record[1]))
        if release.identity != record[0] or release.version != at or release.channel != channel:
            raise ValueError('invalid release signature')
        return release

    def consume(self, channel, version=None, pairs=None):
        output = self.pin(channel, version)
        bundle = self.bundle(output.bundle)
        if output.bundle_content != bundle.content or output.seal != checksum(bundle.policy):
            raise ValueError('release evidence changed')
        if pairs is not None and (not isinstance(pairs, list) or any(not isinstance(key, str) for key in pairs)):
            raise ValueError('pairs must be an array of identities')
        result = (dataset(bundle, pairs) if output.use == 'training' else review(bundle))
        return {'release': output.serial(), 'hash': output.identity, 'payload': result}

    def history(self, channel):
        entries = (self.pin(channel, i) for i in range(1, self.active(channel) + 1))
        output = []
        for item in entries:
            candidate = self.bundle(item.bundle)
            output.append({**item.serial(), 'valid': item.bundle_content == candidate.content and item.seal == checksum(candidate.policy),
                           'training_eligible': len(candidate.rows), 'review_only': len(candidate.verdicts) - len(candidate.rows)})
        return output

    def sources(self, stream):
        self.sessions.read(stream)
        return [{'bundle': identity, 'offset': result.offset, 'content': result.content} for (identity,) in self.db.execute(
            'SELECT id FROM preference_bundles WHERE stream=? ORDER BY id', (stream,)) for result in (self.bundle(identity),)]

    def compare(self, before, after):
        left, right = self.bundle(before), self.bundle(after)
        return {'previous': before, 'current': after, 'same_policy': left.policy == right.policy,
                'same_evidence': left.evidence == right.evidence, 'row_changes': difference(left, right)}

    def review_history(self, channel, until=None):
        end = self.active(channel) if until is None else until
        if type(end) is not int or not 0 <= end <= self.active(channel):
            raise ValueError('invalid release boundary')
        output = []
        for version in range(1, end + 1):
            published = self.pin(channel, version)
            report = self.bundle(published.bundle)
            review_rows = [row for row in report.verdicts if not row.eligible]
            output.append({'version': version, 'review_count': len(review_rows), 'pair_ids': [row.pair for row in review_rows],
                           'bundle': published.bundle})
        return output

    def receipt(self, channel, version, pairs):
        current = self.pin(channel, version)
        if current.use != 'training':
            raise ValueError('a review-only release has no training consumer')
        report = self.bundle(current.bundle)
        return {'release': current.identity, 'version': current.version, **reconcile_export(report, pairs)}

    def inventory(self, channel, version=None, maximum=128):
        current = self.pin(channel, version)
        report = self.bundle(current.bundle)
        if current.use == 'review':
            return {'release': current.identity, 'stages': [item for item in stage_receipts(report) if item['state'] == 'awaiting-review']}
        return {'release': current.identity, 'manifest': export_manifest(report), 'chapters': batch_chapters(report, maximum)}

    def read_pair(self, channel, pair, version=None):
        current = self.pin(channel, version)
        result = {'release': current.identity, 'version': current.version}
        if current.use == 'review':
            raise ValueError('pair export is unavailable on a review channel')
        bundle = self.bundle(current.bundle)
        return {**result, **find_preference(bundle, identifier(pair))}
