import unittest
from pairrelay.verdict_gate.contracts import Rule, Verdict
from pairrelay.verdict_gate.service import accepts_training, classify_support, compare, decision_counts_by_support, evaluate, has_retractions, review_queue, review_reasons, stability_report, stable_choice, summarize, support_margin
from pairrelay.vote_fold.service import fold
from test_judgment_wire import events, make_pair, seal, vote


def evaluate_records(docs, rule=None, mode='immediate'):
    return tuple(evaluate(ballot, rule or Rule.parse(), mode) for ballot in fold(events(*docs)).ballots)


class TestVerdict(unittest.TestCase):
    def test_accept_exact_quorum_and_margin(self):
        actual, = evaluate_records([make_pair(), vote(), vote(judge='K', choice='tie')])
        self.assertTrue(actual.eligible)
        self.assertEqual(actual.winner, 'left')
        self.assertEqual(actual.left, 1)
        self.assertEqual(actual.ties, 1)
        self.assertFalse(actual.stable_evidence)
        self.assertEqual(Verdict.restore(actual.serial()), actual)
        boundaries = classify_support([actual], Rule.parse())
        self.assertEqual(boundaries['quorum-at-limit'], ['A'])
        self.assertEqual(boundaries['margin-at-limit'], ['A'])

    def test_abstention_contributes_to_review_but_not_quorum(self):
        actual, = evaluate_records([make_pair(), vote(), vote(judge='K', choice='abstain')])
        self.assertFalse(actual.eligible)
        self.assertEqual(actual.reasons, ('insufficient-jurors',))
        self.assertEqual(actual.abstentions, 1)
        self.assertIsNone(actual.winner)
        profile = support_margin([actual], Rule.parse())[0]
        self.assertEqual(profile['jurors_remaining'], 1)
        self.assertEqual(profile['margin_remaining'], 0)
        self.assertEqual(decision_counts_by_support([actual]), [{'respondents': 2, 'outcomes': {'review': 1}}])

    def test_conflicts_and_absent_pair_require_manual_review(self):
        current = evaluate_records([make_pair(), vote(), vote(choice='right', event='conflict'), vote(judge='K'), vote('B')])
        reasons = review_reasons(current)
        self.assertEqual(reasons[0]['pairs'], ['B'])
        self.assertIn('judge-revision-conflict', current[0].reasons)
        self.assertIn('missing-pair', current[1].reasons)
        self.assertEqual(review_queue(current)[0]['pair'], 'A')
        self.assertEqual(summarize(current)['outcomes'], {'review': 2})
        self.assertEqual(stability_report(current)['waiting'], ['A', 'B'])

    def test_pinned_revision_controls_trainable_winner(self):
        raw = [make_pair(), vote(), vote(judge='K'), vote(rev=2, choice='right'), vote(judge='K', rev=2, choice='right'), seal()]
        latest, = evaluate_records(raw)
        pinned, = evaluate_records(raw, mode='sealed')
        self.assertEqual(latest.winner, 'right')
        self.assertEqual(pinned.winner, 'left')
        self.assertTrue(pinned.stable_evidence)
        self.assertTrue(accepts_training(pinned))
        self.assertEqual(stable_choice([pinned]), {'left': ['A'], 'right': []})
        self.assertEqual(has_retractions([latest], [pinned])['winner_reversed'], ['A'])
        self.assertEqual(compare([latest], [pinned])[0]['after']['revisions'], {'J': 1, 'K': 1})

    def test_seal_missing_selected_vote_yields_review(self):
        raw = [make_pair(), vote(), vote(judge='K'), seal(revisions={'J': 2, 'K': 1})]
        pending, = evaluate_records(raw, mode='sealed')
        before, = evaluate_records(raw)
        self.assertEqual(pending.reasons, ('seal-waiting', 'insufficient-jurors'))
        self.assertEqual(pending.revisions, {'K': 1})
        self.assertFalse(accepts_training(pending))
        self.assertEqual(has_retractions([before], [pending])['withdrawn'], ['A'])
        self.assertIsNone(pending.winner)

    def test_rule_validation_and_exact_ties(self):
        pair, = evaluate_records([make_pair(), vote(), vote(judge='K', choice='right')])
        self.assertEqual(pair.reasons, ('insufficient-margin',))
        self.assertEqual(Rule.parse(**Rule.parse().serial()).identity, Rule.parse().identity)
        for invalid in (dict(jurors=True), dict(jurors=0), dict(margin=3), dict(margin=0)):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                Rule.parse(**invalid)
        self.assertRaises(ValueError, evaluate_records, [make_pair()], None, 'other')
