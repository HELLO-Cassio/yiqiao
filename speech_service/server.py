"""Loopback-only optional ASR sidecar using the Python standard library."""

import argparse
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from urllib.parse import parse_qs, urlsplit

from .runtime import MAX_AUDIO_BYTES, SpeechError, SpeechRuntime


class SpeechHandler(BaseHTTPRequestHandler):
    def __init__(self, *args, runtime, **kwargs):
        self.runtime = runtime
        super().__init__(*args, **kwargs)

    def log_message(self, *_args):
        # Do not record audio content, user identifiers or model paths.
        pass

    def json_response(self, status, value):
        body = json.dumps(value, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        if urlsplit(self.path).path != '/api/health':
            self.json_response(404, {'error': 'not_found'})
            return
        self.json_response(200, self.runtime.health())

    def do_POST(self):
        path = urlsplit(self.path)
        if path.path != '/api/transcribe':
            self.json_response(404, {'error': 'not_found'})
            return
        host = f'127.0.0.1:{self.server.server_port}'
        if self.headers.get('Host') != host or self.headers.get('Origin') not in (None, 'http://' + host):
            self.json_response(403, {'error': 'origin_denied'})
            return
        try:
            query = parse_qs(path.query, keep_blank_values=True)
            if set(query) - {'mode'} or len(query.get('mode', ['general'])) != 1:
                raise SpeechError('invalid_speech_mode', 422)
            mode = query.get('mode', ['general'])[0]
            try:
                length = int(self.headers.get('Content-Length', '0'))
            except ValueError:
                raise SpeechError('audio_size', 413) from None
            if not 0 < length <= MAX_AUDIO_BYTES:
                raise SpeechError('audio_size', 413)
            self.connection.settimeout(15)
            audio = self.rfile.read(length)
            if len(audio) != length:
                raise SpeechError('audio_size', 413)
            result = self.runtime.transcribe(audio, mode, self.headers.get('Content-Type', ''))
            self.json_response(200, result)
        except SpeechError as error:
            self.json_response(error.status, {'error': error.code})
        except TimeoutError:
            self.json_response(408, {'error': 'speech_upload_timeout'})
        except Exception:
            self.json_response(502, {'error': 'speech_unavailable'})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8788)
    args = parser.parse_args()
    runtime = SpeechRuntime()
    server = ThreadingHTTPServer(('127.0.0.1', args.port), partial(SpeechHandler, runtime=runtime))
    print(f'Yiqiao speech service: http://127.0.0.1:{server.server_port}', flush=True)
    print('Chinese models must already exist locally. No model is downloaded by this service.', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()

