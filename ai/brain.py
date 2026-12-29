"""Core SPIDEY AI Brain orchestrating routing, live web research, metrics, and LLM inference."""

from datetime import datetime
import logging
import re
import time
import threading
from typing import Callable, Dict, Iterator, List, Optional

from .gemini_provider import GeminiError
from .metrics import MetricsStore, RequestMetrics
from .ollama_provider import OllamaError
from .openai_provider import OpenAIError
from .output_filter import ReasoningOutputFilter, filter_text
from .personalization import PersonalizationStore
from .provider_manager import ProviderManager
from .router import classify_question, route_config
from .system_prompt import build_system_prompt
from .web_search import format_search_context, needs_web_search, search_web

logger = logging.getLogger('spidey.ai')

DEFAULT_HISTORY_LIMIT = 6
FRIENDLY_UNAVAILABLE = "OpenAI Cloud is unavailable. Check your API key or connection and try again."

DETAIL_REQUEST_PATTERNS = (
    re.compile(r'\b(explain\s+in\s+detail|in\s+detail|elaborate|complete\s+explanation|step\s+by\s+step|tell\s+me\s+more)\b', re.I),
    re.compile(r'(விளக்கமாக|விரிவாக)'),
)


def _redact_secrets(msg: str) -> str:
    msg = re.sub(r'Bearer\s+[A-Za-z0-9._-]+', 'Bearer [REDACTED]', msg)
    msg = re.sub(r'sk-[A-Za-z0-9_-]{8,}', '[REDACTED_KEY]', msg)
    return msg


def wants_detailed_answer(q: str, detail: bool) -> bool:
    if detail:
        return True
    return any(p.search(q or '') for p in DETAIL_REQUEST_PATTERNS)


