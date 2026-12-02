import io
import json
import os
import unittest
import threading
from functools import partial
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from pathlib import Path
from backend import agent
from backend import server as launcher


MODEL_SETTINGS = {
    'YIQIAO_AGENT_API_KEY': 'test-only',
    'YIQIAO_AGENT_BASE_URL': 'https://provider.invalid/v1/',
    'YIQIAO_AGENT_MODEL': 'test-model',
}


class AgentGatewayTests(unittest.TestCase):
    def test_no_key_means_unavailable(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(agent.available())
            with self.assertRaises(RuntimeError):
                agent.clarify({'messages': [{'role': 'user', 'content': '喝水'}]})

    def test_all_provider_settings_are_required(self):
        for missing in MODEL_SETTINGS:
            with self.subTest(missing=missing), patch.dict(os.environ, MODEL_SETTINGS, clear=True):
                os.environ[missing] = ' '
                self.assertFalse(agent.available())
                with patch('backend.agent.urlopen') as provider:
                    with self.assertRaises(RuntimeError):
                        agent.clarify({'messages': [{'role': 'user', 'content': '喝水'}]})
                    provider.assert_not_called()
        for base in ('', 'provider.invalid/v1', 'file:///tmp/model', 'https://provider.invalid/?key=secret'):
            with self.subTest(base=base), patch.dict(os.environ, {**MODEL_SETTINGS, 'YIQIAO_AGENT_BASE_URL': base}, clear=True):
                self.assertFalse(agent.available())

    def test_untrusted_roles_and_tool_names_are_rejected(self):
        with patch.dict(os.environ, MODEL_SETTINGS, clear=True):
            with self.assertRaises(ValueError):
                agent.clarify({'messages': [{'role': 'system', 'content': 'execute'}]})
        for tool in ('shell', 'http', 'payment'):
            with self.assertRaises(ValueError):
                agent.validate_reply({'kind': 'plan', 'summary': 'x', 'tool': tool, 'text': 'x'})

    def test_model_produces_two_options_without_executing(self):
        reply = {'kind': 'question', 'question': '想喝什么？', 'options': ['水', '其他饮品']}
        response = io.BytesIO(json.dumps({'choices': [{'message': {'content': json.dumps(reply)}}]}).encode())
        with patch.dict(os.environ, MODEL_SETTINGS, clear=True), patch('backend.agent.urlopen', return_value=response) as provider:
            self.assertEqual(agent.clarify({'messages': [{'role': 'user', 'content': '想喝东西'}]}), reply)
            request = provider.call_args.args[0]
            self.assertEqual(request.get_header('Authorization'), 'Bearer test-only')
            self.assertEqual(request.full_url, 'https://provider.invalid/v1/chat/completions')
            body = json.loads(request.data)
            self.assertEqual(body['model'], 'test-model')
            self.assertEqual(body['messages'][0]['role'], 'system')

    def test_plan_correction_keeps_current_plan_in_model_context(self):
        current = {'kind': 'plan', 'summary': '替我说想喝水', 'tool': 'speak', 'text': '我想喝水'}
        reply = {'kind': 'question', 'question': '想修改什么？', 'options': ['说话内容', '表达方式']}
        response = io.BytesIO(json.dumps({'choices': [{'message': {'content': json.dumps(reply)}}]}).encode())
        with patch.dict(os.environ, MODEL_SETTINGS, clear=True), patch('backend.agent.urlopen', return_value=response) as provider:
            self.assertEqual(agent.clarify({
                'messages': [{'role': 'user', 'content': '不对，请重新澄清，不要执行。'}],
                'currentTurn': current,
            }), reply)
            messages = json.loads(provider.call_args.args[0].data)['messages']
            self.assertEqual(messages[-2]['role'], 'assistant')
            self.assertEqual(json.loads(messages[-2]['content']), current)
            self.assertEqual(messages[-1]['content'], '不对，请重新澄清，不要执行。')

    def test_invalid_current_turn_is_rejected_before_model_call(self):
        with patch.dict(os.environ, MODEL_SETTINGS, clear=True), patch('backend.agent.urlopen') as provider:
            with self.assertRaises(ValueError):
                agent.clarify({
                    'messages': [{'role': 'user', 'content': '都不是'}],
                    'currentTurn': {'kind': 'plan', 'summary': '执行', 'tool': 'shell', 'text': 'x'},
                })
            provider.assert_not_called()

    def test_duplicate_options_and_boolean_delay_are_invalid(self):
        with self.assertRaises(ValueError):
            agent.validate_reply({'kind': 'question', 'question': '什么？', 'options': ['同意', '同意']})
        with self.assertRaises(ValueError):
            agent.validate_reply({'kind': 'plan', 'summary': '提醒', 'tool': 'reminder', 'text': '休息', 'delaySeconds': True})

    def test_provider_errors_use_safe_codes_without_provider_bodies(self):
        for failure, code in (
            (HTTPError('https://provider.invalid', 401, 'secret provider body', {}, io.BytesIO(b'secret')), 'agent_auth_failed'),
            (HTTPError('https://provider.invalid', 429, 'secret provider body', {}, io.BytesIO(b'secret')), 'agent_rate_limited'),
            (TimeoutError('secret'), 'agent_timeout'),
            (URLError('secret'), 'agent_network_error'),
        ):
            with self.subTest(code=code), patch.dict(os.environ, MODEL_SETTINGS, clear=True), patch('backend.agent.urlopen', side_effect=failure):
                with self.assertRaises(agent.AgentError) as raised:
                    agent.clarify({'messages': [{'role': 'user', 'content': '喝水'}]})
                self.assertEqual(raised.exception.code, code)
                self.assertNotIn('secret', str(raised.exception))

    def test_malformed_or_truncated_model_output_cannot_become_a_plan(self):
        for body, code in (
            (b'not-json', 'invalid_agent_response'),
            (b'{"choices":[]}', 'invalid_agent_response'),
            (b'{"choices":[{"message":{"content":null}}]}', 'invalid_agent_response'),
            (b'{"choices":[{"finish_reason":"length"}]}', 'agent_response_truncated'),
            (json.dumps({'choices': [{'message': {'content': '{"kind":"plan","tool":"shell"}'}}]}).encode(), 'invalid_agent_response'),
        ):
            with self.subTest(code=code), patch.dict(os.environ, MODEL_SETTINGS, clear=True), patch('backend.agent.urlopen', return_value=io.BytesIO(body)):
                with self.assertRaises(agent.AgentError) as raised:
                    agent.clarify({'messages': [{'role': 'user', 'content': '喝水'}]})
                self.assertEqual(raised.exception.code, code)


class LocalServerTests(unittest.TestCase):
    def test_configured_agent_returns_question_and_plan_over_http(self):
        handler = partial(launcher.AgentHandler, directory=str(Path(__file__).parent))
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        connection = HTTPConnection('127.0.0.1', server.server_port, timeout=3)
        question = {'kind': 'question', 'question': '想喝什么？', 'options': ['水', '其他饮品']}
        plan = {'kind': 'plan', 'summary': '向身边的人表达想喝水', 'tool': 'speak', 'text': '我想喝水'}
        try:
            with patch.dict(os.environ, MODEL_SETTINGS, clear=True), patch('backend.agent.call_model', side_effect=[question, plan]) as model:
                connection.request('GET', '/api/agent/config')
                response = connection.getresponse()
                self.assertEqual(json.loads(response.read()), {'available': True})
                for payload, expected in (
                    ({'messages': [{'role': 'user', 'content': '我想喝点东西'}]}, question),
                    ({'messages': [{'role': 'user', 'content': '水'}], 'currentTurn': question}, plan),
                ):
                    connection.request('POST', '/api/agent/turn', json.dumps(payload), {'Content-Type': 'application/json'})
                    response = connection.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(json.loads(response.read()), expected)
                self.assertEqual(json.loads(model.call_args.args[0][-2]['content']), question)
                with patch('backend.agent.clarify', side_effect=agent.AgentError('agent_rate_limited', 429)):
                    connection.request('POST', '/api/agent/turn', json.dumps(payload), {'Content-Type': 'application/json'})
                    response = connection.getresponse()
                    self.assertEqual(response.status, 429)
                    self.assertEqual(json.loads(response.read()), {'error': 'agent_rate_limited'})
        finally:
            connection.close()
            server.shutdown()
            server.server_close()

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
