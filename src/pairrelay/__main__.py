import argparse
import json
import math
from base64 import b64encode
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from time import perf_counter
import tracemalloc
from .application import PairRelay
from .http_api import dispatch, OPERATIONS, serve
from .judgment_wire.contracts import stable
from .judgment_wire.service import encode, sample


def demo(app):
    source = Path(__file__).resolve().parents[2] / 'sample_data' / 'consonance.json'
    sample_rows = json.loads(source.read_text())
    app.open('consonance')
    if not app.status('consonance')['closed']:
        tape = encode(sample_rows)
        for sequence, offset in enumerate(range(0, len(tape), 149)):
            app.sessions.feed('consonance', sequence, tape[offset:offset + 149], offset + 149 >= len(tape))
    view = app.bundle('consonance', mode='sealed')
    action = app.publish('train', app.releases.active('train'), view['bundle'])
    preview = app.publish('desk', app.releases.active('desk'), view['bundle'], use='review')
    return {'stream': app.status('consonance'), 'summary': view['audit']['verdicts'],
            'published': action, 'review_preview': preview['payload']['proof']}


def fuzz(size, seed, frame_limit=8192):
    tape = encode(sample(size)) + b'\x1e{"bad": \xff}\n\x1e' + b'x' * (frame_limit + 17) + b'\n' + encode(sample(1)[:1]) + b'\x1ehalf'
    changes = []
    chooser = Random(seed)
    for sizes in ((1,), (73, 85), (len(tape),), tuple(chooser.randrange(19, 381) for _ in range(30))):
        app = PairRelay(':memory:')
        try:
            app.open('drive', frame_limit)
            offset = 0
            sequence = 0
            while offset < len(tape):
                amount = min(256 * 1024, sizes[sequence % len(sizes)])
                app.sessions.feed('drive', sequence, tape[offset:offset + amount], offset + amount >= len(tape))
                offset += amount
                sequence += 1
            report = app.bundle('drive')
            sanity = app.inspect('drive')
            changes.append({'width': sizes[0], 'content': report['content'], 'issues': sanity['issues'],
                            'high_water': sanity['cursor']['high_water']})
        finally:
            app.close()
    return {'bytes': len(tape), 'equal': all(row['content'] == changes[0]['content'] and row['issues'] == changes[0]['issues'] for row in changes),
            'partition_replays': changes}


def bench(size):
    payload = encode(sample(size))
    outcomes, peak = [], 0
    tracemalloc.start()
    try:
        for _ in range(4):
            start = perf_counter()
            with TemporaryDirectory() as directory:
                app = PairRelay(Path(directory) / 'cycle.sqlite')
                try:
                    app.open('trial')
                    for block, index in enumerate(range(0, len(payload), 4096)):
                        app.sessions.feed('trial', block, payload[index:index + 4096],
                                          index + 4096 >= len(payload))
                    # Human preview and training release from the same sealed evidence window.
                    sealed = app.bundle('trial', mode='sealed')
                    preview = app.publish('desk', 0, sealed['bundle'], use='review')
                    released = app.publish('consumer', 0, sealed['bundle'])
                    # A second per-sample generation proves incremental publishing still works.
                    again = app.publish('consumer', 1, sealed['bundle'])
                    plan = app.consume('consumer', again['release']['version'])
                    readback = app.readback('consumer', plan['release']['version'])
                    if plan['payload']['count'] != size or len(readback['rows']) != size:
                        raise RuntimeError('bench export count mismatch')
                    if not all(row['downstream'] is not None for row in readback['rows']):
                        raise RuntimeError('bench readback missing downstream records')
                    if preview['payload']['review']:
                        raise RuntimeError('bench expected an empty review queue for sealed samples')
                finally:
                    app.close()
            outcomes.append(perf_counter() - start)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return {'pairs': size, 'bytes': len(payload), 'exported': plan['payload']['count'],
            'review_queue': len(preview['payload']['review']),
            'p95_s': sorted(outcomes)[math.ceil(.95 * len(outcomes)) - 1], 'peak_bytes': peak}


def _http_feed(app, stream, sequence, block, final=False):
    body = {'stream': stream, 'sequence': sequence,
            'encoded': b64encode(block).decode('ascii'), 'final': final}
    status, result = dispatch(app, 'POST', '/api/feed', body)
    if status != 200:
        raise ValueError(stable(result))
    return result


