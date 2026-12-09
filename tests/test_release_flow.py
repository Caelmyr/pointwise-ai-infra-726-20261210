import unittest
from pairrelay.application import PairRelay
from pairrelay.http_api import dispatch
from pairrelay.judgment_wire.service import encode
from pairrelay.preference_export.service import batch_gate, readback
from pairrelay.verdict_gate.contracts import Rule
from test_judgment_wire import events, make_pair, seal, vote


def sealed_bundle(app, stream='trial', until=None):
    return app.bundle(stream, until=until, mode='sealed')


class TestBatchGate(unittest.TestCase):
    def setUp(self):
        self.app = PairRelay(':memory:')
        self.addCleanup(self.app.close)
        self.app.open('trial')
        ready = events(make_pair(), vote(), vote(judge='K'), seal(),
                       make_pair('B'), vote('B'), vote('B', judge='K'), seal('B'))
        self.app.sessions.feed('trial', 0, encode([item.serial() for _, item in ready]))

    def test_gate_opens_only_when_every_window_pair_is_confirmed(self):
        report = sealed_bundle(self.app)
        gate = batch_gate(self.app.releases.bundle(report['bundle']))
        self.assertTrue(gate['open'])
        self.assertEqual(gate['ready_pairs'], ['A', 'B'])
        self.assertEqual(gate['window_pairs'], 2)
        waiting = events(make_pair('C'), vote('C'), seal('C', {'J': 1, 'K': 1}))
        self.app.sessions.feed('trial', 1, encode([item.serial() for _, item in waiting]), True)
        blocked = sealed_bundle(self.app)
        gate = self.app.gate(blocked['bundle'])
        self.assertFalse(gate['open'])
        self.assertEqual([row['pair'] for row in gate['blocking']], ['C'])
        self.assertEqual(gate['blocking'][0]['reasons'], ['seal-waiting', 'insufficient-jurors'])

    def test_batch_publish_rejected_until_gate_opens(self):
        waiting = events(make_pair('C'), vote('C'), seal('C', {'J': 1, 'K': 1}))
        self.app.sessions.feed('trial', 1, encode([item.serial() for _, item in waiting]))
        blocked = sealed_bundle(self.app)
        with self.assertRaisesRegex(ValueError, 'batch gate blocked: C'):
            self.app.publish('bulk', 0, blocked['bundle'], scope='batch')
        # The same evidence may still be previewed by humans and released per-sample.
        preview = self.app.publish('desk', 0, blocked['bundle'], use='review')
        self.assertEqual([row['pair'] for row in preview['payload']['review']], ['C'])
        sample = self.app.publish('train', 0, blocked['bundle'])
        self.assertEqual([row['pair'] for row in sample['payload']['rows']], ['A', 'B'])
        healed = events(vote('C', judge='K'))
        self.app.sessions.feed('trial', 2, encode([item.serial() for _, item in healed]), True)
        opened = sealed_bundle(self.app)
        release = self.app.publish('bulk', 0, opened['bundle'], scope='batch')
        self.assertEqual(release['release']['scope'], 'batch')
        self.assertEqual(release['payload']['count'], 3)

    def test_batch_scope_requires_sealed_mode_and_training_use(self):
        immediate = self.app.bundle('trial')
        with self.assertRaisesRegex(ValueError, 'sealed bundle'):
            self.app.publish('bulk', 0, immediate['bundle'], scope='batch')
        sealed = sealed_bundle(self.app)
        with self.assertRaisesRegex(ValueError, 'stable training set'):
            self.app.publish('bulk', 0, sealed['bundle'], use='review', scope='batch')

    def test_channel_scope_and_use_are_immutable_across_versions(self):
        sealed = sealed_bundle(self.app)
        self.app.publish('bulk', 0, sealed['bundle'], scope='batch')
        with self.assertRaisesRegex(ValueError, 'release scope cannot change'):
            self.app.publish('bulk', 1, sealed['bundle'])
        self.app.publish('train', 0, sealed['bundle'])
        with self.assertRaisesRegex(ValueError, 'release scope cannot change'):
            self.app.publish('train', 1, sealed['bundle'], scope='batch')


