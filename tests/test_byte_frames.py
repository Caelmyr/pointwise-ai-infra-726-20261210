from base64 import b64encode
import unittest
from pairrelay.byte_frames.contracts import Cursor, Issue
from pairrelay.byte_frames.service import assess_ranges, fault_profile, inspect_cursor, scan, Scanner


class TestBytes(unittest.TestCase):
    def test_single_byte_and_full_stream_offsets_match(self):
        tape = b'\x1e' + '你好 🌍'.encode() + b'\n\x1e{"x":"\\n"}\n'
        whole = scan([tape])
        single = scan([bytes([byte]) for byte in tape])
        self.assertEqual(whole, single)
        self.assertEqual(len(single.frames), 2)
        self.assertEqual(single.frames[0].start, 0)
        self.assertEqual(single.frames[-1].stop, len(tape))
        self.assertEqual(single.frames[-1].payload, b'{"x":"\\n"}')
        self.assertEqual(single.frames[0].serial()['encoded'], b64encode('你好 🌍'.encode()).decode())

    def test_oversized_frame_tosses_bounded_carry_and_recovers(self):
        scanner = Scanner(64)
        scanner.feed(b'\x1e' + b'x' * 64)
        self.assertEqual(scanner.cursor.pending, 64)
        scanner.feed(b'x' * 4000)
        summary = inspect_cursor(scanner.cursor, 64)
        self.assertEqual(summary['high_water'], 64)
        self.assertEqual(summary['buffered'], 0)
        self.assertTrue(summary['discarding'])
        emitted = scanner.feed(b'\x1e{}\n')
        self.assertEqual(emitted.issues, (Issue(0, 4065, 'frame-too-large'),))
        self.assertEqual(emitted.frames[0].payload, b'{}')

    def test_fault_spans_distinguish_interrupted_empty_and_tail(self):
        tape = b'x \x1eold\x1e\n\x1e{}\n\x1eend'
        result = scan([tape[:3], tape[3:7], tape[7:]])
        self.assertEqual([item.code for item in result.issues], ['outside-frame', 'unfinished-frame', 'empty-frame', 'unfinished-frame'])
        self.assertEqual(result.issues[0].serial(), {'start': 0, 'stop': 2, 'code': 'outside-frame'})
        self.assertEqual(result.issues[-1].stop, len(tape))
        self.assertEqual(result.frames[0].payload, b'{}')
        self.assertTrue(assess_ranges(result.issues, len(tape))['valid'])
        self.assertEqual(fault_profile(result.issues)['counts']['unfinished-frame'], 2)

    def test_partial_byte_cursor_restorable_after_every_cut(self):
        tape = b'\x1e' + '唉😀'.encode() + b'\n'
        for offset in range(len(tape) + 1):
            with self.subTest(offset=offset):
                scanner = Scanner()
                previous = scanner.feed(tape[:offset])
                saved = Cursor.restore(scanner.cursor.snapshot())
                resumed = Scanner(cursor=saved).feed(tape[offset:], True)
                self.assertEqual(previous.frames + resumed.frames, scan([tape]).frames)
                self.assertEqual(saved.offset, len(tape))

    def test_invalid_cursor_cannot_take_inconsistent_carry(self):
        state = Cursor().snapshot()
        self.assertRaises(ValueError, Cursor.restore, {**state, 'payload': 'YQ=='})
        self.assertRaises(ValueError, Cursor.restore, {**state, 'start': 0})
        self.assertRaises(ValueError, Cursor.restore, {**state, 'noise_start': 0})
        self.assertRaises(ValueError, Scanner, 63)
        self.assertRaises(ValueError, Scanner().feed, 'text')
        self.assertRaises(ValueError, Scanner().feed, b'', 1)
        report = assess_ranges([Issue(0, 5, 'a'), Issue(3, 7, 'b')], 6)
        self.assertEqual(report, {'valid': False, 'overlap_offsets': [3], 'outside_offsets': [3]})

    def test_empty_feed_and_whitespace_preserve_payload_bounds(self):
        scanner = Scanner()
        self.assertEqual(scanner.feed(b'\t\n \r').issues, ())
        self.assertEqual(scanner.feed(b'').read, 0)
        result = scanner.feed(b'\x1e \t\n\x1e a \n', final=True)
        self.assertEqual(result.issues[0].start, 4)
        self.assertEqual(result.issues[0].stop, 8)
        self.assertEqual(result.frames[0].payload, b' a ')
        self.assertEqual(scanner.cursor.pending, 0)
        self.assertFalse(inspect_cursor(scanner.cursor, 8192)['in_frame'])
