import unittest
from pairrelay.vote_fold.service import audit_ballots, audit_revisions, ballot_lookup, completion_matrix, fold, known_pairs, revision_integrity, seal_alignment, vote_movements
from test_judgment_wire import events, make_pair, seal, vote


class TestFold(unittest.TestCase):
    def test_reordered_revision_and_duplicate_keep_last_judge_vote(self):
        a = vote(rev=1)
        b = vote(rev=3, choice='right')
        records = events(b, make_pair(), a, b, vote(judge='K'))
        first = fold(records)
        second = fold(reversed(records))
        self.assertEqual(first.counts(), {'pairs': 1, 'unique': 4, 'repeats': 1, 'conflicts': 0})
        old, new = first.ballots[0], second.ballots[0]
        self.assertEqual(old.latest['J'].terms['choice'], 'right')
        self.assertEqual(old.identity, new.identity)
        self.assertEqual(revision_integrity(first), [{'pair': 'A', 'judge': 'J', 'unseen_ranges': [[2, 2]]}])
        self.assertEqual(vote_movements(old), [{'judge': 'J', 'rev': 3, 'before': 'left', 'after': 'right'}])

    def test_seal_waits_for_pinned_revision_despite_newer_vote(self):
        raw = events(make_pair(), seal(revisions={'J': 2, 'K': 1}), vote(rev=3), vote(judge='K'))
        ballot = fold(raw).ballots[0]
        receipt = seal_alignment(ballot)
        self.assertEqual(receipt['status'], 'waiting')
        self.assertEqual(receipt['pending'], {'J': 2})
        self.assertEqual(receipt['ignored_newer'], {'J': [3]})
        self.assertEqual(audit_revisions(ballot)[0]['stored'], [3])
        self.assertTrue(audit_revisions(ballot)[0]['not_received'])
        fixed = fold([*raw, *events(vote(rev=2, choice='right'))]).ballots[0]
        self.assertEqual(seal_alignment(fixed)['ready']['J'].terms['choice'], 'right')
        self.assertEqual(seal_alignment(fixed)['status'], 'complete')

    def test_normalized_alias_uses_canonical_event_identity(self):
        raw = events(vote(event='z'), vote(event='a'), make_pair(), make_pair('Z'))
        folded = fold(raw)
        self.assertEqual(folded.ballots[0].latest['J'].event, 'a')
        self.assertEqual(known_pairs(folded), ['A', 'Z'])
        self.assertIsNone(ballot_lookup(folded, 'B'))
        self.assertEqual(ballot_lookup(folded, 'Z').votes, {})
        self.assertEqual(audit_ballots(folded)['seal_status'], {'unsealed': 2})

    def test_cross_pair_event_collision_and_same_revision_disagree(self):
        raw = events(vote(event='shared'), vote('B', event='shared'), vote(event='other', choice='right'), make_pair('C'))
        folded = fold(raw)
        self.assertEqual(folded.conflicts, 1)
        self.assertEqual(folded.ballots[0].faults, {'event-identity-conflict', 'judge-revision-conflict'})
        self.assertEqual(folded.ballots[1].faults, {'event-identity-conflict'})
        self.assertEqual(folded.ballots[2].faults, set())
        self.assertEqual(folded.ballots[1].votes, {})

    def test_pair_content_and_seal_conflicts_are_local(self):
        raw = events(make_pair(), {**make_pair(), 'event': 'rewrite', 'left': 'different'},
                     seal(), seal(revisions={'J': 2}, event='other-seal'), make_pair('C'), seal('C', {'J': 1}), vote('C'))
        folded = fold(raw)
        first, second = folded.ballots
        self.assertEqual(first.faults, {'pair-content-conflict', 'seal-conflict'})
        self.assertFalse(second.faults)
        self.assertEqual(seal_alignment(second)['status'], 'complete')
        self.assertEqual([item['pair'] for item in audit_ballots(folded)['details']], ['A', 'C'])

    def test_completion_map_includes_judges_outside_seal(self):
        raw = events(make_pair(), seal(revisions={'J': 2, 'K': 1}), vote(rev=4), vote(judge='L', rev=792))
        folded = fold(raw)
        report = completion_matrix(folded)[0]
        self.assertEqual((report['specified'], report['available'], report['unresolved']), (2, 0, 2))
        self.assertEqual(report['unlisted_judges'], ['L'])
        self.assertEqual([row['judge'] for row in report['judges']], ['J', 'K', 'L'])
        gaps = revision_integrity(folded)
        self.assertEqual(gaps[-1]['unseen_ranges'], [[1, 791]])
