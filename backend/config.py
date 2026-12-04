"""Load supported model settings without logging secrets."""
import os
from pathlib import Path
KEYS = {'YIQIAO_AGENT_API_KEY', 'YIQIAO_AGENT_BASE_URL', 'YIQIAO_AGENT_MODEL',
        'YIQIAO_SPEECH_URL', 'YIQIAO_SPEECH_MODEL', 'YIQIAO_SPEECH_ADAPTED_MODEL',
        'YIQIAO_SPEECH_AUTOSTART'}
def load_env(path: Path):
    if not path.is_file():
        return
    for raw in path.read_text(encoding='utf-8-sig').splitlines():
        line = raw.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        key, value = key.strip(), value.strip()
        if key not in KEYS:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        os.environ.setdefault(key, value)
