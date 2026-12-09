from base64 import b64encode
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from pairrelay.__main__ import fuzz
from pairrelay.application import PairRelay
from pairrelay.http_api import dispatch
from pairrelay.judgment_wire.service import encode
from test_judgment_wire import make_pair, seal, vote


class TestWorkflow(unittest.TestCase):
    def setUp(self):
        self.app = PairRelay(':memory:')
        self.addCleanup(self.app.close)

    def call(self, endpoint, docs=None):
        return dispatch(self.app, 'GET' if docs is None else 'POST', endpoint, docs)

    def test_api_ingests_chunk_and_exports_consumable_release(self):
        self.assertEqual(self.call('/healthz'), (200, {'status': 'ok', 'streams': 0}))
        self.assertEqual(self.call('/api/open', {'stream': 'test'})[0], 200)
        transport = encode([make_pair(), vote(), seal(), vote(judge='K')])
        uploaded = {'stream': 'test', 'sequence': 0, 'encoded': b64encode(transport).decode(), 'final': True}
        status, response = self.call('/api/feed', uploaded)
        self.assertEqual(status, 200)
        self.assertEqual(len(response['stored_offsets']), 4)
        self.assertEqual(self.call('/api/status', {'stream': 'test'})[1]['read'], len(transport))
        self.assertEqual(self.call('/api/feed', uploaded)[1]['retried'], True)
        _, report = self.call('/api/bundle', {'stream': 'test'})
        _, release = self.call('/api/publish', {'channel': 'train', 'expected': 0, 'bundle': report['bundle']})
        self.assertEqual(release['payload']['rows'][0]['pair'], 'A')
        self.assertEqual(self.call('/api/preference?channel=train'), (200, release))
        self.assertEqual(self.call('/api/history?channel=train')[1][0]['training_eligible'], 1)
        self.assertEqual(self.call('/api/sources?stream=test')[1][0]['bundle'], report['bundle'])

    def test_real_file_reader_resumes_from_persisted_bytes(self):
        with TemporaryDirectory() as scratch:
            source = Path(scratch) / 'incoming.bin'
            raw = encode([make_pair(), vote(), vote(judge='K'), seal()])
            source.write_bytes(raw)
            self.app.open('file')
            self.app.sessions.feed('file', 0, raw[:23])
            state = self.app.load('file', source, 13)
            self.assertTrue(state['closed'])
            self.assertEqual(state['events'], 4)
            self.assertEqual(state['read'], len(raw))
            self.assertEqual(self.app.load('file', source, 7), state)
            source.write_bytes(raw + b'x')
            self.assertRaisesRegex(ValueError, 'cannot extend', self.app.load, 'file', source, 7)
            report = self.app.bundle('file')
            self.assertTrue(report['rows'][0]['confirmed'])
            self.assertEqual(report['rows'][0]['chosen'], '左\n\\ 字')

    def test_split_fuzz_including_recovers_after_frame_size_limit(self):
        result = fuzz(2, 13, frame_limit=256)
        partitions = result['partition_replays']
        self.assertTrue(result['equal'])
        self.assertEqual(len(partitions), 4)
        self.assertEqual({item['high_water'] for item in partitions}, {256})
        self.assertEqual([row['code'] for row in partitions[0]['issues']], ['invalid-utf8', 'frame-too-large', 'unfinished-frame'])
        self.assertEqual(partitions[0]['issues'][-1]['stop'], result['bytes'])
        self.assertTrue(all(row['issues'] == partitions[0]['issues'] for row in partitions))
        self.assertEqual(len({row['content'] for row in partitions}), 1)

    def test_disk_split_diagnostics_and_preserved_fault_boundaries(self):
        self.app.open('input', 256)
        stream = encode([make_pair(), vote()])
        invalid = b'\x1e\xff\n'
        self.app.sessions.feed('input', 0, invalid[:2])
        self.app.sessions.feed('input', 1, invalid[2:] + stream, True)
        report = self.app.inspect('input')
        self.assertTrue(report['range_check']['valid'])
        self.assertEqual(report['issue_summary']['counts'], {'invalid-utf8': 1})
        self.assertEqual(report['event_bounds'][0]['first'], 3)
        self.assertEqual(report['judge_activity']['J']['last_revision'], 1)
        self.assertTrue(report['audit']['valid'])
        self.assertEqual(self.app.inspect('input', until=2)['issues'], [])
        self.assertEqual(self.app.inspect('input', until=2)['events'], {})

    def test_endpoint_error_does_not_advance_resume_sequence(self):
        self.call('/api/open', {'stream': 'live'})
        bad = {'stream': 'live', 'sequence': 0, 'encoded': '%%'}
        self.assertEqual(self.call('/api/feed', bad)[0], 400)
        self.assertEqual(self.app.status('live')['sequence'], 0)
        self.assertEqual(self.app.status('live')['read'], 0)
        self.assertEqual(self.call('/api/feed', 'string')[0], 400)
        self.assertEqual(self.call('/api/nonexistent', {})[0], 404)
        self.assertEqual(self.call('/api/preference?channel=void')[0], 400)
        self.assertEqual(self.call('/healthz')[1]['streams'], 1)
