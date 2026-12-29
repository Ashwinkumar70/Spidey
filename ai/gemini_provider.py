"""Google Gemini cloud provider using the official google-genai SDK with client reuse."""

import os
import re
import time
from typing import Callable, Dict, Iterator, List, Optional, Union

from .env_loader import clean_env_value

DEFAULT_GEMINI_MODEL = os.getenv('GEMINI_MODEL', 'gemini-3.5-flash-lite')


def _redact_key(msg: str) -> str:
    msg = re.sub(r'\b(?:AIza[0-9A-Za-z_-]{10,}|AQ\.[A-Za-z0-9_-]{10,})', '[REDACTED_KEY]', msg)
    msg = re.sub(r'key=[A-Za-z0-9._-]+', 'key=[REDACTED]', msg, flags=re.I)
    return msg


def _extract_error_details(exc: Exception) -> Dict[str, object]:
    raw_msg = _redact_key(str(exc))
    low = raw_msg.lower()
    http_status = getattr(exc, 'code', None) or getattr(exc, 'status_code', None)
    if not isinstance(http_status, int):
        m = re.search(r'\b(400|401|403|404|429|500|502|503|504)\b', raw_msg)
        http_status = int(m.group(1)) if m else 0
    google_code = str(getattr(exc, 'status', '') or '')
    if not google_code:
        for code in ('UNAUTHENTICATED', 'PERMISSION_DENIED', 'RESOURCE_EXHAUSTED', 'INVALID_ARGUMENT', 'NOT_FOUND'):
            if code.lower() in low:
                google_code = code
                break
    return {
        'http_status': http_status,
        'google_error_code': google_code,
        'reason': raw_msg[:220],
    }


class GeminiError(RuntimeError):
    """Raised when Gemini request fails or credentials/model are unavailable."""

    def __init__(
        self,
        message: str,
        status_code: str = 'Service unavailable',
        retryable: bool = False,
        http_status: int = 0,
        google_error_code: str = '',
    ):
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable
        self.http_status = http_status
        self.google_error_code = google_error_code


def _classify_gemini_exception(exc: Exception) -> GeminiError:
    info = _extract_error_details(exc)
    http_status = int(info['http_status'] or 0)
    gcode = str(info['google_error_code'] or '')
    low = str(info['reason']).lower()

    if http_status == 401 or gcode == 'UNAUTHENTICATED' or 'unauthenticated' in low:
        return GeminiError(
            'Gemini authentication failed (401). Check GEMINI_API_KEY.',
            'Authentication failed',
            retryable=False,
            http_status=401,
            google_error_code=gcode or 'UNAUTHENTICATED',
        )
    if http_status == 403 or gcode == 'PERMISSION_DENIED' or 'permission_denied' in low or 'permission' in low:
        return GeminiError(
            'Gemini API permission denied or key restricted (403).',
            'Permission denied',
            retryable=False,
            http_status=403,
            google_error_code=gcode or 'PERMISSION_DENIED',
        )
    if http_status == 429 or gcode == 'RESOURCE_EXHAUSTED' or 'quota' in low or 'rate' in low:
        return GeminiError(
            'Gemini quota exceeded or rate limited (429).',
            'Quota exceeded',
            retryable=False,
            http_status=429,
            google_error_code=gcode or 'RESOURCE_EXHAUSTED',
        )
    if http_status == 400 or gcode == 'INVALID_ARGUMENT':
        if 'api_key_invalid' in low or ('api key' in low and 'invalid' in low):
            return GeminiError(
                'Gemini API key is invalid (400). Check GEMINI_API_KEY.',
                'Authentication failed',
                retryable=False,
                http_status=400,
                google_error_code='API_KEY_INVALID',
            )
        return GeminiError(
            'Gemini rejected the request or model parameters (400).',
            'Bad request',
            retryable=False,
            http_status=400,
            google_error_code=gcode or 'INVALID_ARGUMENT',
        )
    if http_status == 404 or gcode == 'NOT_FOUND' or 'not_found' in low or 'no longer available' in low:
        return GeminiError(
            'Configured Gemini model is unavailable (404).',
            'Model unavailable',
            retryable=False,
            http_status=404,
            google_error_code=gcode or 'NOT_FOUND',
        )
    is_transient = http_status in (500, 502, 503, 504) or any(tok in low for tok in ('timeout', 'timed out', 'connection', 'reset'))
    return GeminiError(
        'Gemini service is unavailable. Check your connection and try again.',
        'Service unavailable',
        retryable=is_transient,
        http_status=http_status,
        google_error_code=gcode,
    )