class SpideyBrain:
    def __init__(
        self,
        manager: Optional[ProviderManager] = None,
        history_limit: int = DEFAULT_HISTORY_LIMIT,
        search_fn: Optional[Callable[[str], object]] = None,
        personalization: Optional[PersonalizationStore] = None,
    ):
        self.manager = manager or ProviderManager()
        self.history_limit = history_limit
        self.search_fn = search_fn or search_web
        self.personalization = personalization or PersonalizationStore()
        self.metrics = MetricsStore()
        self._request = threading.local()

    @property
    def last_provider(self):
        return getattr(self._request, 'provider', '')

    @last_provider.setter
    def last_provider(self, value):
        self._request.provider = value

    @property
    def last_model(self):
        return getattr(self._request, 'model', '')

    @last_model.setter
    def last_model(self, value):
        self._request.model = value

    def _deterministic_device_command(self, q: str, lang: str) -> Optional[str]:
        tamil = lang == 'ta'
        command = q.lower().strip(' .?!')
        if command in ('time', 'what time is it', 'மணி என்ன', 'இப்போ மணி என்ன'):
            return ('இப்போது ' if tamil else 'Local time is ') + datetime.now().strftime('%I:%M %p')
        return None

    def _prepare_history(
        self,
        history: Optional[List[Dict[str, str]]] = None,
        limit: int = 4,
        max_chars: int = 700,
    ) -> List[Dict[str, str]]:
        """Normalize recent conversation turns according to route budget."""
        if not history:
            return []
        effective_limit = min(limit, self.history_limit)
        turns: List[Dict[str, str]] = []
        for item in history[-effective_limit:]:
            if not isinstance(item, dict):
                continue
            role = item.get('role')
            content = item.get('text') or item.get('content')
            if not isinstance(content, str):
                continue
            content = content.strip()
            if role in ('user', 'assistant') and content:
                if len(content) > max_chars:
                    content = content[:max_chars] + '...'
                turns.append({'role': role, 'content': content})
        return turns

    def _build_ollama_messages(
        self,
        q: str,
        lang: str,
        detail: bool,
        history: Optional[List[Dict[str, str]]] = None,
        search_context: str = '',
        history_limit: int = 4,
        history_chars: int = 700,
        profile_context: str = '',
    ) -> List[Dict[str, str]]:
        sys_prompt = build_system_prompt(lang=lang, detail=detail, profile_context=profile_context)
        if search_context:
            sys_prompt = f"{sys_prompt}\n\n{search_context}"
        messages: List[Dict[str, str]] = [{'role': 'system', 'content': sys_prompt}]
        messages.extend(self._prepare_history(history, limit=history_limit, max_chars=history_chars))
        messages.append({'role': 'user', 'content': q})
        return messages

    def _build_openai_input(
        self,
        q: str,
        history: Optional[List[Dict[str, str]]] = None,
        history_limit: int = 4,
        history_chars: int = 700,
    ):
        turns = self._prepare_history(history, limit=history_limit, max_chars=history_chars)
        if not turns:
            return q
        return turns + [{'role': 'user', 'content': q}]

    def _strip_reasoning_tags(self, text: str) -> str:
        return filter_text(text)

    def stream_reply(
        self,
        q: str,
        lang: str = 'en',
        detail: bool = False,
        history: Optional[List[Dict[str, str]]] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
        mode: Optional[str] = None,
        web_search: Optional[bool] = None,
        tools_enabled: bool = True,
        spoken: bool = False,
    ) -> Iterator[str]:
        mode_map = {'fast': 'FAST', 'balanced': 'NORMAL', 'deep': 'DEEP'}
        route = mode_map.get((mode or '').lower()) or classify_question(q, detail=detail)
        cfg = route_config(route)
        m = RequestMetrics(route=route)

        try:
            device_reply = self._deterministic_device_command(q, lang) if tools_enabled else None
            if device_reply is not None:
                self.last_provider = 'LocalClock'
                self.last_model = 'built-in'
                m.mark_provider('LocalClock', 'built-in')
                m.mark_first_token()
                m.mark_first_visible()
                yield device_reply
                return

            effective_detail = wants_detailed_answer(q, detail) or route in ('COMPLEX', 'DEEP')
            status = self.manager.get_status(skip_ollama_if_openai=True)
            provider = str(status['provider'])
            self.last_provider = provider if status.get('connected') else 'Unavailable'
            self.last_model = str(status['model'])
            m.mark_provider(provider, str(status['model']))

            search_res = None
            search_context = ''
            should_search = (
                web_search is True
                or (web_search is None and needs_web_search(q))
            )
            if should_search and provider in ('OpenAI', 'Gemini', 'Ollama'):
                ts = time.perf_counter()
                search_res = self.search_fn(q)
                m.add_tool_time(time.perf_counter() - ts)
                search_context = format_search_context(search_res)

            profile_context = self.personalization.select_relevant_context(q)
            instructions = build_system_prompt(
                lang=lang,
                detail=effective_detail,
                profile_context=profile_context,
            )
            if search_context:
                instructions = f"{instructions}\n\n{search_context}"

            speech_style = (
                'This is a spoken conversation. Answer directly in natural everyday language. '
                'Use contractions, short sentences and a warm, relaxed tone. Keep it to one or two '
                'sentences unless asked for detail. Avoid markdown, reading URLs, and canned greetings. '
                'Never claim to have performed a desktop action.'
            ) if spoken else ''
            if spoken:
                instructions += '\n' + speech_style
            collected: List[str] = []
            flt = ReasoningOutputFilter()

            def _run_ollama(model_name: str):
                messages = self._build_ollama_messages(
                    q, lang, effective_detail, history,
                    search_context=search_context,
                    history_limit=cfg['history_turns'],
                    history_chars=cfg['history_chars'],
                    profile_context=profile_context,
                )
                if spoken:
                    messages[0]['content'] += '\n' + speech_style
                ol_flt = ReasoningOutputFilter()
                for chunk in self.manager.ollama.stream_chat(
                    messages=messages,
                    model=model_name,
                    detail=effective_detail,
                    is_cancelled=is_cancelled,
                    num_ctx=cfg['ollama_num_ctx'],
                    num_predict=cfg['ollama_num_predict'],
                ):
                    m.mark_first_token()
                    safe = ol_flt.feed(chunk)
                    if safe:
                        m.mark_first_visible()
                        collected.append(safe)
                        yield safe
                tail = ol_flt.flush()
                if tail:
                    m.mark_first_visible()
                    collected.append(tail)
                    yield tail

            def _run_gemini(model_name: str):
                g_flt = ReasoningOutputFilter()
                for chunk in self.manager.gemini.stream_chat(
                    query=self._build_openai_input(
                        q, history,
                        history_limit=cfg['history_turns'],
                        history_chars=cfg['history_chars'],
                    ),
                    instructions=instructions,
                    model=model_name,
                    detail=effective_detail,
                    is_cancelled=is_cancelled,
                    max_output_tokens=cfg['openai_max_tokens'],
                    thinking_level=str(cfg.get('gemini_thinking_level', 'MINIMAL')),
                ):
                    m.mark_first_token()
                    safe = g_flt.feed(chunk)
                    if safe:
                        m.mark_first_visible()
                        collected.append(safe)
                        yield safe
                tail = g_flt.flush()
                if tail:
                    m.mark_first_visible()
                    collected.append(tail)
                    yield tail

            def _append_sources():
                if search_res and search_res.ok and search_res.sources:
                    joined = ''.join(collected)
                    if 'http' not in joined:
                        refs = '\n'.join(f'- [{s.title}]({s.url})' for s in search_res.sources[:3])
                        return f'\n\n**Sources:**\n{refs}'
                return ''

            def _try_fallback(failed_pid: str):
                if collected or not self.manager.enable_ollama_fallback:
                    return None
                fb = self.manager.fallback_provider or 'ollama'
                if fb == failed_pid:
                    return None
                if fb == 'ollama':
                    ol_health = self.manager.check_ollama_now()
                    if ol_health.get('connected') and ol_health.get('models'):
                        fb_model = str(self.manager.models.get('ollama') or ol_health.get('model') or self.manager.ollama.default_model)
                        self.last_provider = 'Ollama'
                        self.last_model = fb_model
                        m.mark_provider('Ollama', fb_model)
                        return _run_ollama(fb_model)
                elif fb == 'gemini' and self.manager.gemini.is_configured():
                    fb_model = self.manager._active_model_for('gemini')
                    self.last_provider = 'Gemini'
                    self.last_model = fb_model
                    m.mark_provider('Gemini', fb_model)
                    return _run_gemini(fb_model)
                elif fb == 'openai' and self.manager.openai.is_configured():
                    fb_model = self.manager._active_model_for('openai')
                    self.last_provider = 'OpenAI'
                    self.last_model = fb_model
                    m.mark_provider('OpenAI', fb_model)
                    return self.manager.openai.stream_chat(
                        query=self._build_openai_input(q, history, history_limit=cfg['history_turns'], history_chars=cfg['history_chars']),
                        instructions=instructions,
                        model=fb_model,
                        detail=effective_detail,
                        is_cancelled=is_cancelled,
                        max_output_tokens=cfg['openai_max_tokens'],
                    )
                return None

            if provider == 'Gemini' and status['connected']:
                try:
                    yield from _run_gemini(str(status['model']))
                    src_txt = _append_sources()
                    if src_txt:
                        yield src_txt
                    return
                except GeminiError as exc:
                    logger.warning('Gemini request failed: %s', _redact_secrets(str(exc)))
                    fb_gen = _try_fallback('gemini')
                    if fb_gen is not None:
                        try:
                            yield from fb_gen
                            src_txt = _append_sources()
                            if src_txt:
                                yield src_txt
                            return
                        except (OllamaError, OpenAIError, GeminiError) as fb_exc:
                            logger.warning('Fallback failed: %s', _redact_secrets(str(fb_exc)))
                    if not collected:
                        self.last_provider = 'Unavailable'
                        self.last_model = ''
                        m.mark_first_visible()
                        code = getattr(exc, 'status_code', '')
                        if code == 'Authentication failed':
                            yield 'Gemini Cloud authentication failed. Check GEMINI_API_KEY.'
                        elif code == 'Quota exceeded':
                            yield 'Gemini Cloud quota exceeded. Please check your quota.'
                        elif code == 'Model unavailable':
                            yield 'Configured Gemini model is unavailable.'
                        else:
                            yield 'Gemini Cloud is unavailable. Check your connection and try again.'
                    return

            if provider == 'Gemini' and not status['connected']:
                self.last_provider = 'Unavailable'
                self.last_model = str(status['model'])
                m.mark_first_visible()
                yield 'Gemini Cloud authentication failed. Check GEMINI_API_KEY.'
                return

            if provider == 'OpenAI' and status['connected']:
                try:
                    for chunk in self.manager.openai.stream_chat(
                        query=self._build_openai_input(
                            q, history,
                            history_limit=cfg['history_turns'],
                            history_chars=cfg['history_chars'],
                        ),
                        instructions=instructions,
                        model=str(status['model']),
                        detail=effective_detail,
                        is_cancelled=is_cancelled,
                        max_output_tokens=cfg['openai_max_tokens'],
                    ):
                        m.mark_first_token()
                        safe = flt.feed(chunk)
                        if safe:
                            m.mark_first_visible()
                            collected.append(safe)
                            yield safe
                    tail = flt.flush()
                    if tail:
                        m.mark_first_visible()
                        collected.append(tail)
                        yield tail
                    src_txt = _append_sources()
                    if src_txt:
                        yield src_txt
                    return
                except OpenAIError as exc:
                    logger.warning('OpenAI request failed: %s', _redact_secrets(str(exc)))
                    fb_gen = _try_fallback('openai')
                    if fb_gen is not None:
                        try:
                            yield from fb_gen
                            src_txt = _append_sources()
                            if src_txt:
                                yield src_txt
                            return
                        except (OllamaError, GeminiError, OpenAIError) as fb_exc:
                            logger.warning('Fallback failed: %s', _redact_secrets(str(fb_exc)))
                            self.manager.invalidate_ollama_cache()
                    if not collected:
                        self.last_provider = 'Unavailable'
                        self.last_model = ''
                        m.mark_first_visible()
                        yield FRIENDLY_UNAVAILABLE
                    return

            if provider == 'Ollama':
                try:
                    yield from _run_ollama(str(status['model']))
                    src_txt = _append_sources()
                    if src_txt:
                        yield src_txt
                    return
                except OllamaError as exc:
                    logger.warning('Ollama request failed: %s', _redact_secrets(str(exc)))
                    self.manager.invalidate_ollama_cache()
                    if not collected:
                        self.last_provider = 'Unavailable'
                        self.last_model = ''
                        m.mark_first_visible()
                        yield 'Local Ollama service is unavailable. Make sure Ollama is running on this laptop.'
                    return

            # Fallback only when neither OpenAI nor Ollama is available
            tamil = lang == 'ta'
            cmd = q.lower().strip(' .?!')
            m.mark_first_token()
            m.mark_first_visible()
            if cmd in ('hello', 'hi', 'வணக்கம்'):
                yield 'வணக்கம் Ashwin! என்ன உதவி வேண்டும்?' if tamil else 'Hi Ashwin! How can I help?'
                return
            yield FRIENDLY_UNAVAILABLE
        finally:
            self.metrics.record(m.finish())

    def reply(
        self,
        q: str,
        lang: str = 'en',
        detail: bool = False,
        history: Optional[List[Dict[str, str]]] = None,
    ) -> str:
        device_reply = self._deterministic_device_command(q, lang)
        if device_reply is not None:
            return device_reply

        route = classify_question(q, detail=detail)
        cfg = route_config(route)
        effective_detail = wants_detailed_answer(q, detail) or route == 'COMPLEX'
        status = self.manager.get_status(skip_ollama_if_openai=True)
        if status['provider'] == 'OpenAI' and status['connected']:
            m = RequestMetrics(route=route)
            m.mark_provider('OpenAI', str(status['model']))
            search_res = None
            if route != 'FAST' and needs_web_search(q):
                ts = time.perf_counter()
                search_res = self.search_fn(q)
                m.add_tool_time(time.perf_counter() - ts)
            instructions = build_system_prompt(lang=lang, detail=effective_detail)
            if search_res is not None:
                instructions = f"{instructions}\n\n{format_search_context(search_res)}"
            try:
                text = self.manager.openai.chat(
                    query=self._build_openai_input(
                        q, history,
                        history_limit=cfg['history_turns'],
                        history_chars=cfg['history_chars'],
                    ),
                    instructions=instructions,
                    model=str(status['model']),
                    detail=effective_detail,
                    max_output_tokens=cfg['openai_max_tokens'],
                )
                m.mark_first_token()
                m.mark_first_visible()
                self.metrics.record(m.finish())
                return self._strip_reasoning_tags(text)
            except OpenAIError as exc:
                logger.warning('OpenAI non-stream request failed: %s', _redact_secrets(str(exc)))
                if self.manager.enable_ollama_fallback and self.manager.preferred_provider != 'openai':
                    ol_health = self.manager.check_ollama_now()
                    if ol_health.get('connected') and ol_health.get('models'):
                        fallback_model = str(ol_health.get('model') or self.manager.ollama.default_model)
                        self.last_provider = 'Ollama'
                        self.last_model = fallback_model
                        m.mark_provider('Ollama', fallback_model)
                        try:
                            msgs = self._build_ollama_messages(
                                q, lang, effective_detail, history,
                                search_context=format_search_context(search_res) if search_res is not None else '',
                                history_limit=cfg['history_turns'],
                                history_chars=cfg['history_chars'],
                            )
                            raw = self.manager.ollama.chat(
                                messages=msgs,
                                model=fallback_model,
                                detail=effective_detail,
                                num_ctx=cfg['ollama_num_ctx'],
                                num_predict=cfg['ollama_num_predict'],
                            )
                            self.metrics.record(m.finish())
                            return self._strip_reasoning_tags(raw)
                        except OllamaError as ol_exc:
                            logger.warning('Ollama non-stream fallback failed: %s', _redact_secrets(str(ol_exc)))
                            self.manager.invalidate_ollama_cache()
                self.last_provider = 'Unavailable'
                self.last_model = ''
                self.metrics.record(m.finish())
                return FRIENDLY_UNAVAILABLE

        return self._strip_reasoning_tags(
            ''.join(self.stream_reply(q=q, lang=lang, detail=effective_detail, history=history))
        )
