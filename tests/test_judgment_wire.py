import unittest
from pairrelay.byte_frames.service import scan
from pairrelay.judgment_wire.contracts import Judgment, identifier, positive, stable, text
from pairrelay.judgment_wire.service import encode, event_bounds, event_variants, judge_activity, language_evidence, read_frames, sample, summarize_events


def make_pair(key='A'):
    return {'event': f'{key}/pair', 'pair': key, 'kind': 'pair', 'prompt': '问🌍题', 'left': '左\n\\ 字', 'right': '右"答'}


def vote(pair='A', judge='J', rev=1, choice='left', event=None):
    return dict(event=event or f'{pair}/{judge}-{rev}', pair=pair, kind='vote', judge=judge, rev=rev, choice=choice, note='二次核验 🌗')


def seal(pair='A', revisions=None, event=None):
    return dict(event=event or f'{pair}/seal', pair=pair, kind='seal', revisions=revisions or {'J': 1, 'K': 1})


def events(*docs):
    return tuple((pos, Judgment.parse(raw)) for pos, raw in enumerate(docs))


class TestJudgment(unittest.TestCase):
    def test_exact_unicode_and_escaped_strings_survive_roundtrip(self):
        raw = make_pair()
        received, invalid = read_frames(scan([encode([raw])]).frames)
        self.assertEqual(invalid, ())
        self.assertEqual(received[0][0], 0)
        self.assertEqual(received[0][1], len(encode([raw])))
        self.assertEqual(received[0][2].serial(), raw)
        report = language_evidence([received[0][2]])['A'][0]
        self.assertEqual(report['unicode_scalars']['prompt'], 3)
        self.assertEqual(report['wire_bytes']['prompt'], 10)

    def test_invalid_utf8_and_nested_duplicate_keys_are_local(self):
        stream = b'\x1e{"bad":"\xff"}\n\x1e{"kind":"seal","revisions":{"j":1,"j":2}}\n' + encode([make_pair('good')])
        wire = scan([stream])
        good, defects = read_frames(wire.frames)
        self.assertEqual([item.code for item in defects], ['invalid-utf8', 'invalid-judgment'])
        self.assertEqual(good[0][2].pair, 'good')
        self.assertEqual(defects[0].start, 0)
        self.assertEqual(defects[1].stop, good[0][0])
        self.assertEqual([item.code for item in read_frames(scan([b'\x1e{"x":NaN}\n']).frames)[1]], ['invalid-judgment'])

    def test_types_and_positive_integer_validation(self):
        variants = [None, {'kind': []}, {**vote(), 'rev': True}, {**vote(), 'choice': []}, {**seal(), 'revisions': {}},
                    {**make_pair(), 'left': '右"答'}, {**vote(), 'note': '\ud800'}, {**vote(), 'extra': None}]
        for raw in variants:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                Judgment.parse(raw)
        self.assertRaises(ValueError, identifier, ' lead')
        self.assertRaises(ValueError, text, '   ')
        self.assertRaises(ValueError, positive, 2**31)

    def test_event_fingerprint_ignores_transport_alias(self):
        first, aliased, changed = [entry for _, entry in events(vote(), vote(event='alias'), vote(choice='right'))]
        self.assertEqual(first.fingerprint, aliased.fingerprint)
        self.assertNotEqual(first.fingerprint, changed.fingerprint)
        self.assertEqual(event_variants([first, aliased, changed]), ['A/J-1'])
        self.assertEqual(Judgment.parse(first.serial()), first)
        self.assertEqual(stable({'水': 1, 'a': 5}), '{"a":5,"水":1}')

    def test_activity_isolated_by_judge_and_pair(self):
        records = events(make_pair(), vote(), vote('B', rev=3, choice='tie'), vote(judge='K', choice='abstain'))
        semantic = [entry for _, entry in records]
        report = judge_activity(semantic)
        self.assertEqual(report['J'], {'pairs': ['A', 'B'], 'choices': {'left': 1, 'tie': 1}, 'least_revision': 1, 'last_revision': 3})
        self.assertEqual(report['K']['choices'], {'abstain': 1})
        self.assertEqual(event_bounds(records)[0], {'pair': 'A', 'first': 0, 'last': 3, 'received': 3})
        self.assertEqual(summarize_events(semantic), {'pair': 1, 'vote': 3})

    def test_generator_provides_evidence_for_distinct_pairs(self):
        mixed = sample(9)
        self.assertEqual(len(mixed), 36)
        received, issues = read_frames(scan([encode(mixed)]).frames)
        self.assertEqual(issues, ())
        self.assertEqual(len({item.pair for _, _, item in received}), 9)
        self.assertEqual([item.kind for _, _, item in received[:4]], ['pair', 'vote', 'vote', 'seal'])
        self.assertEqual(summarize_events(entry for _, _, entry in received), {'pair': 9, 'seal': 9, 'vote': 18})