class GeminiProvider:
    name = 'Gemini'

    def __init__(self, api_key: Optional[str] = None, default_model: str = DEFAULT_GEMINI_MODEL):
        raw_key = api_key if api_key is not None else os.getenv('GEMINI_API_KEY', '')
        self.api_key = clean_env_value(raw_key)
        self.default_model = clean_env_value(default_model) or 'gemini-3.5-flash-lite'
        self._client = None
        self._client_key: str = ''

    def is_configured(self) -> bool:
        return bool(clean_env_value(self.api_key))

    def _get_client(self):
        key = clean_env_value(self.api_key)
        if not key:
            raise GeminiError('Gemini API key is not configured.', 'Authentication failed', retryable=False, http_status=401)
        if self._client is not None and self._client_key == key:
            return self._client
        try:
            from google import genai
        except ImportError as exc:
            raise GeminiError('google-genai SDK is not installed.', 'Service unavailable', retryable=False) from exc
        self._client = genai.Client(api_key=key)
        self._client_key = key
        return self._client

    def diagnose_auth(self, model: Optional[str] = None) -> Dict[str, object]:
        """Safe authentication diagnostic reporting HTTP status and Google error code without secrets."""
        target = model or self.default_model
        if not self.is_configured():
            return {
                'ok': False,
                'status': 'Authentication failed',
                'http_status': 401,
                'google_error_code': 'MISSING_API_KEY',
                'reason': 'GEMINI_API_KEY is missing or empty.',
                'model': target,
            }
        try:
            from google.genai import types
            client = self._get_client()
            resp = client.models.generate_content(
                model=target,
                contents='Reply with OK.',
                config=self._make_config(types, None, 16, detail=False, thinking_level='MINIMAL'),
            )
            if getattr(resp, 'text', None):
                return {'ok': True, 'status': 'Connected', 'http_status': 200, 'google_error_code': '', 'reason': '', 'model': target}
            return {'ok': False, 'status': 'Service unavailable', 'http_status': 502, 'google_error_code': 'EMPTY_RESPONSE', 'reason': 'Empty response.', 'model': target}
        except Exception as exc:
            details = _extract_error_details(exc)
            err = _classify_gemini_exception(exc)
            return {
                'ok': False,
                'status': err.status_code,
                'http_status': err.http_status or details['http_status'],
                'google_error_code': err.google_error_code or details['google_error_code'],
                'reason': details['reason'],
                'model': target,
            }

    def _build_contents(self, query: Union[str, List[Dict[str, str]]]):
        if isinstance(query, str):
            return query
        from google.genai import types
        contents = []
        for item in query:
            role = 'model' if item.get('role') == 'assistant' else 'user'
            text = (item.get('content') or item.get('text') or '').strip()
            if text:
                contents.append(types.Content(role=role, parts=[types.Part.from_text(text=text)]))
        return contents or ''

    def list_models(self) -> List[str]:
        if not self.is_configured():
            return []
        try:
            client = self._get_client()
            names = []
            for m in client.models.list():
                name = getattr(m, 'name', '') or ''
                if 'gemini' in name.lower() and 'image' not in name.lower():
                    names.append(name.replace('models/', ''))
            return names[:20]
        except Exception:
            return []

    def _make_config(
        self,
        types,
        instructions: Optional[str],
        max_tokens: int,
        detail: bool,
        thinking_level: Optional[str] = None,
    ):
        kwargs = {
            'max_output_tokens': max_tokens,
            'temperature': 0.4 if detail else 0.35,
        }
        if instructions:
            kwargs['system_instruction'] = instructions
        level = thinking_level or ('MEDIUM' if detail else 'MINIMAL')
        if hasattr(types, 'ThinkingConfig'):
            kwargs['thinking_config'] = types.ThinkingConfig(thinking_level=level)
        return types.GenerateContentConfig(**kwargs)

    def test_connection(self, model: Optional[str] = None) -> Dict[str, object]:
        target = model or self.default_model
        if not self.is_configured():
            return {'ok': False, 'status': 'Authentication failed', 'model': target, 'error': 'GEMINI_API_KEY is not set.'}
        try:
            from google.genai import types
            client = self._get_client()
            resp = client.models.generate_content(
                model=target,
                contents='Reply with OK.',
                config=self._make_config(types, None, 32, detail=False, thinking_level='MINIMAL'),
            )
            if getattr(resp, 'text', None):
                return {'ok': True, 'status': 'Connected', 'model': target}
            return {'ok': False, 'status': 'Service unavailable', 'model': target, 'error': 'Empty response from Gemini.'}
        except Exception as exc:
            err = _classify_gemini_exception(exc)
            return {'ok': False, 'status': err.status_code, 'model': target, 'error': str(err)}

    def chat(
        self,
        query: Union[str, List[Dict[str, str]]],
        instructions: str,
        model: Optional[str] = None,
        detail: bool = False,
        max_output_tokens: Optional[int] = None,
        thinking_level: Optional[str] = None,
    ) -> str:
        target = model or self.default_model
        from google.genai import types
        client = self._get_client()
        cfg = self._make_config(
            types,
            instructions,
            max_output_tokens if max_output_tokens is not None else (2500 if detail else 450),
            detail=detail,
            thinking_level=thinking_level,
        )
        for attempt in range(2):
            try:
                resp = client.models.generate_content(
                    model=target,
                    contents=self._build_contents(query),
                    config=cfg,
                )
                return (getattr(resp, 'text', None) or '').strip() or 'No text returned.'
            except GeminiError:
                raise
            except Exception as exc:
                err = _classify_gemini_exception(exc)
                if err.retryable and attempt == 0:
                    time.sleep(0.4)
                    continue
                raise err from exc

    def stream_chat(
        self,
        query: Union[str, List[Dict[str, str]]],
        instructions: str,
        model: Optional[str] = None,
        detail: bool = False,
        is_cancelled: Optional[Callable[[], bool]] = None,
        max_output_tokens: Optional[int] = None,
        thinking_level: Optional[str] = None,
    ) -> Iterator[str]:
        target = model or self.default_model
        from google.genai import types
        client = self._get_client()
        cfg = self._make_config(
            types,
            instructions,
            max_output_tokens if max_output_tokens is not None else (2500 if detail else 450),
            detail=detail,
            thinking_level=thinking_level,
        )
        for attempt in range(2):
            yielded = False
            try:
                for chunk in client.models.generate_content_stream(
                    model=target,
                    contents=self._build_contents(query),
                    config=cfg,
                ):
                    if is_cancelled and is_cancelled():
                        return
                    text = getattr(chunk, 'text', None)
                    if text:
                        yielded = True
                        yield text
                return
            except GeminiError:
                raise
            except Exception as exc:
                err = _classify_gemini_exception(exc)
                if err.retryable and not yielded and attempt == 0:
                    time.sleep(0.4)
                    continue
                raise err from exc
