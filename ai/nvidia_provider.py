"""NVIDIA hosted Nemotron via the OpenAI-compatible streaming endpoint."""
import json
import os
import httpx

DEFAULT_MODEL = 'nvidia/nemotron-3-nano-omni-30b-a3b-reasoning'
URL = 'https://integrate.api.nvidia.com/v1/chat/completions'


class NvidiaError(RuntimeError):
    pass


class NvidiaProvider:
    def __init__(self, api_key=None, default_model=None):
        self.api_key = (os.getenv('NVIDIA_API_KEY', '') if api_key is None else api_key).strip()
        self.default_model = default_model or os.getenv('NVIDIA_MODEL') or DEFAULT_MODEL

    def is_configured(self):
        return bool(self.api_key)

    def stream_chat(self, query, instructions, model=None, detail=False, is_cancelled=None,
                    max_output_tokens=None):
        if not self.is_configured():
            raise NvidiaError('NVIDIA_API_KEY is missing.')
        turns = [{'role':'user','content':query}] if isinstance(query, str) else query
        budget = 1024 if detail else 256
        payload = {
            'model': model or self.default_model,
            'messages': [{'role':'system','content':instructions}, *turns],
            'stream': True, 'temperature': 0.2,
            'reasoning_budget': budget,
            'max_tokens': budget + (max_output_tokens or 700),
        }
        headers = {'Authorization':'Bearer ' + self.api_key, 'Accept':'text/event-stream'}
        try:
            with httpx.stream('POST', URL, json=payload, headers=headers,
                              timeout=httpx.Timeout(30, connect=6), follow_redirects=False) as response:
                if response.status_code != 200:
                    raise NvidiaError(f'NVIDIA returned HTTP {response.status_code}.')
                visible = False
                for line in response.iter_lines():
                    if is_cancelled and is_cancelled():
                        return
                    if not line.startswith('data:'):
                        continue
                    data = line[5:].strip()
                    if data == '[DONE]':
                        break
                    event = json.loads(data)
                    if event.get('error'):
                        raise NvidiaError('NVIDIA stream failed.')
                    for choice in event.get('choices', []):
                        text = (choice.get('delta') or {}).get('content')
                        if isinstance(text, str) and text:
                            visible = visible or bool(text.strip())
                            yield text
                if not visible:
                    raise NvidiaError('NVIDIA returned no answer.')
        except (httpx.HTTPError, ValueError, AttributeError, TypeError):
            raise NvidiaError('NVIDIA connection or response error.') from None

    def chat(self, **options):
        from .output_filter import filter_text
        return filter_text(''.join(self.stream_chat(**options)))

    def test_connection(self, model=None):
        target = model or self.default_model
        try:
            self.chat(query='Reply with OK.', instructions='Be concise.', model=target, max_output_tokens=32)
            return {'ok': True, 'model': target, 'status': 'Connected'}
        except NvidiaError as exc:
            return {'ok':False, 'model':target, 'status':'Unavailable', 'error':str(exc)}
