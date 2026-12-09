from dataclasses import replace
import json
import unittest
from pairrelay.preference_export.contracts import Bundle
from pairrelay.preference_export.service import batch_chapters, dataset, difference, export_manifest, find_preference, prepare, reconcile_export, response_histogram, review, stage_receipts, strict_training, verify
from pairrelay.verdict_gate.contracts import Rule
from test_judgment_wire import events, make_pair, seal, vote


def export(mode='immediate'):
    raw = events(make_pair(), vote(), vote(judge='K'), seal(),
                 make_pair('B'), vote('B', choice='right'), vote('B', judge='K', choice='right'), make_pair('C'), vote('C'))
    return prepare('trial', 999, raw, Rule.parse(), mode)


class TestExport(unittest.TestCase):
    def test_json_lines_keep_preference_text_and_escape_newline(self):
        report = export()
        result = dataset(report)
        lines = result['jsonl'].splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual([json.loads(line) for line in lines], result['rows'])
        self.assertEqual(result['rows'][0]['chosen'], '左\n\\ 字')
        self.assertEqual(result['rows'][1]['chosen'], '右"答')
        self.assertEqual(result['rows'][1]['rejected'], '左\n\\ 字')
        self.assertEqual(result['content'], report.content)
        self.assertEqual(Bundle.restore(report.serial()).identity, report.identity)

    def test_absent_and_unsealed_separated_at_stage(self):
        initial, frozen = export(), export('sealed')
        self.assertEqual([row['pair'] for row in dataset(initial, confirmed=True)['rows']], ['A'])
        self.assertFalse(strict_training(initial))
        self.assertTrue(strict_training(frozen))
        self.assertEqual([item['pair'] for item in review(frozen)['review']], ['B', 'C'])
        self.assertEqual(response_histogram(initial), {'left': 1, 'right': 1})
        selection = dataset(initial, ['C'])
        self.assertEqual(selection['rows'], [])
        self.assertEqual(selection['jsonl'], '')

    def test_receipt_tracks_missing_unexpected_and_held_consumption(self):
        report = export()
        audit = reconcile_export(report, ['A', 'C', 'unknown'])
        self.assertEqual(audit['known'], ['A'])
        self.assertEqual(audit['missing'], ['B'])
        self.assertEqual(audit['held_but_consumed'], ['C'])
        self.assertEqual(audit['unexpected'], ['unknown'])
        self.assertFalse(audit['complete'])
        self.assertTrue(reconcile_export(report, ['B', 'A', 'A'])['complete'])
        self.assertRaises(ValueError, reconcile_export, report, 'A')

    def test_manifest_has_confirmation_and_intact_content_hash(self):
        report = export()
        manifest = export_manifest(report)
        self.assertEqual(manifest['confirmed'][0]['pair'], 'A')
        self.assertEqual(manifest['provisional'][0]['pair'], 'B')
        self.assertGreater(manifest['text_bytes'], 0)
        self.assertEqual(manifest['confirmed'][0]['identity'], find_preference(report, 'A')['hash'])
        self.assertIsNone(find_preference(report, 'C')['entry'])
        routing = stage_receipts(report)
        self.assertEqual([item['state'] for item in routing], ['exported', 'exported', 'awaiting-review'])
        self.assertIsNone(routing[-1]['choice'])

    def test_chapter_limits_do_not_drop_tail_row(self):
        report = export()
        pages = batch_chapters(report, 1)
        self.assertEqual([(page['start'], page['stop']) for page in pages], [(0, 1), (1, 2)])
        self.assertEqual([page['keys'] for page in pages], [['A'], ['B']])
        self.assertNotEqual(pages[0]['content'], pages[1]['content'])
        self.assertEqual(batch_chapters(report, 3)[0]['keys'], ['A', 'B'])
        self.assertRaises(ValueError, batch_chapters, report, 0)
        self.assertRaises(ValueError, batch_chapters, report, True)

    def test_verify_and_diff_find_integrity_errors(self):
        initial, frozen = export(), export('sealed')
        self.assertTrue(verify(initial)['valid'])
        corrupt = replace(initial, rows=(replace(initial.rows[0], selection='right'), initial.rows[0]))
        output = verify(corrupt)
        self.assertEqual(output['invalid'], ['A'])
        self.assertEqual(output['missing'], ['B'])
        self.assertFalse(output['valid'])
        self.assertEqual(difference(initial, frozen), {'added': [], 'removed': ['B'], 'changed': []})
        self.assertEqual(difference(frozen, initial)['added'], ['B'])
