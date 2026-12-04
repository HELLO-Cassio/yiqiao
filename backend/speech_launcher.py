"""Own only the speech sidecar process started for this app invocation."""

from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import time
from urllib.parse import urlsplit
from urllib.request import urlopen

from .config import load_env
from .speech import service_url, SpeechError


@contextmanager
def managed_speech():
    root = Path(__file__).resolve().parent.parent
    load_env(root / '.env')
    child = None
    try:
        if os.environ.get('YIQIAO_SPEECH_AUTOSTART', '1') != '0':
            executable = root / '.venv-speech' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
            configured_model = os.environ.get('YIQIAO_SPEECH_MODEL', '').strip()
            model = (root / Path(configured_model).expanduser()) if configured_model else root / 'models' / 'speech' / 'whisper-small'
            if executable.is_file() and (model / 'model.bin').is_file():
                try:
                    url = service_url()
                    try:
                        with urlopen(url + '/api/health', timeout=.4):
                            running = True
                    except OSError:
                        running = False
                    if not running:
                        child = subprocess.Popen(
                            [str(executable), str(root / 'start_speech.py'), '--port', str(urlsplit(url).port)],
                            cwd=str(root), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
                        deadline = time.monotonic() + 5
                        while child.poll() is None and time.monotonic() < deadline:
                            try:
                                with urlopen(url + '/api/health', timeout=.3):
                                    break
                            except OSError:
                                time.sleep(.1)
                except (OSError, SpeechError):
                    print('Local speech service unavailable; browser voice and text remain available.', flush=True)
        yield
    finally:
        if child is not None and child.poll() is None:
            if os.name == 'nt':
                # Windows venv python.exe may own a redirected interpreter child.
                # Terminate only this invocation's process tree, not other services.
                subprocess.run(['taskkill', '/PID', str(child.pid), '/T', '/F'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
            else:
                child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=2)
