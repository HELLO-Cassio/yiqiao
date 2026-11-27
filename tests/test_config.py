import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from backend.config import load_env

class ConfigTests(unittest.TestCase):
    def test_only_allowed_keys_and_existing_env_wins(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'.env'
            p.write_text('YIQIAO_AGENT_MODEL="local-model"\nYIQIAO_AGENT_API_KEY=test-only\nOTHER_KEY=ignored\n', encoding='utf-8')
            with patch.dict(os.environ, {'YIQIAO_AGENT_MODEL':'existing'}, clear=True):
                load_env(p)
                self.assertEqual(os.environ['YIQIAO_AGENT_MODEL'],'existing')
                self.assertEqual(os.environ['YIQIAO_AGENT_API_KEY'],'test-only')
                self.assertNotIn('OTHER_KEY',os.environ)
    def test_missing_file_is_optional(self):
        with tempfile.TemporaryDirectory() as folder:
            load_env(Path(folder)/'missing.env')
