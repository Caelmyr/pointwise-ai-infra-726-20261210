from collections import Counter
from .contracts import Cursor, END, Frame, Issue, Parsed, START


def checked_limit(maximum):
    if type(maximum) is not int or not 64 <= maximum <= 65536:
        raise ValueError('frame limit must be within 64 to 65536 bytes')
    return maximum


class Scanner:
    def __init__(self, maximum=8192, cursor=None):
        self.maximum = checked_limit(maximum)
        self.cursor = cursor if cursor is not None else Cursor()
        if self.cursor.high_water > self.maximum:
            raise ValueError('restored carry exceeds frame limit')

    def feed(self, block, final=False):
        if not isinstance(block, bytes) or type(final) is not bool:
            raise ValueError('expected bytes and a boolean final marker')
        state = self.cursor
        frames, issues = [], []
        for fragment, value in enumerate(block):
            offset = state.offset + fragment
            if value == START:
                self._restart(offset, issues)
            elif state.start is None:
                if state.noise_start is None and value not in b' \t\r\n':
                    state.noise_start = offset
            elif value == END:
                self._end(offset + 1, frames, issues)
            elif not state.discarding:
                if state.pending == self.maximum:
                    state.payload.clear()
                    state.discarding = True
                else:
                    state.payload.append(value)
                    state.high_water = max(state.high_water, state.pending)
        state.offset += len(block)
        if final:
            self._restart(state.offset, issues, False)
        return Parsed(tuple(frames), tuple(issues), len(block))

    def _restart(self, offset, issues, begin=True):
        current = self.cursor
        if current.start is not None:
            problem = 'frame-too-large' if current.discarding else 'unfinished-frame'
            issues.append(Issue(current.start, offset, problem))
        if current.noise_start is not None:
            issues.append(Issue(current.noise_start, offset, 'outside-frame'))
        current.start = offset if begin else None
        current.payload.clear()
        current.noise_start = None
        current.discarding = False

    def _end(self, stop, frames, issues):
        current = self.cursor
        if current.discarding:
            issues.append(Issue(current.start, stop, 'frame-too-large'))
        elif not current.payload or current.payload.isspace():
            issues.append(Issue(current.start, stop, 'empty-frame'))
        else:
            frames.append(Frame(current.start, stop, bytes(current.payload)))
        current.start = None
        current.payload.clear()
        current.discarding = False


def scan(chunks, maximum=8192):
    scanner = Scanner(maximum)
    frames, issues = [], []
    for previous in chunks:
        result = scanner.feed(previous)
        frames.extend(result.frames)
        issues.extend(result.issues)
    issues.extend(scanner.feed(b'', True).issues)
    return Parsed(tuple(frames), tuple(issues), scanner.cursor.offset)


def fault_profile(issues):
    counted = Counter(issue.code for issue in issues)
    loss = sum(issue.stop - issue.start for issue in issues)
    return {'counts': dict(sorted(counted.items())), 'skipped_bytes': loss,
            'first_offset': min((item.start for item in issues), default=None)}


def inspect_cursor(cursor, configured):
    return {'read': cursor.offset, 'buffered': cursor.pending, 'high_water': cursor.high_water,
            'limit': configured, 'in_frame': cursor.start is not None, 'discarding': cursor.discarding}


def assess_ranges(issues, delivered):
    if type(delivered) is not int or delivered < 0:
        raise ValueError('invalid delivered byte count')
    previous = 0
    crossing, beyond = [], []
    for item in sorted(issues, key=lambda row: (row.start, row.stop)):
        if item.stop > delivered:
            beyond.append(item.start)
        if item.start < previous:
            crossing.append(item.start)
        previous = max(previous, item.stop)
    return {'valid': not (crossing or beyond), 'overlap_offsets': crossing, 'outside_offsets': beyond}