def _replay_scenario(tape, phase_one, stable_cutoff, width=4096, rule=None, limit=8192):
    """Run the same byte tape through the byte-file API and the HTTP API independently."""
    from .verdict_gate.contracts import Rule
    policy = rule or Rule.parse().serial()
    records = {}
    with TemporaryDirectory() as directory:
        for entry in ('byte', 'http'):
            app = PairRelay(Path(directory) / f'{entry}.sqlite')
            try:
                app.open('drive', limit)
                sequence, offset = 0, 0
                if entry == 'byte':
                    while offset < phase_one:
                        amount = min(width, phase_one - offset)
                        app.sessions.feed('drive', sequence, tape[offset:offset + amount])
                        offset, sequence = offset + amount, sequence + 1
                else:
                    while offset < phase_one:
                        amount = min(width, phase_one - offset)
                        _http_feed(app, 'drive', sequence, tape[offset:offset + amount])
                        offset, sequence = offset + amount, sequence + 1
                cutoff = app.status('drive')['read']
                naive = app.bundle('drive', rule=policy, until=cutoff, mode='immediate')
                pinned = app.bundle('drive', rule=policy, until=cutoff, mode='sealed')
                gate = app.gate(pinned['bundle'])
                preview = app.publish('desk', 0, pinned['bundle'], use='review')
                sample_release = app.publish('train', 0, pinned['bundle'])
                batch_error = None
                try:
                    app.publish('bulk', 0, pinned['bundle'], scope='batch')
                except ValueError as exc:
                    batch_error = str(exc)
                records[entry] = {
                    'cutoff_bytes': cutoff, 'naive': naive, 'pinned': pinned, 'gate': gate,
                    'review_pairs': [row['pair'] for row in preview['payload']['review']],
                    'training_pairs': [row['pair'] for row in sample_release['payload']['rows']],
                    'batch_blocked': batch_error,
                    'second_feed_sequence': sequence, 'second_feed_offset': offset}
            finally:
                app.close()
        # Continue both entries with the remaining bytes, including a transport retry.
        with TemporaryDirectory() as scratch:
            path = Path(scratch) / 'tape.bin'
            path.write_bytes(tape)
            byte_app = PairRelay(Path(directory) / 'byte.sqlite')
            http_app = PairRelay(Path(directory) / 'http.sqlite')
            try:
                state = byte_app.load('drive', path, width, limit)
                if not state['closed']:
                    raise RuntimeError('resumed stream did not reach its final marker')
                held = records['byte']['second_feed_sequence']
                marker = records['http']['second_feed_offset']
                retry_block = tape[marker:marker + min(width, 7)]
                _http_feed(http_app, 'drive', held, retry_block)
                retried = _http_feed(http_app, 'drive', held, retry_block)
                sequence = held + 1
                offset = marker + len(retry_block)
                while offset < len(tape):
                    amount = min(width, len(tape) - offset)
                    _http_feed(http_app, 'drive', sequence, tape[offset:offset + amount],
                               offset + amount >= len(tape))
                    offset, sequence = offset + amount, sequence + 1
                # Full stream still carries the conflicted pair: the whole-window gate must stay shut.
                full_sealed = byte_app.bundle('drive', rule=policy, mode='sealed')
                full_gate = byte_app.gate(full_sealed['bundle'])
                # A stable cutoff ending at p2's completed frame excludes the unresolved pairs and
                # opens the gate for the already sealed, resolved pairs in the same evidence window.
                for app, key in ((byte_app, 'byte'), (http_app, 'http')):
                    sealed = app.bundle('drive', rule=policy, until=stable_cutoff, mode='sealed')
                    gate = app.gate(sealed['bundle'])
                    release = app.publish('train', 1, sealed['bundle'])
                    bulk = app.publish('bulk', 0, sealed['bundle'], scope='batch')
                    readback = app.readback('bulk', bulk['release']['version'])
                    records[key].update({
                        'final_gate': gate, 'full_window_gate': full_gate,
                        'stable_cutoff': stable_cutoff,
                        'final_training': [row['pair'] for row in release['payload']['rows']],
                        'batch_version': bulk['release']['version'],
                        'batch_count': bulk['payload']['count'],
                        'readback_intact': readback['evidence_intact'],
                        'readback_rows': len(readback['rows']),
                        'cursor': app.status('drive'), 'http_retry': retried if key == 'http' else None})
            finally:
                byte_app.close()
                http_app.close()
    return records


