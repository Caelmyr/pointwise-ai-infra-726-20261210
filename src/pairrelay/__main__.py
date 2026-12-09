import argparse
import json
import math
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
    view = app.bundle('consonance')
    action = app.publish('train', app.releases.active('train'), view['bundle'])
    return {'stream': app.status('consonance'), 'summary': view['audit']['verdicts'], 'published': action}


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
                        app.sessions.feed('trial', block, payload[index:index + 4096], index + 4096 >= len(payload))
                    issued = app.bundle('trial')
                    plan = app.publish('consumer', 0, issued['bundle'])
                finally:
                    app.close()
            outcomes.append(perf_counter() - start)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return {'pairs': size, 'bytes': len(payload), 'exported': plan['payload']['count'],
            'p95_s': sorted(outcomes)[math.ceil(.95 * len(outcomes)) - 1], 'peak_bytes': peak}


def main():
    parser = argparse.ArgumentParser(description='PairRelay preference review transport and release')
    parser.add_argument('--db', default='state/evaluation.sqlite')
    actions = parser.add_subparsers(dest='verb', required=True)
    actions.add_parser('demo')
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
