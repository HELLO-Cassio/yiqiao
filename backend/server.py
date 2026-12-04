"""Run Yiqiao locally with the frontend and agent API."""

import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading
import webbrowser
import json
from urllib.parse import urlsplit, parse_qs
from . import agent, speech


class AgentHandler(SimpleHTTPRequestHandler):
    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        '.js': 'text/javascript',
        '.mjs': 'text/javascript',
        '.onnx': 'application/octet-stream',
    }

    def end_headers(self):
        self.send_header('Cache-Control', 'no-store')
        super().end_headers()

    def json_response(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if urlsplit(self.path).path == '/api/speech/config':
            self.json_response(200, speech.configuration())
            return
        if urlsplit(self.path).path == '/api/agent/config':
            self.json_response(200, {'available': agent.available()})
            return
        super().do_GET()

    def do_POST(self):
        path = urlsplit(self.path)
        if path.path not in {'/api/agent/turn', '/api/speech/transcribe'}:
            self.json_response(404, {'error': 'not_found'})
            return
        # Browsers must submit same-origin JSON. Reject cross-site model invocations.
        # Accept both 127.0.0.1 and localhost loopback forms.
        port = self.server.server_port
        origins = {f'http://127.0.0.1:{port}', f'http://localhost:{port}'}
        hosts = {f'127.0.0.1:{port}', f'localhost:{port}'}
        if self.headers.get('Origin') not in (None, *origins) or self.headers.get('Host') not in hosts:
            # Drain a small rejected body so Windows does not reset the socket
            # before the caller can receive the 403. Never accept/process it.
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if 0 < length <= 64000:
                    self.connection.settimeout(.5)
                    self.rfile.read(length)
            except (ValueError, OSError):
                pass
            self.json_response(403, {'error': 'origin_denied'})
            return
        if path.path == '/api/speech/transcribe':
            self.speech_request(path)
            return
        if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
            self.json_response(415, {'error': 'json_required'})
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 64000:
                self.json_response(413, {'error': 'request_size'})
                return
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError('Invalid payload')
            if not agent.available():
                self.json_response(503, {'error': 'agent_not_configured'})
                return
            self.json_response(200, agent.clarify(payload))
        except agent.AgentError as error:
            self.json_response(error.status, {'error': error.code})
        except (ValueError, KeyError, TypeError):
            self.json_response(422, {'error': 'invalid_agent_payload'})
        except Exception:
            # Never return provider bodies, credentials or user content in diagnostics.
            self.json_response(502, {'error': 'agent_unavailable'})

    def speech_request(self, path):
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= speech.MAX_AUDIO_BYTES:
                raise speech.SpeechError('audio_size', 413)
            content_type = self.headers.get('Content-Type', '')
            if content_type.split(';', 1)[0].strip().lower() not in speech.AUDIO_TYPES:
                raise speech.SpeechError('unsupported_audio_type', 415)
            mode = parse_qs(path.query).get('mode', ['general'])
            if len(mode) != 1 or mode[0] not in {'general', 'dysarthric'}:
                raise speech.SpeechError('invalid_speech_mode', 422)
            self.connection.settimeout(15)
            audio = self.rfile.read(length)
            if len(audio) != length:
                raise speech.SpeechError('audio_size', 413)
            self.json_response(200, speech.transcribe(audio, content_type, mode[0]))
        except speech.SpeechError as error:
            self.json_response(error.status, {'error': error.code})
        except (ValueError, TypeError):
            self.json_response(422, {'error': 'invalid_speech_payload'})
        except Exception:
            self.json_response(502, {'error': 'speech_unavailable'})


def main():
    from .config import load_env
    load_env(Path(__file__).resolve().parent.parent / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--port', type=int, default=0)
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent / 'frontend'
    if not (root / 'app.js').is_file():
        parser.error(f'Frontend files are missing: {root}')

    handler = partial(AgentHandler, directory=str(root))
    try:
        server = ThreadingHTTPServer(('127.0.0.1', args.port), handler)
    except OSError:
        # Use our own server even when another demo already occupies this port.
        # Never open an unrelated or stale service on the occupied port.
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
    url = f'http://127.0.0.1:{server.server_port}/index.html?v=orbit'
    print(f'Yiqiao unified UI: {url}', flush=True)
    print('Keep this window open. Press Ctrl+C to stop.', flush=True)
    opener = None
    if not args.no_browser:
        def open_browser():
            try:
                if not webbrowser.open(url):
                    print('Open the URL above in your browser.', flush=True)
            except webbrowser.Error:
                print('Open the URL above in your browser.', flush=True)

        opener = threading.Timer(0.5, open_browser)
        opener.daemon = True
        opener.start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nYiqiao stopped.', flush=True)
    finally:
        if opener:
            opener.cancel()
        server.server_close()


if __name__ == '__main__':
    main()
