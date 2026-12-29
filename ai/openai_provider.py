"""Cloud OpenAI provider using the Responses API with SSE streaming."""

import json
import os
import urllib.error
import urllib.request
from typing import Callable, Dict, Iterator, List, Optional, Union

DEFAULT_OPENAI_MODEL = os.getenv('OPENAI_MODEL', 'gpt-6.1-terra')


class OpenAIError(RuntimeError):
    """Raised when OpenAI request fails or no API key is configured."""


class OpenAIProvider:
    name = 'OpenAI'

    def __init__(self, api_key: Optional[str] = None, default_model: str = DEFAULT_OPENAI_MODEL):
        self.api_key = api_key if api_key is not None else os.getenv('OPENAI_API_KEY', '')
        self.default_model = default_model

    def is_configured(self) -> bool:
        return bool(self.api_key and self.api_key.strip())

    def verify_model(self, model: Optional[str] = None) -> Dict[str, object]:
        """Verify that the configured model is accessible for the current API key."""
        target = model or self.default_model
        if not self.is_configured():
            return {'ok': False, 'model': target, 'error': 'OpenAI API key is not configured.'}
        req = urllib.request.Request(
            f'https://api.openai.com/v1/models/{target}',
            headers={'Authorization': f'Bearer {self.api_key.strip()}'},
            method='GET',
        )
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.load(resp)
            return {'ok': True, 'model': data.get('id', target)}
        except urllib.error.HTTPError as exc:
            return {'ok': False, 'model': target, 'error': f'Model check failed (HTTP {exc.code}).'}
        except (OSError, ValueError) as exc:
            return {'ok': False, 'model': target, 'error': 'Could not reach OpenAI to verify model.'}

    def test_connection(self, model: Optional[str] = None) -> Dict[str, object]:
        """Verify API key validity, model access, and a small live generation request."""
        target = model or self.default_model
        if not self.is_configured():
            return {'ok': False, 'status': 'Authentication failed', 'model': target, 'error': 'OPENAI_API_KEY is not set.'}
        payload = self._build_body('Reply with OK.', 'Reply with OK only.', target, detail=False, stream=False, max_output_tokens=16)
        req = urllib.request.Request(
            'https://api.openai.com/v1/responses',
            data=payload,
            headers={
                'Authorization': f'Bearer {self.api_key.strip()}',
                'Content-Type': 'application/json',
            },
            method='POST',
        )
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                data = json.load(resp)
            if self._extract_output_text(data):
                return {'ok': True, 'status': 'Connected', 'model': target}
            return {'ok': False, 'status': 'Service unavailable', 'model': target, 'error': 'Empty response from OpenAI.'}
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                return {'ok': False, 'status': 'Authentication failed', 'model': target, 'error': f'HTTP {exc.code}'}
            if exc.code == 429:
                return {'ok': False, 'status': 'Quota exceeded', 'model': target, 'error': 'Rate limit or quota exceeded (HTTP 429).'}
            if exc.code == 404:
                return {'ok': False, 'status': 'Model unavailable', 'model': target, 'error': f'Model {target} not found (HTTP 404).'}
            return {'ok': False, 'status': 'Service unavailable', 'model': target, 'error': f'HTTP {exc.code}'}
        except (OSError, ValueError):
            return {'ok': False, 'status': 'Service unavailable', 'model': target, 'error': 'Could not reach OpenAI.'}

    def _build_body(
        self,
        input_items: Union[str, List[Dict[str, str]]],
        instructions: str,
        model: Optional[str],
        detail: bool,
        stream: bool,
        max_output_tokens: Optional[int] = None,
    ) -> bytes:
        body = {
            'model': model or self.default_model,
            'input': input_items,
            'instructions': instructions,
            'store': False,
            'max_output_tokens': max_output_tokens if max_output_tokens is not None else (2500 if detail else 450),
        }
        if stream:
            body['stream'] = True
        return json.dumps(body).encode('utf-8')

    def _extract_output_text(self, data: Dict[str, object]) -> str:
        texts = []
        for item in data.get('output', []):
            if not isinstance(item, dict):
                continue
            item_type = item.get('type', 'message')
            if item_type != 'message':
                continue
            for part in item.get('content', []):
                if isinstance(part, dict) and part.get('type') == 'output_text' and part.get('text'):
                    texts.append(part['text'])
        return '\n'.join(texts)

    def chat(
        self,
        query: Union[str, List[Dict[str, str]]],
        instructions: str,
        model: Optional[str] = None,
        detail: bool = False,
        max_output_tokens: Optional[int] = None,
    ) -> str:
        if not self.is_configured():
            raise OpenAIError('OpenAI API key is not configured.')
        payload = self._build_body(query, instructions, model, detail, stream=False, max_output_tokens=max_output_tokens)
        req = urllib.request.Request(
            'https://api.openai.com/v1/responses',
            data=payload,
            headers={
                'Authorization': f'Bearer {self.api_key.strip()}',
                'Content-Type': 'application/json',
            },
            method='POST',
        )
        try:
            with urllib.request.urlopen(req, timeout=45) as response:
                data = json.load(response)
            result = self._extract_output_text(data)
            suffix = ' [Incomplete]' if data.get('status') == 'incomplete' else ''
            return (result or 'No text returned. Try a shorter question.') + suffix
        except urllib.error.HTTPError as exc:
            raise OpenAIError(f'API error {exc.code}. Check your key, billing, rate limits and model access.') from exc
        except (OSError, ValueError, KeyError) as exc:
            raise OpenAIError('Could not read the API response. Check your connection and try again.') from exc

    def stream_chat(
        self,
        query: Union[str, List[Dict[str, str]]],
        instructions: str,
        model: Optional[str] = None,
        detail: bool = False,
        is_cancelled: Optional[Callable[[], bool]] = None,
        max_output_tokens: Optional[int] = None,
    ) -> Iterator[str]:
        if not self.is_configured():
            raise OpenAIError('OpenAI API key is not configured.')
        payload = self._build_body(query, instructions, model, detail, stream=True, max_output_tokens=max_output_tokens)
        req = urllib.request.Request(
            'https://api.openai.com/v1/responses',
            data=payload,
            headers={
                'Authorization': f'Bearer {self.api_key.strip()}',
                'Content-Type': 'application/json',
                'Accept': 'text/event-stream',
            },
            method='POST',
        )
        yielded_any = False
        event_name = ''
        data_lines: List[str] = []

        def _process_event(evt_type: str, raw_data: str) -> Optional[Dict[str, object]]:
            if not raw_data or raw_data == '[DONE]':
                return {'done': True}
            try:
                parsed = json.loads(raw_data)
            except ValueError:
                return None
            if not isinstance(parsed, dict):
                return None
            kind = parsed.get('type') or evt_type

            # Explicitly ignore reasoning, summary, and non-user-facing metadata events
            if kind and ('reasoning' in kind or kind.startswith('response.content_part') or kind.startswith('response.output_item')):
                return None

            if kind == 'response.output_text.delta':
                delta = parsed.get('delta') or ''
                if delta:
                    return {'delta': delta}
            elif kind == 'response.incomplete':
                return {'incomplete': True}
            elif kind in ('response.failed', 'error'):
                err = parsed.get('error') or (parsed.get('response') or {}).get('error') or {}
                msg = err.get('message') if isinstance(err, dict) else str(err)
                raise OpenAIError(msg or 'OpenAI response failed.')
            elif kind == 'response.completed':
                resp_obj = parsed.get('response') or {}
                fallback = self._extract_output_text(resp_obj) if isinstance(resp_obj, dict) else ''
                return {'completed': True, 'fallback': fallback}
            return None

        try:
            with urllib.request.urlopen(req, timeout=60) as response:
                for raw_line in response:
                    if is_cancelled and is_cancelled():
                        return
                    line = raw_line.decode('utf-8', errors='replace').rstrip('\r\n')
                    if line == '':
                        if data_lines:
                            outcome = _process_event(event_name, '\n'.join(data_lines))
                            event_name = ''
                            data_lines = []
                            if outcome:
                                if outcome.get('delta'):
                                    yielded_any = True
                                    yield str(outcome['delta'])
                                elif outcome.get('incomplete'):
                                    yield ' [Incomplete]'
                                    return
                                elif outcome.get('completed'):
                                    if not yielded_any and outcome.get('fallback'):
                                        yielded_any = True
                                        yield str(outcome['fallback'])
                                    return
                                elif outcome.get('done'):
                                    return
                        continue
                    if line.startswith(':'):
                        continue
                    if line.startswith('event:'):
                        event_name = line[6:].strip()
                    elif line.startswith('data:'):
                        data_lines.append(line[5:].strip())

                if data_lines and not (is_cancelled and is_cancelled()):
                    outcome = _process_event(event_name, '\n'.join(data_lines))
                    if outcome and outcome.get('delta'):
                        yielded_any = True
                        yield str(outcome['delta'])
                    elif outcome and outcome.get('completed') and not yielded_any and outcome.get('fallback'):
                        yield str(outcome['fallback'])
        except OpenAIError:
            raise
        except urllib.error.HTTPError as exc:
            raise OpenAIError(f'API error {exc.code}. Check your key, billing, rate limits and model access.') from exc
        except (OSError, ValueError, KeyError) as exc:
            raise OpenAIError('Could not read the API stream. Check your connection and try again.') from exc
