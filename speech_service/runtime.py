"""Local-only Whisper inference; no model downloads or training during requests."""

import importlib.util
import io
import json
import math
import os
from pathlib import Path
import threading
import time


ROOT = Path(__file__).resolve().parent.parent
SAMPLE_RATE = 16000
MAX_AUDIO_BYTES = 12 * 1024 * 1024
MAX_AUDIO_SECONDS = 60
MIN_AUDIO_SECONDS = 0.3
AUDIO_TYPES = {
    'audio/webm', 'audio/ogg', 'audio/mp4', 'audio/wav', 'audio/x-wav',
    'audio/wave', 'video/webm', 'video/mp4',
}


class SpeechError(Exception):
    """A public error code with no local paths, audio, or dependency diagnostics."""

    def __init__(self, code, status=503):
        super().__init__(code)
        self.code = code
        self.status = status


def dependencies_available():
    return all(importlib.util.find_spec(name) is not None
               for name in ('faster_whisper', 'ctranslate2', 'av', 'numpy'))


def model_path(mode):
    if mode == 'general':
        value = os.environ.get('YIQIAO_SPEECH_MODEL', '').strip()
        return Path(value).expanduser().resolve() if value else ROOT / 'models' / 'speech' / 'whisper-small'
    if mode == 'dysarthric':
        value = os.environ.get('YIQIAO_SPEECH_ADAPTED_MODEL', '').strip()
        return Path(value).expanduser().resolve() if value else None
    raise SpeechError('invalid_speech_mode', 422)


def model_ready(path, adapted=False):
    """Require tokenizer assets locally so faster-whisper cannot fetch them implicitly."""
    if path is None or not all((path / name).is_file()
                               for name in ('model.bin', 'config.json', 'tokenizer.json')):
        return False
    try:
        config = json.loads((path / 'config.json').read_text(encoding='utf-8'))
        if not isinstance(config, dict) or config.get('is_multilingual') is False:
            return False
        if adapted:
            metadata = json.loads((path / 'yiqiao_model.json').read_text(encoding='utf-8'))
            if not isinstance(metadata, dict) or metadata.get('language') != 'zh' or metadata.get('adapted') is not True:
                return False
            if metadata.get('deployment_ready') is False:
                return False
            steps = metadata.get('optimizer_steps')
            if metadata.get('status') != 'complete' or type(steps) is not int or steps <= 0:
                return False
        return True
    except (OSError, ValueError, TypeError):
        return False


def decode_audio(payload):
    """Decode incrementally to bound expanded audio, preserving all pauses."""
    import av
    import numpy as np

    chunks = []
    sample_count = 0

    def append(frames):
        nonlocal sample_count
        for frame in frames:
            values = frame.to_ndarray().reshape(-1)
            sample_count += len(values)
            if sample_count > SAMPLE_RATE * MAX_AUDIO_SECONDS:
                raise SpeechError('audio_too_long', 413)
            chunks.append(values)

    try:
        with av.open(io.BytesIO(payload)) as container:
            if not container.streams.audio:
                raise SpeechError('invalid_audio', 422)
            resampler = av.AudioResampler(format='s16', layout='mono', rate=SAMPLE_RATE)
            for frame in container.decode(audio=0):
                append(resampler.resample(frame))
            append(resampler.resample(None))
        if sample_count < SAMPLE_RATE * MIN_AUDIO_SECONDS:
            raise SpeechError('audio_too_short', 422)
        return np.concatenate(chunks).astype(np.float32) / 32768.0
    except SpeechError:
        raise
    except Exception:
        raise SpeechError('invalid_audio', 422) from None


def load_model(path):
    from faster_whisper import WhisperModel

    return WhisperModel(str(path), device='cpu', compute_type='int8',
                        cpu_threads=4, num_workers=1, local_files_only=True)


class SpeechRuntime:
    def __init__(self):
        self._lock = threading.Lock()
        self._models = {}

    def health(self):
        dependencies = dependencies_available()
        general = model_path('general')
        adapted = model_path('dysarthric')
        return {
            'available': dependencies and model_ready(general),
            'adapted_available': dependencies and model_ready(adapted, adapted=True),
            'model_loaded': any(key in self._models for key in (str(general), str(adapted))),
            'language': 'zh',
            'engine': 'faster-whisper',
            'dependencies_available': dependencies,
        }

    def _model(self, mode):
        path = model_path(mode)
        if not model_ready(path, adapted=mode == 'dysarthric'):
            raise SpeechError('adapted_model_missing' if mode == 'dysarthric' else 'speech_model_missing')
        key = str(path)
        if key not in self._models:
            try:
                model = load_model(path)
                if not model.model.is_multilingual:
                    raise SpeechError('speech_model_invalid')
            except SpeechError:
                raise
            except Exception:
                raise SpeechError('speech_model_invalid', 502) from None
            self._models[key] = model
        return self._models[key]

    def transcribe(self, payload, mode='general', content_type='audio/wav'):
        if mode not in {'general', 'dysarthric'}:
            raise SpeechError('invalid_speech_mode', 422)
        if content_type.split(';', 1)[0].strip().lower() not in AUDIO_TYPES:
            raise SpeechError('unsupported_audio_type', 415)
        if not isinstance(payload, bytes) or not 0 < len(payload) <= MAX_AUDIO_BYTES:
            raise SpeechError('audio_size', 413)
        if not dependencies_available():
            raise SpeechError('speech_dependencies_missing')
        if not model_ready(model_path(mode), adapted=mode == 'dysarthric'):
            raise SpeechError('adapted_model_missing' if mode == 'dysarthric' else 'speech_model_missing')
        if not self._lock.acquire(blocking=False):
            raise SpeechError('speech_busy', 429)
        started = time.monotonic()
        try:
            audio = decode_audio(payload)
            if len(audio) < SAMPLE_RATE * MIN_AUDIO_SECONDS:
                raise SpeechError('audio_too_short', 422)
            if len(audio) > SAMPLE_RATE * MAX_AUDIO_SECONDS:
                raise SpeechError('audio_too_long', 413)
            # Only reject digital/near silence; a low speaking volume is not poor confidence.
            rms = math.sqrt(math.fsum(float(sample) ** 2 for sample in audio) / len(audio))
            if not math.isfinite(rms):
                raise SpeechError('invalid_audio', 422)
            if rms < 0.00001:
                raise SpeechError('no_speech', 422)
            model = self._model(mode)
            inference_started = time.monotonic()
            segments, _info = model.transcribe(
                audio, language='zh', task='transcribe', temperature=0,
                beam_size=5, vad_filter=False, condition_on_previous_text=False,
            )
            text = ''.join(segment.text for segment in segments).strip()
            inference_ms = round((time.monotonic() - inference_started) * 1000)
            if not text:
                raise SpeechError('no_speech', 422)
            return {
                'text': text, 'raw_text': text, 'confidence': None,
                'engine': 'faster-whisper-int8', 'mode': mode,
                'adapted': mode == 'dysarthric', 'language': 'zh',
                'duration_ms': round((time.monotonic() - started) * 1000),
                'inference_ms': inference_ms,
                'audio_duration_ms': round(len(audio) * 1000 / SAMPLE_RATE),
            }
        except SpeechError:
            raise
        except Exception:
            raise SpeechError('speech_inference_failed', 502) from None
        finally:
            self._lock.release()

