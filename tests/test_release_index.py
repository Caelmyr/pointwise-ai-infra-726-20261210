from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from pairrelay.application import PairRelay
from pairrelay.judgment_wire.service import encode
from test_judgment_wire import make_pair, seal, vote


class TestRelease(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / 'evaluation.sqlite'
        self.app = PairRelay(self.db)
        self.addCleanup(self.app.close)
        self.app.open('trial')
        first = encode([make_pair(), vote(), vote(judge='K'), seal(), make_pair('B')])
        self.app.sessions.feed('trial', 0, first)
        self.first = self.app.bundle('trial')
        second = encode([vote('B'), vote('B', judge='K', choice='right')])
        self.app.sessions.feed('trial', 1, second, True)
        self.second = self.app.bundle('trial')

    def test_publish_and_restart_training_consumer(self):
        result = self.app.publish('train', 0, self.first['bundle'])
        reopened = PairRelay(self.db)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.consume('train'), result)
        self.assertEqual(result['release']['version'], 1)
        self.assertEqual(result['payload']['count'], 1)
        self.assertTrue(result['payload']['rows'][0]['confirmed'])
        entry = reopened.selected_pair('train', 'A')['entry']
        self.assertEqual(entry, result['payload']['rows'][0])
        self.assertIsNone(reopened.selected_pair('train', 'B')['entry'])

    def test_version_checks_retry_and_actual_history(self):
        first = self.app.publish('train', 0, self.first['bundle'])
        self.assertEqual(first, self.app.publish('train', 1, self.first['bundle']))
        self.assertRaisesRegex(ValueError, 'stale channel version 1', self.app.publish, 'train', 0, self.second['bundle'])
        second = self.app.publish('train', 1, self.second['bundle'])
        self.assertEqual(second['release']['version'], 2)
        self.assertEqual(self.app.consume('train', 1), first)
        self.assertEqual(self.app.consume('train', 2), second)
        self.assertEqual([(row['version'], row['valid']) for row in self.app.releases.history('train')], [(1, True), (2, True)])
        self.assertEqual(len(self.app.releases.sources('trial')), 2)

    def test_review_consumer_has_separate_payload(self):
        visible = self.app.publish('desk', 0, self.second['bundle'], 'review')
        queue = visible['payload']['review']
        self.assertEqual(queue[0]['pair'], 'B')
        self.assertIn('insufficient-margin', queue[0]['reasons'])
        self.assertEqual(self.app.releases.review_history('desk')[0]['pair_ids'], ['B'])
        self.assertRaisesRegex(ValueError, 'channel use cannot change', self.app.publish, 'desk', 1, self.second['bundle'], 'training')
        self.assertRaises(ValueError, self.app.selected_pair, 'desk', 'B')
        self.assertRaises(ValueError, self.app.receipt, 'desk', ['A'])
        self.assertEqual(self.app.inventory('desk')['stages'][0]['pair'], 'B')

    def test_reconciliation_finds_held_pair_consumption(self):
        self.app.publish('train', 0, self.second['bundle'])
        result = self.app.receipt('train', ['B', 'orphan'])
        self.assertEqual(result['missing'], ['A'])
        self.assertEqual(result['held_but_consumed'], ['B'])
        self.assertEqual(result['unexpected'], ['orphan'])
        self.assertEqual(self.app.inventory('train', maximum=1)['chapters'][0]['keys'], ['A'])
        self.assertTrue(self.app.receipt('train', ['A'])['complete'])
        self.assertEqual(self.app.consume('train', pairs=['B'])['payload']['count'], 0)

    def test_publish_rejects_unrelated_and_tampered_evidence(self):
        observed = self.app.releases.bundle(self.first['bundle'])
        incorrect = self.app.releases.store(replace(observed, evidence='invalid'))
        self.assertRaisesRegex(ValueError, 'published evidence differs', self.app.publish, 'train', 0, incorrect['bundle'])
        self.app.publish('train', 0, self.first['bundle'])
        self.app.sessions.db.execute("UPDATE preference_releases SET hash='bad' WHERE channel='train'")
        self.assertRaisesRegex(ValueError, 'invalid release signature', self.app.consume, 'train')
        self.assertRaises(ValueError, self.app.consume, 'absent')

    def test_diffs_and_invalid_generations_are_visible(self):
        delta = self.app.compare(self.first['bundle'], self.second['bundle'])
        self.assertTrue(delta['same_policy'])
        self.assertFalse(delta['same_evidence'])
        self.assertEqual(delta['row_changes']['removed'], [])
        self.assertEqual(delta['row_changes']['added'], [])
        self.assertRaises(ValueError, self.app.releases.bundle, False)
        self.assertRaises(ValueError, self.app.releases.review_history, 'train', 2)
        self.assertEqual(self.app.releases.review_history('train'), [])
        self.assertRaises(ValueError, self.app.releases.pin, 'train', True)
