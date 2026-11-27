"""Text-only intent clarification gateway for Yiqiao."""

import json
import os
from urllib.request import Request, urlopen

SYSTEM = """你是意桥的需求澄清代理，面向所有人。接收用户原话及二选一历史。
不要根据输入方式推断疾病。每次只澄清一件事，给出且仅给出两个互斥且容易理解的选项。
开放需求不明确时先问大范围，再逐步缩小；不得擅自增加联系人、金额、时间或需求细节。
只输出 JSON，不要 Markdown。需要澄清时：
{"kind":"question","question":"问题","options":["选项一","选项二"]}
仅当用户的意图及必要参数明确时返回待确认计划（客户端还会另行确认，不能自动执行）：
{"kind":"plan","summary":"精确任务摘要","tool":"speak","text":"用户确认要说的原文"}
或 {"kind":"plan","summary":"页面内提醒摘要","tool":"reminder","text":"提醒内容","delaySeconds":60}
delaySeconds 必须为 1..86400 的整数，时间必须来自用户或已确认选项。
其他手机/外部任务用 tool=mobile；text 为准确任务说明，summary 明确待交给手机执行器。
当前没有手机执行器，禁止声称已执行。不得输出任意 URL、代码或自定义工具。
两项表达不全面时允许用户自由补充，不能把沉默或闭眼解释为需求。"""


def available():
    return bool(os.environ.get('YIQIAO_AGENT_API_KEY', '').strip())


def validate_reply(reply):
    def text(value, maximum):
        return isinstance(value, str) and bool(value.strip()) and len(value) <= maximum

    if not isinstance(reply, dict):
        raise ValueError('Invalid agent response')
    if reply.get('kind') == 'question':
        options = reply.get('options')
        if (text(reply.get('question'), 300) and isinstance(options, list)
                and len(options) == 2 and all(text(item, 100) for item in options)
                and options[0] != options[1]):
            return {'kind': 'question', 'question': reply['question'], 'options': options}
    if (reply.get('kind') == 'plan' and text(reply.get('summary'), 500)
            and text(reply.get('text'), 1000) and reply.get('tool') in {'speak', 'reminder', 'mobile'}):
        result = {key: reply[key] for key in ('kind', 'summary', 'tool', 'text')}
        if reply['tool'] == 'reminder':
            seconds = reply.get('delaySeconds')
            if type(seconds) is not int or not 1 <= seconds <= 86400:
                raise ValueError('Invalid reminder delay')
            result['delaySeconds'] = seconds
        return result
    raise ValueError('Invalid agent response')


def clarify(payload):
    if not available():
        raise RuntimeError('Agent is not configured')
    messages = payload.get('messages')
    if not isinstance(messages, list) or not 1 <= len(messages) <= 24:
        raise ValueError('Invalid conversation')
    clean = []
    for message in messages:
        if not isinstance(message, dict) or message.get('role') not in {'user', 'assistant'}:
            raise ValueError('Invalid conversation role')
        content = message.get('content')
        if not isinstance(content, str) or not 1 <= len(content) <= 2500:
            raise ValueError('Invalid message')
        clean.append({'role': message['role'], 'content': content})
    if sum(len(message['content']) for message in clean) > 16000:
        raise ValueError('Conversation too long')
    base = os.environ.get('YIQIAO_AGENT_BASE_URL', 'https://api.deepseek.com/v1').rstrip('/')
    data = json.dumps({
        'model': os.environ.get('YIQIAO_AGENT_MODEL', 'deepseek-chat'),
        'messages': [{'role': 'system', 'content': SYSTEM}, *clean],
        'response_format': {'type': 'json_object'}, 'temperature': 0.2,
    }).encode('utf-8')
    request = Request(base + '/chat/completions', data=data, headers={
        'Content-Type': 'application/json',
        'Authorization': 'Bearer ' + os.environ['YIQIAO_AGENT_API_KEY'],
    })
    with urlopen(request, timeout=20) as response:
        body = response.read(100_001)
    if len(body) > 100_000:
        raise ValueError('Response too large')
    decoded = json.loads(body)
    return validate_reply(json.loads(decoded['choices'][0]['message']['content']))
