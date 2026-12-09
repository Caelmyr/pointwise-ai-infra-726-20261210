import unittest
from pairrelay.__main__ import mismatch


class TestMismatchReplay(unittest.TestCase):
    def test_both_entries_reproduce_the_same_sealed_and_naive_outcomes(self):
        report = mismatch()
        self.assertTrue(all(report['entries_equivalent'].values()))
        phase_one = report['phase_one']
        # The naive export adopts the post-seal rev-2 ballots; sealing keeps rev 1.
        self.assertEqual(phase_one['naive_winners'], {'p1': 'right'})
        self.assertEqual(phase_one['sealed_winners'], {'p1': 'left'})
        divergence, = phase_one['naive_adopts_votes_later_than_seal']
        self.assertEqual(divergence['pair'], 'p1')
        self.assertEqual(divergence['sealed_revisions'], {'j1': 1, 'j2': 1})
        # Unsealed pending pairs go to review while per-sample release still trains p1.
        self.assertEqual(phase_one['sample_training'], ['p1'])
        self.assertEqual(sorted(phase_one['review_queue']), ['p2', 'p4'])
        self.assertFalse(phase_one['batch_gate']['open'])
        self.assertIn('batch gate blocked', phase_one['batch_blocked_reason'])
        phase_two = report['phase_two']
        self.assertFalse(phase_two['full_window_gate_open'])
        self.assertEqual(phase_two['full_window_blocking'], ['p3'])
        self.assertTrue(phase_two['stable_gate']['open'])
        self.assertEqual(phase_two['stable_gate']['ready_pairs'], ['p1', 'p2', 'p4'])
        self.assertEqual(phase_two['batch_count'], 3)
        self.assertTrue(phase_two['readback_intact'])
        self.assertTrue(phase_two['http_retry_deduped'])
        self.assertTrue(phase_two['final_cursor']['closed'])


if __name__ == '__main__':
    unittest.main()