def mismatch():
    """Reproduce the naive-export vs seal-pinned mismatch through both entry points."""
    early = [
        # p1: sealed first; a post-seal revision arrives before adjudication. Naive export would
        # adopt rev 2 (right); the seal pins rev 1 (left).
        {'event': 'p1/pair', 'pair': 'p1', 'kind': 'pair', 'prompt': '提示一', 'left': '左答', 'right': '右答'},
        {'event': 'p1/j1-1', 'pair': 'p1', 'kind': 'vote', 'judge': 'j1', 'rev': 1, 'choice': 'left', 'note': '初判'},
        {'event': 'p1/j2-1', 'pair': 'p1', 'kind': 'vote', 'judge': 'j2', 'rev': 1, 'choice': 'left', 'note': '初判'},
        {'event': 'p1/seal', 'pair': 'p1', 'kind': 'seal', 'revisions': {'j1': 1, 'j2': 1}},
        {'event': 'p1/j1-2', 'pair': 'p1', 'kind': 'vote', 'judge': 'j1', 'rev': 2, 'choice': 'right', 'note': '改判'},
        {'event': 'p1/j2-2', 'pair': 'p1', 'kind': 'vote', 'judge': 'j2', 'rev': 2, 'choice': 'right', 'note': '改判'},
        # p2: sealed but the pinned j2 vote is still missing inside the first evidence window.
        {'event': 'p2/pair', 'pair': 'p2', 'kind': 'pair', 'prompt': '提示二', 'left': '左答', 'right': '右答'},
        {'event': 'p2/j1-1', 'pair': 'p2', 'kind': 'vote', 'judge': 'j1', 'rev': 1, 'choice': 'right', 'note': '初判'},
        {'event': 'p2/seal', 'pair': 'p2', 'kind': 'seal', 'revisions': {'j1': 1, 'j2': 1}},
        # p4: sealed while rev 1 is pending; a newer revision cannot substitute for the pinned one.
        {'event': 'p4/pair', 'pair': 'p4', 'kind': 'pair', 'prompt': '提示四', 'left': '左答', 'right': '右答'},
        {'event': 'p4/j1-2', 'pair': 'p4', 'kind': 'vote', 'judge': 'j1', 'rev': 2, 'choice': 'left', 'note': '晚到改判'},
        {'event': 'p4/seal', 'pair': 'p4', 'kind': 'seal', 'revisions': {'j1': 1, 'j2': 1}},
    ]
    continuation = [
        {'event': 'p2/j2-1', 'pair': 'p2', 'kind': 'vote', 'judge': 'j2', 'rev': 1, 'choice': 'right', 'note': '补齐'},
        {'event': 'p4/j1-1', 'pair': 'p4', 'kind': 'vote', 'judge': 'j1', 'rev': 1, 'choice': 'right', 'note': '封存票补齐'},
        {'event': 'p4/j2-1', 'pair': 'p4', 'kind': 'vote', 'judge': 'j2', 'rev': 1, 'choice': 'right', 'note': '补齐'},
    ]
    late = [
        # p3: same judge, same revision, disagreeing ballots -> conflict stays in review forever.
        {'event': 'p3/pair', 'pair': 'p3', 'kind': 'pair', 'prompt': '提示三', 'left': '左答', 'right': '右答'},
        {'event': 'p3/j1-1', 'pair': 'p3', 'kind': 'vote', 'judge': 'j1', 'rev': 1, 'choice': 'left', 'note': '初判'},
        {'event': 'p3/j2-1a', 'pair': 'p3', 'kind': 'vote', 'judge': 'j2', 'rev': 1, 'choice': 'left', 'note': '初判'},
        {'event': 'p3/j2-1b', 'pair': 'p3', 'kind': 'vote', 'judge': 'j2', 'rev': 1, 'choice': 'right', 'note': '同修订冲突'},
        {'event': 'p3/seal', 'pair': 'p3', 'kind': 'seal', 'revisions': {'j1': 1, 'j2': 1}},
    ]
    base = early
    first_tape = encode(early)
    middle_tape = encode(continuation)
    tape = first_tape + middle_tape + encode(late)
    # Cutoff after p2/p4 completions but before p3's first frame: the batch window then
    # contains only the three resolvable pairs and the whole-batch gate can open.
    stable_cutoff = len(first_tape) + len(middle_tape)
    runs = _replay_scenario(tape, len(first_tape), stable_cutoff)
    byte, http = runs['byte'], runs['http']
    naive_rows = {row['pair']: row for row in byte['naive']['rows']}
    sealed_rows = {row['pair']: row for row in byte['pinned']['rows']}
    diverged = []
    for pair in sorted(set(naive_rows) | set(sealed_rows)):
        before, after = naive_rows.get(pair), sealed_rows.get(pair)
        if before is None or after is None or before['selection'] != after['selection']:
            diverged.append({'pair': pair,
                             'naive_selection': None if before is None else before['selection'],
                             'sealed_selection': None if after is None else after['selection'],
                             'sealed_revisions': None if after is None else after['revisions']})
    summary = {
        'entries_equivalent': {
            'naive_content': byte['naive']['content'] == http['naive']['content'],
            'sealed_content': byte['pinned']['content'] == http['pinned']['content'],
            'final_training': byte['final_training'] == http['final_training'],
            'readback_rows': byte['readback_rows'] == http['readback_rows']},
        'phase_one': {
            'cutoff_bytes': byte['cutoff_bytes'],
            'naive_winners': {row['pair']: row['selection'] for row in byte['naive']['rows']},
            'sealed_winners': {row['pair']: row['selection'] for row in byte['pinned']['rows']},
            'naive_adopts_votes_later_than_seal': diverged,
            'review_queue': byte['review_pairs'], 'sample_training': byte['training_pairs'],
            'batch_gate': byte['gate'], 'batch_blocked_reason': byte['batch_blocked']},
        'phase_two': {
            'full_window_gate_open': byte['full_window_gate']['open'],
            'full_window_blocking': [row['pair'] for row in byte['full_window_gate']['blocking']],
            'stable_cutoff_bytes': byte['stable_cutoff'],
            'stable_gate': byte['final_gate'], 'batch_version': byte['batch_version'],
            'batch_count': byte['batch_count'], 'readback_intact': byte['readback_intact'],
            'http_retry_deduped': http['http_retry']['retried'],
            'final_cursor': byte['cursor']}}
    return summary