class TestReadback(unittest.TestCase):
    def setUp(self):
        self.app = PairRelay(':memory:')
        self.addCleanup(self.app.close)
        self.app.open('trial')
        raw = events(make_pair(), vote(), vote(judge='K'), seal(),
                     make_pair('B'), vote('B'), seal('B', {'J': 1, 'K': 1}))
        self.app.sessions.feed('trial', 0, encode([item.serial() for _, item in raw]), True)
        sealed = self.app.bundle('trial', mode='sealed')
        self.app.publish('train', 0, sealed['bundle'])

    def test_readback_ties_evidence_verdict_and_downstream_record(self):
        report = self.app.readback('train')
        self.assertTrue(report['evidence_intact'])
        rows = {row['pair']: row for row in report['rows']}
        self.assertEqual(rows['A']['outcome'], 'ready')
        self.assertEqual(rows['A']['selection'], 'left')
        self.assertTrue(rows['A']['stable_evidence'])
        self.assertIsNotNone(rows['A']['preference_identity'])
        self.assertEqual(rows['A']['downstream']['pair'], 'A')
        self.assertEqual(rows['B']['outcome'], 'review')
        self.assertIsNone(rows['B']['downstream'])
        self.assertIn('seal-waiting', rows['B']['reasons'])
        self.assertEqual(report['policy']['mode'], 'sealed')
        # The readback view is also content-addressable through the bundle helper.
        direct = readback(self.app.releases.bundle(report['bundle']))
        self.assertEqual(direct['evidence'], report['evidence'])
        self.assertEqual([row['pair'] for row in direct['rows']], ['A', 'B'])

    def test_readback_endpoint_and_pinned_version_history(self):
        status, body = dispatch(self.app, 'GET', '/api/readback?channel=train&version=1', {})
        self.assertEqual(status, 200)
        self.assertEqual(body['release']['version'], 1)
        self.assertTrue(body['evidence_intact'])
        status, body = dispatch(self.app, 'GET', '/api/readback?channel=missing', {})
        self.assertEqual(status, 400)


class TestSealedReleaseFlow(unittest.TestCase):
    def setUp(self):
        self.app = PairRelay(':memory:')
        self.addCleanup(self.app.close)
        self.app.open('trial')

    def feed(self, docs, sequence, final=False):
        normalized = [item.serial() if hasattr(item, 'serial') else item for item in docs]
        self.app.sessions.feed('trial', sequence, encode(normalized), final)

    def test_naive_and_sealed_bundles_diverge_on_post_seal_revision(self):
        raw = [make_pair(), vote(), vote(judge='K'), seal(), vote(rev=2, choice='right'),
               vote(judge='K', rev=2, choice='right')]
        self.feed(raw, 0, True)
        naive = self.app.bundle('trial', mode='immediate')
        pinned = self.app.bundle('trial', mode='sealed')
        self.assertEqual(naive['rows'][0]['selection'], 'right')
        self.assertEqual(pinned['rows'][0]['selection'], 'left')
        self.assertTrue(pinned['rows'][0]['confirmed'])
        self.assertFalse(naive['rows'][0]['confirmed'])
        # Same cutoff byte and rule: only the adjudication mode changes the content hash.
        self.assertEqual(naive['offset'], pinned['offset'])
        self.assertEqual(naive['policy']['jurors'], pinned['policy']['jurors'])
        self.assertNotEqual(naive['content'], pinned['content'])

    def test_same_cutoff_and_rule_identical_across_rebundles(self):
        raw = [make_pair(), vote(), vote(judge='K'), seal()]
        self.feed(raw, 0, True)
        first = self.app.bundle('trial', rule=Rule.parse().serial(), mode='sealed')
        second = self.app.bundle('trial', rule=Rule.parse().serial(), mode='sealed')
        self.assertEqual(first['bundle'], second['bundle'])
        self.assertEqual(first['evidence'], second['evidence'])

    def test_unsealed_missing_vote_and_conflict_never_reach_training(self):
        raw = events(make_pair('C'), vote('C'), vote('C', choice='right', event='clash'),
                     vote('C', judge='K'), seal('C'))
        self.app.sessions.feed('trial', 0, encode([item.serial() for _, item in raw]), True)
        pinned = self.app.bundle('trial', mode='sealed')
        self.assertEqual(pinned['rows'], [])
        verdict, = pinned['verdicts']
        self.assertEqual(verdict['outcome'], 'review')
        self.assertIn('judge-revision-conflict', verdict['reasons'])
        with self.assertRaisesRegex(ValueError, 'batch gate blocked: C'):
            self.app.publish('bulk', 0, pinned['bundle'], scope='batch')


if __name__ == '__main__':
    unittest.main()
