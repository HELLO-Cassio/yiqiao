"""Training contracts and paired evaluation orchestration; no actual models/data downloads."""
import contextlib
import io
import json
import sys
import tempfile
import types
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from speech_training.__main__ import main
from speech_training.data import describe_manifest, load_manifest, normalize_text
from speech_training.metrics import character_errors, summarize
from speech_training.pipeline import evaluate, export, require_multilingual, select_training_checkpoint, training_provenance


def wav(path, sample=1):
    # Synthetic fixtures only verify WAV/manifest plumbing, not ASR quality.
    with wave.open(str(path), 'wb') as stream:
        stream.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        stream.writeframes(sample.to_bytes(2, 'little', signed=True) * 8000)


def fixture(folder):
    rows = []
    for index, split in enumerate(('train', 'validation', 'test'), 1):
        wav(folder / (split + '.wav'), index)
        rows.append({'audio': split + '.wav', 'text': ['我想喝水', '请帮我拿眼镜', '五分钟后提醒我休息'][index - 1],
                     'speaker_id': 'person_a', 'session_id': 'day_' + str(index),
                     'recording_id': 'utterance_' + str(index), 'language': 'zh',
                     'is_dysarthric': True, 'split': split})
    manifest = folder / 'manifest.jsonl'
    save_manifest(manifest, rows)
    return manifest, rows


def save_manifest(path, rows):
    path.write_text('\n'.join(json.dumps(row, ensure_ascii=False) for row in rows), encoding='utf-8')


