"""Local Ollama AI provider communicating strictly via http://127.0.0.1:11434."""

import json
import os
import urllib.error
import urllib.request
from typing import Callable, Dict, Iterator, List, Optional

OLLAMA_BASE = 'http://127.0.0.1:11434'
DEFAULT_OLLAMA_MODEL = os.getenv('OLLAMA_MODEL', 'qwen3:4b')


class OllamaError(RuntimeError):
    """Raised when Ollama is unreachable or returns an invalid response."""


class OllamaProvider:
    name = 'Ollama'

    def __init__(self, base_url: str = OLLAMA_BASE, default_model: str = DEFAULT_OLLAMA_MODEL):
        self.base_url = base_url.rstrip('/')
        self.default_model = default_model

    def _opener(self):
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def check_health(self, model: Optional[str] = None) -> Dict[str, object]:
        target_model = model or self.default_model
        try:
            req = urllib.request.Request(f'{self.base_url}/api/tags', method='GET')
            with self._opener().open(req, timeout=2.0) as resp:
                data = json.load(resp)
            models = [m.get('name', '') for m in data.get('models', []) if m.get('name')]
            has_model = any(m == target_model or m.split(':')[0] == target_model.split(':')[0] and m == target_model for m in models)
            return {
                'connected': True,
                'models': models,
                'has_model': target_model in models,
                'model': target_model if target_model in models else (models[0] if models else target_model),
            }
        except (OSError, ValueError, urllib.error.URLError):
            return {'connected': False, 'models': [], 'has_model': False, 'model': target_model}

    def test_connection(self, model: Optional[str] = None) -> Dict[str, object]:
        """Verify local Ollama service, model availability, and a small generation request."""
        target = model or self.default_model
        health = self.check_health(target)
        if not health['connected']:
            return {'ok': False, 'status': 'Service unavailable', 'model': target, 'error': 'Ollama service is not running on 127.0.0.1:11434.'}
        if target not in health['models']:
            return {'ok': False, 'status': 'Model unavailable', 'model': target, 'error': f'Model {target} is not installed in Ollama.'}
        try:
            payload = self._build_payload(
                [{'role': 'user', 'content': 'Reply with OK.'}],
                target, detail=False, stream=False, num_ctx=512, num_predict=16,
            )
            req = urllib.request.Request(
                f'{self.base_url}/api/chat',
                data=payload,
                headers={'Content-Type': 'application/json'},
                method='POST',
            )
            with self._opener().open(req, timeout=45) as resp:
                data = json.load(resp)
            msg = data.get('message') or {}
            if (msg.get('content') or msg.get('thinking') or '').strip():
                return {'ok': True, 'status': 'Connected', 'model': target}
            return {'ok': False, 'status': 'Service unavailable', 'model': target, 'error': 'Empty response from Ollama.'}
        except (OSError, ValueError, urllib.error.URLError):
            return {'ok': False, 'status': 'Service unavailable', 'model': target, 'error': 'Ollama generation check failed.'}

    def _build_payload(
        self,
        messages: List[Dict[str, str]],
        model: Optional[str],
        detail: bool,
        stream: bool,
        num_ctx: Optional[int] = None,
        num_predict: Optional[int] = None,
    ) -> bytes:
        # Qwen3 needs its separate thinking channel to keep reasoning out of visible text.
        # Other models may reject the optional thinking flag.
        target = model or self.default_model
        body = {
            'model': target,
            'messages': messages,
            'stream': stream,
            'keep_alive': '5m',
            'options': {
                'num_ctx': num_ctx if num_ctx is not None else (4096 if detail else 2048),
                'num_predict': num_predict if num_predict is not None else (1400 if detail else 512),
                'temperature': 0.4 if detail else 0.35,
            },
        }
        if target.split(':', 1)[0].lower() == 'qwen3':
            body['think'] = True
        return json.dumps(body).encode('utf-8')

    def stream_chat(
        self,
        messages: List[Dict[str, str]],
        model: Optional[str] = None,
        detail: bool = False,
        is_cancelled: Optional[Callable[[], bool]] = None,
        num_ctx: Optional[int] = None,
        num_predict: Optional[int] = None,
    ) -> Iterator[str]:
        payload = self._build_payload(messages, model, detail, stream=True, num_ctx=num_ctx, num_predict=num_predict)
        req = urllib.request.Request(
            f'{self.base_url}/api/chat',
            data=payload,
            headers={'Content-Type': 'application/json'},
            method='POST',
        )
        try:
            with self._opener().open(req, timeout=120) as resp:
                for raw_line in resp:
                    if is_cancelled and is_cancelled():
                        break
                    line = raw_line.decode('utf-8', errors='replace').strip()
                    if not line:
                        continue
                    try:
                        chunk = json.loads(line)
                    except ValueError:
                        continue
                    if chunk.get('error'):
                        raise OllamaError(str(chunk['error']))
                    msg = chunk.get('message') or {}
                    token = msg.get('content') or ''
                    if token:
                        yield token
                    if chunk.get('done'):
                        break
        except urllib.error.HTTPError as exc:
            raise OllamaError(f'Ollama HTTP {exc.code}: check that model "{model or self.default_model}" is installed.') from exc
        except (OSError, urllib.error.URLError) as exc:
            raise OllamaError('Ollama local service is unavailable on 127.0.0.1:11434.') from exc

    def chat(
        self,
        messages: List[Dict[str, str]],
        model: Optional[str] = None,
        detail: bool = False,
        num_ctx: Optional[int] = None,
        num_predict: Optional[int] = None,
    ) -> str:
        return ''.join(self.stream_chat(messages, model=model, detail=detail, num_ctx=num_ctx, num_predict=num_predict))
