import io
import json
import os
import unittest
import threading
from functools import partial
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from pathlib import Path
from backend import agent
from backend import server as launcher


class AgentGatewayTests(unittest.TestCase):
    def test_no_key_means_unavailable(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(agent.available())
            with self.assertRaises(RuntimeError):
                agent.clarify({'messages': [{'role': 'user', 'content': '喝水'}]})

    def test_untrusted_roles_and_tool_names_are_rejected(self):
        with patch.dict(os.environ, {'YIQIAO_AGENT_API_KEY': 'test-only'}):
            with self.assertRaises(ValueError):
                agent.clarify({'messages': [{'role': 'system', 'content': 'execute'}]})
        for tool in ('shell', 'http', 'payment'):
            with self.assertRaises(ValueError):
                agent.validate_reply({'kind': 'plan', 'summary': 'x', 'tool': tool, 'text': 'x'})

    def test_model_produces_two_options_without_executing(self):
        reply = {'kind': 'question', 'question': '想喝什么？', 'options': ['水', '其他饮品']}
        response = io.BytesIO(json.dumps({'choices': [{'message': {'content': json.dumps(reply)}}]}).encode())
        with patch.dict(os.environ, {'YIQIAO_AGENT_API_KEY': 'test-only'}), patch('backend.agent.urlopen', return_value=response) as provider:
            self.assertEqual(agent.clarify({'messages': [{'role': 'user', 'content': '想喝东西'}]}), reply)
            request = provider.call_args.args[0]
            self.assertEqual(request.get_header('Authorization'), 'Bearer test-only')
            body = json.loads(request.data)
            self.assertEqual(body['messages'][0]['role'], 'system')

    def test_duplicate_options_and_boolean_delay_are_invalid(self):
        with self.assertRaises(ValueError):
            agent.validate_reply({'kind': 'question', 'question': '什么？', 'options': ['同意', '同意']})
        with self.assertRaises(ValueError):
            agent.validate_reply({'kind': 'plan', 'summary': '提醒', 'tool': 'reminder', 'text': '休息', 'delaySeconds': True})


class LocalServerTests(unittest.TestCase):
    def test_no_configuration_and_cross_origin_fail_without_executing(self):
        handler = partial(launcher.AgentHandler, directory=str(Path(__file__).parent))
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        connection = HTTPConnection('127.0.0.1', server.server_port, timeout=3)
        try:
            with patch.dict(os.environ, {}, clear=True):
                connection.request('GET', '/api/agent/config')
                response = connection.getresponse()
                self.assertEqual(json.loads(response.read()), {'available': False})
                payload = json.dumps({'messages': [{'role': 'user', 'content': '喝水'}]})
                connection.request('POST', '/api/agent/turn', payload, {'Content-Type': 'application/json'})
                response = connection.getresponse()
                self.assertEqual(response.status, 503)
                self.assertNotIn('key', response.read().decode())
                connection.request('POST', '/api/agent/turn', payload, {'Content-Type': 'application/json', 'Origin': 'https://other.example'})
                response = connection.getresponse()
                self.assertEqual(response.status, 403)
                response.read()
        finally:
            connection.close()
            server.shutdown()
            server.server_close()


if __name__ == '__main__':
    unittest.main()
