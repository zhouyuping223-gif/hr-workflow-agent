import json
from urllib.request import Request, urlopen


def chat_json(model, instruction, text, schema):
    request = Request('http://127.0.0.1:11434/api/chat', data=json.dumps({
        'model': model,
        'messages': [
            {'role': 'system', 'content': instruction},
            {'role': 'user', 'content': text},
        ],
        'stream': False,
        'format': schema,
        'options': {'temperature': 0},
    }).encode(), headers={'Content-Type': 'application/json'})
    try:
        with urlopen(request, timeout=25) as response:
            payload = json.loads(json.load(response)['message']['content'])
        if not isinstance(payload, dict):
            raise ValueError('expected a JSON object')
        return payload
    except (OSError, AttributeError, KeyError, TypeError, ValueError) as error:
        raise RuntimeError('本机模型暂不可用或输出无效。请检查 Ollama 和模型名称后重试。') from error
