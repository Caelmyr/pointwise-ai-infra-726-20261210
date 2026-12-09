from base64 import b64decode
from binascii import Error
from pathlib import Path
from .byte_frames.service import fault_profile, assess_ranges
from .judgment_wire.service import summarize_events, language_evidence, judge_activity, event_bounds, event_variants
from .preference_export.service import prepare, review
from .release_index.service import Releases
from .session_log.service import Sessions
from .verdict_gate.contracts import Rule


class PairRelay:
    def __init__(self, path):
        self.sessions = Sessions(path)
        self.releases = Releases(self.sessions)

    def close(self):
        self.sessions.close()

    def open(self, stream, limit=8192):
        return self.sessions.begin(stream, limit)

    def feed(self, stream, sequence, encoded, final=False):
        if not isinstance(encoded, str) or len(encoded) > 350000:
            raise ValueError('invalid encoded chunk length')
        try:
            raw = b64decode(encoded, validate=True)
        except (ValueError, Error) as cause:
            raise ValueError('invalid base64 transport') from cause
        return self.sessions.feed(stream, sequence, raw, final).serial()

    def load(self, stream, path, width, limit=8192):
        if type(width) is not int or not 1 <= width <= 256 * 1024:
            raise ValueError('invalid chunk width')
        state = self.open(stream, limit)
        with Path(path).open('rb') as source:
            source.seek(state['read'])
            index = state['sequence']
            if state['closed']:
                if source.read(1):
                    raise ValueError('cannot extend a closed input')
                return state
            while chunk := source.read(width):
                self.sessions.feed(stream, index, chunk)
                index += 1
            self.sessions.feed(stream, index, b'', True)
        return self.status(stream)

    def status(self, stream):
        return self.sessions.inspect(self.sessions.read(stream))

    def inspect(self, stream, until=None):
        state = self.sessions.read(stream)
        events = self.sessions.events(stream, until)
        issues = self.sessions.issues(stream)
        if until is not None:
            issues = tuple(entry for entry in issues if entry.stop <= until)
        overview = fault_profile(issues)
        return {'cursor': self.sessions.inspect(state), 'events': summarize_events(row for _, row in events),
                'issues': [entry.serial() for entry in issues], 'range_check': assess_ranges(issues, state.cursor.offset), 'issue_summary': overview, 'language': language_evidence(row for _, row in events),
                'judge_activity': judge_activity(row for _, row in events), 'event_bounds': event_bounds(events),
                'event_conflicts': event_variants(row for _, row in events), 'audit': self.sessions.reconcile(stream)}

    def bundle(self, stream, rule=None, until=None, mode='immediate'):
        if mode not in ('immediate', 'sealed'):
            raise ValueError('unknown evaluation mode')
        current = self.sessions.read(stream)
        stop = current.cursor.offset if until is None else until
        events = self.sessions.events(stream, stop)
        return self.releases.store(prepare(stream, stop, events, Rule.parse(**(rule or {})), mode))

    def publish(self, channel, expected, bundle, use='training', scope='sample'):
        result = self.releases.publish(channel, expected, bundle, use, scope)
        return self.releases.consume(channel, result.version)

    def gate(self, bundle):
        return self.releases.gate(bundle)

    def readback(self, channel, version=None):
        return self.releases.readback(channel, version)

    def consume(self, channel, version=None, pairs=None):
        return self.releases.consume(channel, version, pairs)

    def review(self, bundle):
        return review(self.releases.bundle(bundle))

    def compare(self, before, after):
        return self.releases.compare(before, after)

    def inventory(self, channel, version=None, maximum=128):
        return self.releases.inventory(channel, version, maximum)

    def receipt(self, channel, pairs, version=None):
        return self.releases.receipt(channel, version, pairs)

    def selected_pair(self, channel, pair, version=None):
        return self.releases.read_pair(channel, pair, version)