class SpeechDataTests(unittest.TestCase):
    def test_personalized_sessions_validate_and_speaker_independent_is_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest, _ = fixture(Path(tmp))
            rows = load_manifest(manifest)
            audit = describe_manifest(rows, 'personalized')
            self.assertEqual(audit['counts'], {'train': 1, 'validation': 1, 'test': 1})
            self.assertEqual(audit['dysarthric_training_samples'], 1)
            self.assertEqual(len(audit['manifest_sha256']), 64)
            with self.assertRaisesRegex(ValueError, 'Speaker leaks'):
                load_manifest(manifest, 'speaker-independent')

    def test_session_recording_and_identical_audio_cannot_leak(self):
        for kind in ('session_id', 'recording_id', 'audio_hash'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                manifest, rows = fixture(folder)
                if kind == 'audio_hash':
                    (folder / 'test.wav').write_bytes((folder / 'train.wav').read_bytes())
                else:
                    rows[2][kind] = rows[0][kind]
                    save_manifest(manifest, rows)
                with self.assertRaisesRegex(ValueError, 'leaks across splits'):
                    load_manifest(manifest)

    def test_missing_data_english_language_and_missing_test_split_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest, rows = fixture(Path(tmp))
            rows[0]['language'] = 'en'
            save_manifest(manifest, rows)
            with self.assertRaisesRegex(ValueError, 'language=zh'):
                load_manifest(manifest)
            save_manifest(manifest, rows[1:])
            with self.assertRaisesRegex(ValueError, 'Missing reserved splits'):
                load_manifest(manifest)
            save_manifest(manifest, [{**row, 'language': 'zh', 'audio': 'missing.wav'} for row in rows])
            with self.assertRaisesRegex(ValueError, 'Audio file is missing'):
                load_manifest(manifest)

    def test_dataset_fingerprint_changes_when_audio_or_transcript_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            manifest, rows = fixture(folder)
            before = describe_manifest(load_manifest(manifest), 'personalized')['manifest_sha256']
            rows[0]['text'] = '我不想喝水'
            save_manifest(manifest, rows)
            after = describe_manifest(load_manifest(manifest), 'personalized')['manifest_sha256']
            self.assertNotEqual(before, after)
            wav(folder / 'train.wav', 10)
            changed = describe_manifest(load_manifest(manifest), 'personalized')['manifest_sha256']
            self.assertNotEqual(after, changed)

    def test_unknown_speakers_are_only_allowed_in_explicit_recording_only_experiments(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest, rows = fixture(Path(tmp))
            for row in rows:
                row.update(speaker_id=None, session_id=None, text_status='task_prompt_unverified')
            save_manifest(manifest, rows)
            with self.assertRaisesRegex(ValueError, 'speaker_id'):
                load_manifest(manifest)
            loaded = load_manifest(manifest, 'recording-only')
            audit = describe_manifest(loaded, 'recording-only')
            self.assertEqual(audit['speakers'], 0)
            self.assertEqual(audit['unknown_speaker_samples'], 3)
            self.assertEqual(audit['unverified_reference_samples'], 3)
            scores = summarize([{**row, 'prediction': row['text']} for row in loaded], 'prediction')
            self.assertIsNone(scores['speaker_macro_cer'])
            self.assertEqual(scores['per_speaker_cer'], {})
            rows[2]['recording_id'] = rows[0]['recording_id']
            save_manifest(manifest, rows)
            with self.assertRaisesRegex(ValueError, 'leaks across splits'):
                load_manifest(manifest, 'recording-only')

    def test_unverified_task_prompt_requires_explicit_training_option(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest, rows = fixture(Path(tmp))
            for row in rows:
                row['text_status'] = 'task_prompt_unverified'
            save_manifest(manifest, rows)
            with contextlib.redirect_stderr(io.StringIO()), patch('speech_training.pipeline.training_dependencies') as dependencies:
                self.assertEqual(main(['train', '--manifest', str(manifest), '--output', str(Path(tmp)/'model')]), 2)
            dependencies.assert_not_called()

    def test_validation_cli_does_not_load_training_dependencies(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest, _ = fixture(Path(tmp))
            with patch('speech_training.pipeline.training_dependencies', side_effect=AssertionError('not needed')):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(main(['validate', '--manifest', str(manifest)]), 0)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(['train', '--manifest', 'missing.jsonl', '--output', 'unused']), 2)


class SpeechScoringTests(unittest.TestCase):
    def test_cer_counts_negations_and_insertions_without_clamping(self):
        self.assertEqual(normalize_text(' Ａ， 不要 ！'), 'a不要')
        self.assertEqual(character_errors('不要', '要')['deletions'], 1)
        result = character_errors('水', '我想喝水')
        self.assertEqual(result['insertions'], 3)
        self.assertEqual(result['cer'], 3)
        self.assertNotEqual(normalize_text('-5'), normalize_text('5'))
        with self.assertRaises(ValueError):
            character_errors('！！！', '水')

    def test_speaker_macro_does_not_hide_a_short_utterance_speaker(self):
        rows = [{'speaker_id': 'a', 'text': '水', 'pred': ''},
                {'speaker_id': 'b', 'text': '我要喝水我要吃饭', 'pred': '我要喝水我要吃饭'}]
        scores = summarize(rows, 'pred')
        self.assertEqual(scores['speaker_macro_cer'], 0.5)
        self.assertLess(scores['cer'], scores['speaker_macro_cer'])


class SpeechCheckpointTests(unittest.TestCase):
    def test_english_only_tokenizers_are_rejected_even_if_language_setting_changes(self):
        config = types.SimpleNamespace(model_type='whisper', vocab_size=51865)
        with self.assertRaisesRegex(ValueError, 'English-only'):
            require_multilingual(types.SimpleNamespace(get_vocab=lambda: {'<|en|>': 1}), config)
        require_multilingual(types.SimpleNamespace(get_vocab=lambda: {'<|zh|>': 50260}), config)
        with self.assertRaisesRegex(ValueError, 'English-only'):
            require_multilingual(types.SimpleNamespace(get_vocab=lambda: {'<|zh|>': 50260}),
                                 types.SimpleNamespace(model_type='whisper', vocab_size=51864))

    def test_skipped_fp16_epoch_cannot_select_untrained_weights(self):
        run = {'optimizer_steps': 0, 'selected_best_optimizer_steps': 0}
        self.assertFalse(select_training_checkpoint(run, 1, 0.1))
        self.assertNotIn('best_epoch', run)
        run['optimizer_steps'] = 2
        # A later trained epoch is eligible even if its CER is worse than the skipped epoch.
        self.assertTrue(select_training_checkpoint(run, 2, 0.2))
        self.assertEqual(run['selected_best_optimizer_steps'], 2)
        self.assertEqual(run['best_epoch'], 2)
        run['optimizer_steps'] = 3
        self.assertFalse(select_training_checkpoint(run, 3, 0.3))
        self.assertEqual(run['selected_best_optimizer_steps'], 2)

    def test_generic_or_incomplete_runs_cannot_be_labelled_as_adapted(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with self.assertRaisesRegex(ValueError, 'no training_run'):
                training_provenance(folder)
            (folder / 'training_run.json').write_text(json.dumps({'language': 'zh', 'adapted': True, 'status': 'in_progress'}))
            with self.assertRaisesRegex(ValueError, 'completed Chinese'):
                training_provenance(folder)
            (folder / 'training_run.json').write_text(json.dumps({
                'language': 'zh', 'adapted': True, 'status': 'complete', 'optimizer_steps': 2,
                'selected_best_optimizer_steps': 0, 'dysarthric_training_samples': 1,
                'manifest_sha256': 'sha', 'base_model': 'openai/whisper-small'}))
            with self.assertRaisesRegex(ValueError, 'completed Chinese'):
                training_provenance(folder)

    def test_export_creates_fast_tokenizer_when_training_saved_only_slow_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            checkpoint = folder / 'checkpoint'
            checkpoint.mkdir()
            metadata = {'status': 'complete', 'language': 'zh', 'adapted': True, 'optimizer_steps': 2,
                        'selected_best_optimizer_steps': 2,
                        'dysarthric_training_samples': 1, 'manifest_sha256': 'recorded-dataset-fingerprint',
                        'base_model': 'openai/whisper-small'}
            (checkpoint / 'training_run.json').write_text(json.dumps(metadata))
            (checkpoint / 'preprocessor_config.json').write_text('{}')
            converter_options = []
            class FakeConverter:
                def __init__(self, source, copy_files):
                    converter_options.extend(copy_files)
                def convert(self, output, **kwargs):
                    Path(output).mkdir()
                    (Path(output) / 'model.bin').write_bytes(b'mock-model')
            class FakeFastTokenizer:
                @classmethod
                def from_pretrained(cls, source, **kwargs):
                    return cls()
                def save_pretrained(self, output):
                    (Path(output) / 'tokenizer.json').write_text('{}')
            processor = types.SimpleNamespace(tokenizer=types.SimpleNamespace(get_vocab=lambda: {'<|zh|>': 50260}))
            transformers = types.SimpleNamespace(
                WhisperConfig=types.SimpleNamespace(from_pretrained=lambda *a, **k: types.SimpleNamespace(model_type='whisper', vocab_size=51865)),
                WhisperProcessor=types.SimpleNamespace(from_pretrained=lambda *a, **k: processor),
                WhisperTokenizerFast=FakeFastTokenizer)
            args = types.SimpleNamespace(checkpoint=str(checkpoint), output=str(folder / 'exported'), quantization='int8')
            modules = {'transformers': transformers, 'ctranslate2': types.SimpleNamespace(converters=types.SimpleNamespace(TransformersConverter=FakeConverter))}
            with patch.dict(sys.modules, modules), contextlib.redirect_stdout(io.StringIO()):
                output = export(args)
            self.assertNotIn('tokenizer.json', converter_options)
            self.assertTrue((output / 'tokenizer.json').is_file())
            self.assertTrue(json.loads((output / 'yiqiao_model.json').read_text())['adapted'])

    def test_paired_evaluation_replays_same_audio_and_decoder_settings(self):
        calls = []
        class FakeModel:
            supported_languages = ['en', 'zh']
            def __init__(self, model_id, **kwargs):
                self.model_id = model_id
            def transcribe(self, audio, **kwargs):
                calls.append((self.model_id, audio, kwargs))
                text = '五分钟后提醒我休息' if self.model_id.endswith('adapted') else '五分钟后醒我休息'
                return iter([types.SimpleNamespace(text=text)]), None
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            manifest, _ = fixture(folder)
            rows = load_manifest(manifest)
            adapted = folder / 'adapted'
            adapted.mkdir()
            metadata = {**describe_manifest(rows, 'personalized'), 'language': 'zh', 'adapted': True, 'status': 'complete'}
            (adapted / 'yiqiao_model.json').write_text(json.dumps(metadata))
            args = types.SimpleNamespace(manifest=str(manifest), split_policy='personalized', baseline='small',
                                         adapted=str(adapted), output=str(folder / 'report.json'))
            with patch.dict(sys.modules, {'faster_whisper': types.SimpleNamespace(WhisperModel=FakeModel)}), patch('speech_service.runtime.decode_audio', return_value=[0.01] * 8000) as decode:
                with contextlib.redirect_stdout(io.StringIO()):
                    report = evaluate(args)
            decode.assert_called_once()
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[0][1:], calls[1][1:])
            self.assertEqual(calls[0][2]['language'], 'zh')
            self.assertFalse(calls[0][2]['vad_filter'])
            self.assertGreater(report['baseline']['cer'], report['adapted']['cer'])
            # No score is committed to the repo: fixture predictions only test orchestration.

    def test_weak_reference_report_includes_audio_free_constant_predictor_control(self):
        class FakeModel:
            supported_languages = ['zh']
            def __init__(self, *args, **kwargs):
                pass
            def transcribe(self, audio, **kwargs):
                self_check = not isinstance(audio, (str, Path))
                if not self_check:
                    raise AssertionError('Pass decoded samples, not a PyAV-incompatible filename')
                return iter([types.SimpleNamespace(text='一二三四五')]), None
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            manifest, rows = fixture(folder)
            for row in rows:
                row.update(text='一二三四五六七八九十', text_status='task_prompt_unverified', speaker_id=None, session_id=None)
            save_manifest(manifest, rows)
            loaded = load_manifest(manifest, 'recording-only')
            adapted = folder / 'adapted'
            adapted.mkdir()
            (adapted / 'yiqiao_model.json').write_text(json.dumps({
                **describe_manifest(loaded, 'recording-only'), 'language': 'zh', 'adapted': True, 'status': 'complete'}))
            args = types.SimpleNamespace(manifest=str(manifest), split_policy='recording-only', baseline='base',
                                         adapted=str(adapted), output=str(folder / 'comparison.json'))
            with patch.dict(sys.modules, {'faster_whisper': types.SimpleNamespace(WhisperModel=FakeModel)}), patch('speech_service.runtime.decode_audio', return_value=[0.01] * 8000), contextlib.redirect_stdout(io.StringIO()):
                report = evaluate(args)
            self.assertEqual(report['status'], 'exploratory_task_prompt_comparison')
            self.assertEqual(report['constant_task_text_control']['cer'], 0)
            self.assertFalse(report['constant_task_text_control']['uses_audio'])
            self.assertIsNone(report['adapted']['speaker_macro_cer'])


if __name__ == '__main__':
    unittest.main()
