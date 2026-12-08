"""CSD metadata/media joins and weak-label preparation, not ASR quality tests."""
import contextlib
import csv
import importlib.util
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from speech_training.csd import (SEVERITIES, TASK_TEXT, normalize_counting_numerals,
                                 prepare_preview, read_severity_manifest)
from speech_training.data import file_sha256, load_manifest


def write_csv(path, rows):
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=['sample_id', 'site', 'split', 'rater_a', 'rater_b', 'rater_c', 'median'])
        writer.writeheader()
        writer.writerows(rows)


def rating(sample='S001', level=0):
    return {'sample_id': sample, 'site': 'Hospital A', 'split': 'train',
            'rater_a': level, 'rater_b': level, 'rater_c': level, 'median': level}


class CsdTests(unittest.TestCase):
    def test_severity_csv_is_typed_and_rejects_false_or_duplicate_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'manifest_anonymized.csv'
            write_csv(path, [rating()])
            self.assertEqual(read_severity_manifest(path)[0]['median'], 0)
            for rows in ([rating(), rating()], [{**rating(), 'median': 3}], [{**rating(), 'rater_a': 4}]):
                write_csv(path, rows)
                with self.assertRaises(ValueError):
                    read_severity_manifest(path)

    def test_counting_format_control_does_not_change_unrelated_multidigit_numbers(self):
        self.assertEqual(normalize_counting_numerals('1,2,3,4,5,6,7,8,9,10'), '一,二,三,四,五,六,七,八,九,十')
        self.assertEqual(normalize_counting_numerals('21 105 0'), '21 105 0')

    @unittest.skipUnless(importlib.util.find_spec('av') and importlib.util.find_spec('numpy'), 'optional audio decoder required')
    def test_preview_import_keeps_unknown_ids_null_and_preserves_originals(self):
        import wave
        with tempfile.TemporaryDirectory() as tmp:
            source, output = Path(tmp) / 'source', Path(tmp) / 'derived'
            source.mkdir()
            rows = [rating('S{:03d}'.format(i + 1), i % 4) for i in range(8)]
            manifest = source / 'manifest_anonymized.csv'
            write_csv(manifest, rows)
            originals = {}
            for severity, level in SEVERITIES.items():
                for index in (1, 2):
                    path = source / 'audio_{}_{:02d}.mp3'.format(severity, index)
                    # WAV headers are detectable irrespective of extension.
                    # Synthetic PCM tests plumbing only, not recognition.
                    with wave.open(str(path), 'wb') as stream:
                        stream.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
                        stream.writeframes((level * 2 + index).to_bytes(2, 'little', signed=True) * 8000)
                    originals[path] = file_sha256(path)
            originals[manifest] = file_sha256(manifest)
            args = SimpleNamespace(source=str(source), output=str(output), weak_counting=True)
            with contextlib.redirect_stdout(io.StringIO()):
                report = prepare_preview(args)
            prepared = load_manifest(output / 'weak-counting.jsonl', 'recording-only')
            self.assertEqual(len(prepared), 8)
            self.assertEqual([sum(row['split'] == split for row in prepared) for split in ('train', 'validation', 'test')], [4, 2, 2])
            self.assertTrue(all(row['site'] is None and row['sample_id'] is None and row['speaker_id'] is None for row in prepared))
            self.assertTrue(all(row['text_status'] == 'task_prompt_unverified' and row['text'] == TASK_TEXT for row in prepared))
            self.assertEqual(report['matched_preview_sample_ids'], 0)
            self.assertEqual(len(report['streams']), 8)
            self.assertTrue(all(stream['video_uri'] is None and stream['matched_audio'] == [] for stream in report['streams']))
            with (output / 'annotations.csv').open(encoding='utf-8-sig', newline='') as stream:
                annotations = list(csv.DictReader(stream))
            self.assertTrue(all(not row['text'] and not row['site'] for row in annotations))
            for path, digest in originals.items():
                self.assertEqual(file_sha256(path), digest)
            with self.assertRaisesRegex(ValueError, 'never overwritten'):
                prepare_preview(args)
            self.assertFalse(json.loads((output / 'audit.json').read_text(encoding='utf-8'))['weak_experiment']['deployment_ready'])


if __name__ == '__main__':
    unittest.main()
