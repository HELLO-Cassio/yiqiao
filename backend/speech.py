"""Same-origin gateway to the optional local Chinese speech service."""

import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

MAX_AUDIO_BYTES = 12 * 1024 * 1024
AUDIO_TYPES = {'audio/webm', 'audio/ogg', 'audio/mp4', 'audio/wav', 'audio/x-wav'}


class SpeechError(Exception):
    def __init__(self, code, status=502):
        super().__init__(code)
        self.code, self.status = code, status


def service_url():
    base = os.environ.get('YIQIAO_SPEECH_URL', 'http://127.0.0.1:8788').strip().rstrip('/')
    try:
        parsed = urlsplit(base)
        if (parsed.scheme != 'http' or parsed.hostname != '127.0.0.1'
                or parsed.username or parsed.password or parsed.query or parsed.fragment
                or parsed.path or not parsed.port):
            raise ValueError('Invalid local speech address')
    except ValueError:
        raise SpeechError('speech_configuration_invalid', 503) from None
    return base


def configuration():
    result = {'available': False, 'adapted_available': False, 'model_loaded': False, 'language': 'zh'}
    try:
        with urlopen(service_url() + '/api/health', timeout=1) as response:
            body = json.loads(response.read(64000))
        if not isinstance(body, dict) or body.get('language') != 'zh':
            return result
        for key in ('available', 'adapted_available', 'model_loaded'):
            result[key] = body.get(key) is True
    except (SpeechError, OSError, ValueError, TypeError):
        pass
    return result


def transcribe(audio, content_type, mode):
    if mode not in {'general', 'dysarthric'}:
        raise SpeechError('invalid_speech_mode', 422)
    mime = content_type.split(';', 1)[0].strip().lower()
    if mime not in AUDIO_TYPES:
        raise SpeechError('unsupported_audio_type', 415)
    if not 0 < len(audio) <= MAX_AUDIO_BYTES:
        raise SpeechError('audio_size', 413)
    request = Request(service_url() + '/api/transcribe?mode=' + mode,
                      data=audio, headers={'Content-Type': content_type})
    try:
        with urlopen(request, timeout=120) as response:
            data = response.read(64001)
    except HTTPError as error:
        # Pass through only the sidecar's known public error codes.
        try:
            detail = json.loads(error.read(4096)).get('error')
        except (ValueError, AttributeError):
            detail = None
        finally:
            error.close()
        codes = {'speech_dependencies_missing', 'speech_model_missing', 'adapted_model_missing',
                 'invalid_audio', 'audio_too_short', 'audio_too_long', 'no_speech',
                 'speech_busy', 'speech_model_invalid', 'speech_inference_failed',
                 'unsupported_audio_type', 'invalid_speech_mode', 'audio_size'}
        raise SpeechError(detail if detail in codes else 'speech_unavailable',
                          error.code if error.code in {400, 413, 415, 422, 429, 503} else 502) from None
    except TimeoutError:
        raise SpeechError('speech_timeout', 504) from None
    except (URLError, OSError):
        raise SpeechError('speech_service_unavailable', 503) from None
    try:
        if len(data) > 64000:
            raise ValueError('Response too large')
        result = json.loads(data)
        if (not isinstance(result, dict) or not isinstance(result.get('text'), str)
                or not result['text'].strip() or len(result['text']) > 2000
                or result.get('language') != 'zh' or result.get('mode') != mode
                or result.get('adapted') is not (mode == 'dysarthric')):
            raise ValueError('Invalid speech result')
        return {key: result.get(key) for key in
                ('text', 'engine', 'mode', 'language', 'adapted', 'inference_ms', 'confidence')}
    except (ValueError, TypeError):
        raise SpeechError('invalid_speech_response') from None