def main():
    parser = argparse.ArgumentParser(description='PairRelay preference review transport and release')
    parser.add_argument('--db', default='state/evaluation.sqlite')
    actions = parser.add_subparsers(dest='verb', required=True)
    actions.add_parser('demo')
    actions.add_parser('mismatch')
    actions.add_parser('bench').add_argument('--size', type=int, default=240)
    replay = actions.add_parser('fuzz')
    replay.add_argument('--size', type=int, default=13)
    replay.add_argument('--seed', type=int, default=201)
    run = actions.add_parser('serve')
    run.add_argument('--host', default='127.0.0.1')
    run.add_argument('--port', type=int, default=8080)
    load = actions.add_parser('load')
    load.add_argument('stream')
    load.add_argument('filename')
    load.add_argument('--width', type=int, default=4096)
    load.add_argument('--limit', type=int, default=8192)
    operate = actions.add_parser('execute')
    operate.add_argument('action', choices=tuple(OPERATIONS))
    operate.add_argument('file')
    flags = parser.parse_args()
    if flags.verb == 'serve':
        return serve(flags.db, flags.host, flags.port)
    if flags.verb == 'bench':
        result = bench(flags.size)
    elif flags.verb == 'fuzz':
        result = fuzz(flags.size, flags.seed)
    elif flags.verb == 'mismatch':
        result = mismatch()
    else:
        app = PairRelay(flags.db)
        try:
            if flags.verb == 'demo':
                result = demo(app)
            elif flags.verb == 'load':
                result = app.load(flags.stream, flags.filename, flags.width, flags.limit)
            else:
                payload = json.loads(Path(flags.file).read_text(encoding='utf-8'))
                status, result = dispatch(app, 'POST', '/api/' + flags.action, payload)
                if status != 200:
                    parser.exit(2, stable(result) + '\n')
        finally:
            app.close()
    print(stable(result))


if __name__ == '__main__':
    main()
