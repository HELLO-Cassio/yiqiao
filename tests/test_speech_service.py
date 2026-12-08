import io
import json
import os
from pathlib import Path
from functools import partial
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import importlib.util
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import wave

from speech_service import runtime
from speech_service.server import SpeechHandler


def write_model(folder, adapted=False, language='zh'):
    folder.mkdir(parents=True, exist_ok=True)
    for name, body in (('model.bin', b'test only'), ('config.json', b'{}'), ('tokenizer.json', b'{}')):
        (folder / name).write_bytes(body)
    if adapted:
        (folder / 'yiqiao_model.json').write_text(json.dumps({'language': language, 'adapted': True, 'status': 'complete', 'optimizer_steps': 2}), encoding='utf-8')
    return folder


class LocalModelTests(unittest.TestCase):
    def test_health_checks_local_files_without_importing_or_loading_model(self):
        with tempfile.TemporaryDirectory() as folder:
            base = write_model(Path(folder) / 'general')
            adapted = write_model(Path(folder) / 'adapted', adapted=True)
            with patch.dict(os.environ, {'YIQIAO_SPEECH_MODEL': str(base), 'YIQIAO_SPEECH_ADAPTED_MODEL': str(adapted)}, clear=True), patch('speech_service.runtime.dependencies_available', return_value=True), patch('speech_service.runtime.load_model') as loader:
                state = runtime.SpeechRuntime().health()
                self.assertTrue(state['available'])
                self.assertTrue(state['adapted_available'])
                self.assertFalse(state['model_loaded'])
                self.assertEqual(state['language'], 'zh')
                loader.assert_not_called()

    def test_adapted_mode_requires_chinese_training_metadata_and_never_falls_back(self):
        with tempfile.TemporaryDirectory() as folder:
            base = write_model(Path(folder) / 'general')
            adapted = write_model(Path(folder) / 'adapted', adapted=True, language='en')
            with patch.dict(os.environ, {'YIQIAO_SPEECH_MODEL': str(base), 'YIQIAO_SPEECH_ADAPTED_MODEL': str(adapted)}, clear=True), patch('speech_service.runtime.dependencies_available', return_value=True), patch('speech_service.runtime.load_model') as loader:
                engine = runtime.SpeechRuntime()
                self.assertTrue(engine.health()['available'])
                self.assertFalse(engine.health()['adapted_available'])
                with self.assertRaises(runtime.SpeechError) as error:
                    engine.transcribe(b'audio', mode='dysarthric')
                self.assertEqual(error.exception.code, 'adapted_model_missing')
                loader.assert_not_called()

    def test_missing_tokenizer_prevents_implicit_download(self):
        with tempfile.TemporaryDirectory() as folder:
            base = write_model(Path(folder))
            (base / 'tokenizer.json').unlink()
            self.assertFalse(runtime.model_ready(base))

    def test_adapted_mode_requires_completed_optimizer_steps(self):
        with tempfile.TemporaryDirectory() as folder:
            adapted = write_model(Path(folder), adapted=True)
            for status, steps in (('pending', 3), ('complete', 0), ('complete', True), ('complete', None)):
                (adapted / 'yiqiao_model.json').write_text(json.dumps({'language': 'zh', 'adapted': True, 'status': status, 'optimizer_steps': steps}), encoding='utf-8')
                self.assertFalse(runtime.model_ready(adapted, adapted=True))

    def test_weak_counting_experiment_is_not_exposed_as_deployable_adapted_asr(self):
        with tempfile.TemporaryDirectory() as folder:
            adapted = write_model(Path(folder), adapted=True)
            path = adapted / 'yiqiao_model.json'
            metadata = json.loads(path.read_text(encoding='utf-8'))
            metadata.update(deployment_ready=False, reference_status='task_prompt_unverified')
            path.write_text(json.dumps(metadata), encoding='utf-8')
            self.assertFalse(runtime.model_ready(adapted, adapted=True))

    def test_loaded_english_only_model_is_refused_even_with_chinese_parameter(self):
        with tempfile.TemporaryDirectory() as folder:
            base = write_model(Path(folder))
            model = SimpleNamespace(model=SimpleNamespace(is_multilingual=False))
            with patch.dict(os.environ, {'YIQIAO_SPEECH_MODEL': str(base)}, clear=True), patch('speech_service.runtime.dependencies_available', return_value=True), patch('speech_service.runtime.decode_audio', return_value=[0.02] * 16000), patch('speech_service.runtime.load_model', return_value=model):
                with self.assertRaises(runtime.SpeechError) as error:
                    runtime.SpeechRuntime().transcribe(b'audio')
                self.assertEqual(error.exception.code, 'speech_model_invalid')

    def test_chinese_transcription_preserves_pauses_and_does_not_invent_confidence(self):
        with tempfile.TemporaryDirectory() as folder:
            base = write_model(Path(folder))
            from unittest.mock import Mock
            model = SimpleNamespace(model=SimpleNamespace(is_multilingual=True), transcribe=Mock(return_value=([SimpleNamespace(text='我想'), SimpleNamespace(text='喝水')], None)))
            with patch.dict(os.environ, {'YIQIAO_SPEECH_MODEL': str(base)}, clear=True), patch('speech_service.runtime.dependencies_available', return_value=True), patch('speech_service.runtime.decode_audio', return_value=[0.02] * 16000), patch('speech_service.runtime.load_model', return_value=model) as loader:
                engine = runtime.SpeechRuntime()
                result = engine.transcribe(b'audio', content_type='audio/webm;codecs=opus')
                self.assertEqual(result['text'], '我想喝水')
                self.assertEqual(result['raw_text'], result['text'])
                self.assertIsNone(result['confidence'])
                self.assertFalse(result['adapted'])
                self.assertEqual(result['audio_duration_ms'], 1000)
                self.assertGreaterEqual(result['inference_ms'], 0)
                options = model.transcribe.call_args.kwargs
                self.assertEqual(options['language'], 'zh')
                self.assertEqual(options['task'], 'transcribe')
                self.assertFalse(options['vad_filter'])
                self.assertTrue(engine.health()['model_loaded'])
                engine.transcribe(b'audio')
                self.assertEqual(loader.call_count, 1)

    def test_audio_limits_busy_and_empty_results_do_not_report_success(self):
        with tempfile.TemporaryDirectory() as folder:
            base = write_model(Path(folder))
            with patch.dict(os.environ, {'YIQIAO_SPEECH_MODEL': str(base)}, clear=True), patch('speech_service.runtime.dependencies_available', return_value=True):
                engine = runtime.SpeechRuntime()
                for duration, code in ((100, 'audio_too_short'), (16000 * 61, 'audio_too_long')):
                    with patch('speech_service.runtime.decode_audio', return_value=[0] * duration), self.assertRaises(runtime.SpeechError) as error:
                        engine.transcribe(b'audio')
                    self.assertEqual(error.exception.code, code)
                engine._lock.acquire()
                try:
                    with self.assertRaises(runtime.SpeechError) as error:
                        engine.transcribe(b'audio')
                    self.assertEqual(error.exception.status, 429)
                finally:
                    engine._lock.release()
                model = SimpleNamespace(model=SimpleNamespace(is_multilingual=True), transcribe=lambda *_a, **_k: ([], None))
                with patch('speech_service.runtime.decode_audio', return_value=[0.02] * 16000), patch('speech_service.runtime.load_model', return_value=model), self.assertRaises(runtime.SpeechError) as error:
                    engine.transcribe(b'audio')
                self.assertEqual(error.exception.code, 'no_speech')

    def test_silence_never_reaches_asr_or_creates_hallucinated_transcript(self):
        with tempfile.TemporaryDirectory() as folder:
            base = write_model(Path(folder))
            with patch.dict(os.environ, {'YIQIAO_SPEECH_MODEL': str(base)}, clear=True), patch('speech_service.runtime.dependencies_available', return_value=True), patch('speech_service.runtime.decode_audio', return_value=[0.0] * 16000), patch('speech_service.runtime.load_model') as loader:
                with self.assertRaises(runtime.SpeechError) as error:
                    runtime.SpeechRuntime().transcribe(b'audio')
                self.assertEqual(error.exception.code, 'no_speech')
                loader.assert_not_called()

    @unittest.skipUnless(importlib.util.find_spec('av') and importlib.util.find_spec('numpy'), 'optional speech decoder not installed')
    def test_real_wav_decoder_resamples_stereo_and_rejects_corrupt_audio(self):
        content = io.BytesIO()
        with wave.open(content, 'wb') as output:
            output.setnchannels(2)
            output.setsampwidth(2)
            output.setframerate(48000)
            output.writeframes(b'\0\0\0\0' * 48000)
        audio = runtime.decode_audio(content.getvalue())
        self.assertEqual(len(audio), 16000)
        with self.assertRaises(runtime.SpeechError) as error:
            runtime.decode_audio(b'not an audio file')
        self.assertEqual(error.exception.code, 'invalid_audio')


