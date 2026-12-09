from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from pairrelay.judgment_wire.service import encode
from pairrelay.session_log.contracts import Replay, Session
from pairrelay.session_log.service import Sessions
from test_judgment_wire import make_pair, vote


class TestSession(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = Path(self.tmp.name) / 'streams.sqlite'
        self.streams = Sessions(self.file)
        self.addCleanup(self.streams.close)
        self.streams.begin('trial', 2048)

    def test_restart_inside_utf8_preserves_exact_input(self):
        wire = encode([make_pair()])
        marker = wire.index('🌍'.encode()) + 2
        partial = self.streams.feed('trial', 0, wire[:marker])
        reopen = Sessions(self.file)
        self.addCleanup(reopen.close)
        self.assertEqual(reopen.read('trial').cursor.pending, partial.pending)
        complete = reopen.feed('trial', 1, wire[marker:], True)
        self.assertTrue(complete.closed)
        self.assertEqual(complete.events, (0,))
        self.assertEqual(reopen.events('trial')[0][1].serial(), make_pair())
        self.assertEqual(reopen.issues('trial'), ())
        self.assertEqual(Replay.restore(complete.serial()), complete)

    def test_transport_retry_and_gap_compare_and_set(self):
        raw = encode([make_pair()])
        with self.assertRaisesRegex(ValueError, 'expected open sequence 0'):
            self.streams.feed('trial', 1, raw, True)
        receipt = self.streams.feed('trial', 0, raw, True)
        retry = self.streams.feed('trial', 0, raw, True)
        self.assertTrue(retry.retried)
        self.assertEqual(retry.events, receipt.events)
        self.assertRaisesRegex(ValueError, 'conflicting transport retry', self.streams.feed, 'trial', 0, raw, False)
        self.assertRaisesRegex(ValueError, 'expected open sequence 1', self.streams.feed, 'trial', 1, raw)
        self.assertEqual(self.streams.reconcile('trial')['chunks'], 1)
        self.assertEqual(self.streams.reconcile('trial')['events'], 1)

    def test_cutoff_never_sees_future_completed_frame(self):
        first = encode([make_pair()])
        second = encode([vote()])
        self.streams.feed('trial', 0, first + second, True)
        self.assertEqual(self.streams.events('trial', 0), ())
        for cutoff in (len(first), len(first) + 2, len(first) + len(second) - 1):
            with self.subTest(cutoff=cutoff):
                self.assertEqual([res.kind for _, res in self.streams.events('trial', cutoff)], ['pair'])
        self.assertEqual([res.kind for _, res in self.streams.events('trial')], ['pair', 'vote'])
        self.assertRaises(ValueError, self.streams.events, 'trial', 10**6)

    def test_fault_and_success_committed_with_same_receipt(self):
        damaged = b'\x1e{"bad":\xff}\n'
        clean = encode([make_pair()])
        self.streams.feed('trial', 0, damaged[:5])
        receipt = self.streams.feed('trial', 1, damaged[5:] + clean, True)
        self.assertEqual(receipt.fault_count, 1)
        self.assertEqual(receipt.events, (len(damaged),))
        self.assertEqual(self.streams.issues('trial')[0].code, 'invalid-utf8')
        audit = self.streams.reconcile('trial')
        self.assertEqual(audit['faults'], 1)
        self.assertTrue(audit['valid'])

    def test_limit_reconfiguration_does_not_reinterpret_stream(self):
        self.assertRaisesRegex(ValueError, 'existing stream uses another limit', self.streams.begin, 'trial', 64)
        same = self.streams.begin('trial', 2048)
        self.assertEqual(same['limit'], 2048)
        model = self.streams.read('trial')
        self.assertEqual(Session.restore(model.store()).identity, model.identity)
        self.streams.begin('other', 128)
        all_streams = self.streams.streams()
        self.assertEqual([item['stream'] for item in all_streams], ['other', 'trial'])
        self.assertRaisesRegex(ValueError, 'unknown stream', self.streams.read, 'absent')

    def test_rollback_keeps_prior_position_after_error(self):
        with self.assertRaisesRegex(RuntimeError, 'stop'):
            with self.streams.atomic() as handle:
                handle.execute("INSERT INTO eval_faults VALUES('trial',1,2,'forced')")
                raise RuntimeError('stop')
        self.assertEqual(self.streams.issues('trial'), ())
        self.assertEqual(self.streams.read('trial').next_sequence, 0)
        self.assertRaises(ValueError, self.streams.feed, 'trial', 0, b'x' * (256 * 1024 + 1))
        self.assertRaises(ValueError, self.streams.feed, 'trial', True, b'')
