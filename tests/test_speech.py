import io
import json
import os
import threading
import unittest
from functools import partial
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from unittest.mock import patch

from backend import speech
from backend.server import AgentHandler


class SpeechGatewayTests(unittest.TestCase):
    def test_health_is_unavailable_when_sidecar_stopped(self):
        with patch('backend.speech.urlopen', side_effect=URLError('offline')):
            self.assertFalse(speech.configuration()['available'])

    def test_gateway_only_contacts_loopback_sidecar(self):
        for url in ('https://external.test:8788', 'http://localhost:8788',
                    'http://127.0.0.1:8788/?key=x', 'http://user@127.0.0.1:8788'):
            with self.subTest(url=url), patch.dict(os.environ, {'YIQIAO_SPEECH_URL': url}):
                with self.assertRaises(speech.SpeechError):
                    speech.service_url()

    def test_raw_audio_is_forwarded_and_result_is_not_implicitly_adapted(self):
        result = {'text': '我想喝水', 'language': 'zh', 'mode': 'general', 'adapted': False,
                  'engine': 'whisper-small', 'confidence': None, 'inference_ms': 100}
        with patch('backend.speech.urlopen', return_value=io.BytesIO(json.dumps(result).encode())) as remote:
            self.assertEqual(speech.transcribe(b'fake-audio', 'audio/webm;codecs=opus', 'general'), result)
            self.assertEqual(remote.call_args.args[0].data, b'fake-audio')
        with patch('backend.speech.urlopen', return_value=io.BytesIO(json.dumps({**result, 'mode': 'dysarthric'}).encode())):
            with self.assertRaises(speech.SpeechError):
                speech.transcribe(b'fake-audio', 'audio/webm', 'dysarthric')

    def test_errors_never_forward_sidecar_diagnostics(self):
        error = HTTPError('http://127.0.0.1:8788', 500, 'private', {}, io.BytesIO(b'{"error":"private-diagnostic"}'))
        with patch('backend.speech.urlopen', side_effect=error):
            with self.assertRaises(speech.SpeechError) as raised:
                speech.transcribe(b'audio', 'audio/wav', 'general')
            self.assertEqual(raised.exception.code, 'speech_unavailable')

    def test_same_origin_http_upload_and_cross_origin_guard(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), partial(AgentHandler, directory='frontend'))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        connection = HTTPConnection('127.0.0.1', server.server_port, timeout=3)
        try:
            with patch('backend.speech.transcribe', return_value={'text': '测试'}) as recognize:
                connection.request('POST', '/api/speech/transcribe?mode=general', b'audio', {'Content-Type': 'audio/webm'})
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(json.loads(response.read()), {'text': '测试'})
                recognize.assert_called_once_with(b'audio', 'audio/webm', 'general')
                connection.request('POST', '/api/speech/transcribe', b'audio', {'Content-Type': 'audio/webm', 'Origin': 'https://other.test'})
                response = connection.getresponse()
                self.assertEqual(response.status, 403)
                response.read()
        finally:
            connection.close()
            server.shutdown()
            server.server_close()


if __name__ == '__main__':
    unittest.main()
