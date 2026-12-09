from collections import Counter
from json import loads
from ..byte_frames.contracts import Issue, START, END
from .contracts import Judgment, stable


def strict_keys(fields):
    resulting = {}
    for key, value in fields:
        if key in resulting:
            raise ValueError('duplicate JSON key')
        resulting[key] = value
    return resulting


def unsupported_constant(_):
    raise ValueError('non-finite JSON constant')


def read_frames(frames):
    accepted, failures = [], []
    for frame in frames:
        try:
            doc = loads(frame.payload.decode('utf-8'), object_pairs_hook=strict_keys, parse_constant=unsupported_constant)
            item = Judgment.parse(doc)
        except UnicodeDecodeError:
            failures.append(Issue(frame.start, frame.stop, 'invalid-utf8'))
        except (ValueError, RecursionError):
            failures.append(Issue(frame.start, frame.stop, 'invalid-judgment'))
        else:
            accepted.append((frame.start, frame.stop, item))
    return tuple(accepted), tuple(failures)


def encode(events):
    start, end = bytes([START]), bytes([END])
    return b''.join(start + stable(item).encode('utf-8') + end for item in events)


def summarize_events(events):
    histogram = Counter(entry.kind for entry in events)
    return dict(sorted(histogram.items()))


def sample(count):
    rows = []
    for index in range(count):
        short = f'case-{index:06}'
        rows.append({'event': f'{short}/pair', 'pair': short, 'kind': 'pair', 'prompt': f'请核对候选 {index} 🌗',
                     'left': '给出引用\n与原句', 'right': '改写\"旧的解释\"'})
        winner = 'left' if index % 3 else 'right'
        for name in ['ada', 'ben']:
            rows.append({'event': f'{short}/{name}', 'pair': short, 'kind': 'vote', 'judge': name, 'rev': 1,
                         'choice': winner, 'note': f'理由 {index}: 依据可复核'})
        rows.append({'event': f'{short}/seal', 'pair': short, 'kind': 'seal', 'revisions': {'ada': 1, 'ben': 1}})
    return rows


def language_evidence(events):
    reports = {}
    for item in events:
        if item.kind != 'pair':
            continue
        scalar_sizes = {key: len(item.terms[key]) for key in ('prompt', 'left', 'right')}
        byte_sizes = {key: len(item.terms[key].encode('utf-8')) for key in scalar_sizes}
        reports.setdefault(item.pair, []).append({'event': item.event, 'unicode_scalars': scalar_sizes, 'wire_bytes': byte_sizes})
    return {key: sorted(value, key=lambda row: row['event']) for key, value in sorted(reports.items())}


def judge_activity(events):
    seen = {}
    for event in events:
        if event.kind != 'vote':
            continue
        name = event.terms['judge']
        counters = seen.setdefault(name, {'pairs': set(), 'choices': Counter(), 'revisions': []})
        counters['pairs'].add(event.pair)
        counters['choices'][event.terms['choice']] += 1
        counters['revisions'].append(event.terms['rev'])
    return {name: {'pairs': sorted(data['pairs']), 'choices': dict(sorted(data['choices'].items())),
                  'least_revision': min(data['revisions']), 'last_revision': max(data['revisions'])}
            for name, data in sorted(seen.items())}


def event_bounds(events):
    items = {}
    for offset, row in events:
        key = row.pair
        first, last, hits = items.setdefault(key, (offset, offset, 0))
        items[key] = (min(first, offset), max(last, offset), hits + 1)
    return [{'pair': key, 'first': value[0], 'last': value[1], 'received': value[2]} for key, value in sorted(items.items())]


def event_variants(events):
    outcomes = {}
    for item in events:
        outcomes.setdefault(item.event, set()).add(item.fingerprint)
    return sorted(key for key, entries in outcomes.items() if len(entries) > 1)