class SpeechHttpTests(unittest.TestCase):
    def test_raw_audio_protocol_and_origin_validation(self):
        class FakeRuntime:
            def health(self):
                return {'available': True, 'adapted_available': False, 'model_loaded': False, 'language': 'zh'}

            def transcribe(self, data, mode, content_type):
                self.last_request = (data, mode, content_type)
                return {'text': '我想喝水', 'confidence': None, 'language': 'zh'}

        engine = FakeRuntime()
        server = ThreadingHTTPServer(('127.0.0.1', 0), partial(SpeechHandler, runtime=engine))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        connection = HTTPConnection('127.0.0.1', server.server_port, timeout=3)
        try:
            connection.request('GET', '/api/health')
            response = connection.getresponse()
            self.assertTrue(json.loads(response.read())['available'])
            connection.request('POST', '/api/transcribe?mode=general', b'audio bytes', {'Content-Type': 'audio/webm'})
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.read())['text'], '我想喝水')
            self.assertEqual(engine.last_request, (b'audio bytes', 'general', 'audio/webm'))
            connection.request('POST', '/api/transcribe', b'audio', {'Content-Type': 'audio/wav', 'Origin': 'https://other.example'})
            response = connection.getresponse()
            self.assertEqual(response.status, 403)
            self.assertEqual(json.loads(response.read()), {'error': 'origin_denied'})
            connection.request('POST', '/api/transcribe?mode=general&mode=dysarthric', b'audio', {'Content-Type': 'audio/wav'})
            response = connection.getresponse()
            self.assertEqual(response.status, 422)
            self.assertEqual(json.loads(response.read()), {'error': 'invalid_speech_mode'})
        finally:
            connection.close()
            server.shutdown()
            server.server_close()


if __name__ == '__main__':
    unittest.main()
