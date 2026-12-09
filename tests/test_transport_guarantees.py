from base64 import b64encode
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from pairrelay.application import PairRelay
from pairrelay.byte_frames.service import Scanner, inspect_cursor, scan
from pairrelay.http_api import dispatch
from pairrelay.judgment_wire.service import encode
from test_judgment_wire import make_pair, vote


class TestTransportGuarantees(unittest.TestCase):
    def test_unclosed_frame_buffer_never_exceeds_configured_limit(self):
        for limit in (64, 256, 8192):
            scanner = Scanner(limit)
            scanner.feed(b'\x1e' + b'z' * (limit * 3))
            view = inspect_cursor(scanner.cursor, limit)
            self.assertLessEqual(view['buffered'], limit)
            self.assertEqual(view['high_water'], limit)
            self.assertTrue(view['discarding'])

    def test_restart_resumes_from_stored_byte_cursor_after_utf8_half_character(self):
        wire = encode([make_pair(), vote()])
        marker = wire.index('🌍'.encode()) + 1
        with TemporaryDirectory() as scratch:
            db = Path(scratch) / 'state.sqlite'
            source = Path(scratch) / 'tape.bin'
            source.write_bytes(wire)
            app = PairRelay(db)
            try:
                app.open('stream')
                app.sessions.feed('stream', 0, wire[:marker])
                self.assertEqual(app.status('stream')['read'], marker)
            finally:
                app.close()
            resumed = PairRelay(db)
            try:
                state = resumed.load('stream', source, 37)
                self.assertTrue(state['closed'])
                self.assertEqual(state['read'], len(wire))
                self.assertEqual(state['events'], 2)
                self.assertEqual(resumed.inspect('stream')['issues'], [])
            finally:
                resumed.close()

    def test_retransmitted_chunk_through_http_never_double_counts_votes(self):
        app = PairRelay(':memory:')
        self.addCleanup(app.close)
        dispatch(app, 'POST', '/api/open', {'stream': 'live'})
        block = encode([make_pair(), vote()])
        expected = [frame.start for frame in scan([block]).frames]
        body = {'stream': 'live', 'sequence': 0, 'encoded': b64encode(block).decode(), 'final': True}
        status, first = dispatch(app, 'POST', '/api/feed', body)
        self.assertEqual((status, first['stored_offsets']), (200, expected))
        status, retried = dispatch(app, 'POST', '/api/feed', body)
        self.assertEqual(status, 200)
        self.assertTrue(retried['retried'])
        self.assertEqual(retried['stored_offsets'], expected)
        status, report = dispatch(app, 'POST', '/api/inspect', {'stream': 'live'})
        self.assertEqual(status, 200)
        self.assertEqual(report['events'], {'pair': 1, 'vote': 1})
        self.assertEqual(report['audit']['events'], 2)
        # A conflicting retry must be rejected without moving the cursor.
        bad = dict(body, encoded=b64encode(b'\x1e{"x":1}\n').decode())
        status, error = dispatch(app, 'POST', '/api/feed', bad)
        self.assertEqual(status, 400)
        self.assertIn('conflicting transport retry', error['error'])
        self.assertEqual(app.status('live')['read'], len(block))

    def test_backslash_escapes_and_half_frames_yield_one_semantic_record(self):
        tape = encode([make_pair()])
        receipts = []
        for cut in (1, 7, tape.index(b'\\'), tape.index(b'\\') + 1, len(tape) - 1):
            app = PairRelay(':memory:')
            try:
                app.open('split', 4096)
                app.sessions.feed('split', 0, tape[:cut])
                app.sessions.feed('split', 1, tape[cut:], True)
                bundle = app.bundle('split', mode='immediate')
                receipts.append((bundle['evidence'], bundle['content']))
            finally:
                app.close()
        self.assertEqual(len(set(receipts)), 1)

    def test_restart_keeps_fault_spans_and_semantics_identical_to_one_shot(self):
        clean = encode([make_pair(), vote()])
        damaged = b'\x1e{"bad":\xff}\n' + b'\x1e' + b'z' * 9000 + b'\n'
        tape = clean[:len(clean) // 2] + damaged + clean[len(clean) // 2:]
        with TemporaryDirectory() as scratch:
            db = Path(scratch) / 'crash.sqlite'
            source = Path(scratch) / 'tape.bin'
            source.write_bytes(tape)
            app = PairRelay(db)
            try:
                app.open('rx', 8192)
                width, seq, offset = 97, 0, 0
                while offset < len(tape) // 3:
                    amount = min(width, len(tape) // 3 - offset)
                    app.sessions.feed('rx', seq, tape[offset:offset + amount])
                    offset, seq = offset + amount, seq + 1
            finally:
                app.close()
            resumed = PairRelay(db)
            try:
                state = resumed.load('rx', source, width)
                self.assertTrue(state['closed'])
                self.assertEqual(state['read'], len(tape))
                resumed.open('ref')
                resumed.sessions.feed('ref', 0, tape, True)
                self.assertEqual([(i.code, i.start, i.stop) for i in resumed.sessions.issues('rx')],
                                 [(i.code, i.start, i.stop) for i in resumed.sessions.issues('ref')])
                self.assertEqual(resumed.bundle('rx', mode='immediate')['content'],
                                 resumed.bundle('ref', mode='immediate')['content'])
                self.assertEqual(resumed.bundle('rx', mode='sealed')['content'],
                                 resumed.bundle('ref', mode='sealed')['content'])
                self.assertTrue(resumed.inspect('rx')['audit']['valid'])
            finally:
                resumed.close()


if __name__ == '__main__':
    unittest.main()
