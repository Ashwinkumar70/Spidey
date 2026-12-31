"""Multi-provider selection, persistence, and connection testing for SPIDEY AI."""

import os
from pathlib import Path
import time
from typing import Any, Dict, Optional

from . import config_store
from .model_scores import rank, read_scores
from .config_store import load_config, save_config
from .gemini_provider import GeminiProvider
from .nvidia_provider import NvidiaProvider
from .ollama_provider import OllamaProvider
from .openai_provider import OpenAIProvider


def _env_ollama_fallback() -> Optional[bool]:
    raw = os.getenv('SPIDEY_ENABLE_OLLAMA_FALLBACK')
    if raw is None:
        return None
    return raw.strip().lower() in ('1', 'true', 'yes', 'on')


def _mask_key(key: str) -> str:
    k = (key or '').strip()
    if not k:
        return 'Not set'
    if len(k) <= 8:
        return '****'
    return f'{k[:4]}...{k[-4:]}'


class ProviderManager:
    def __init__(
        self,
        ollama: Optional[OllamaProvider] = None,
        openai: Optional[OpenAIProvider] = None,
        gemini: Optional[GeminiProvider] = None,
        preferred_provider: Optional[str] = None,
        health_ttl: float = 10.0,
        enable_ollama_fallback: Optional[bool] = None,
        config_path: Optional[Path] = None,
        persist: bool = True,
        nvidia: Optional[NvidiaProvider] = None,
    ):
        self.nvidia = nvidia or NvidiaProvider()
        self._ollama = ollama
        self.openai = openai or OpenAIProvider()
        self.gemini = gemini or GeminiProvider()
        self.persist = persist
        self.config_path = config_path
        self.score_path = Path(config_path or config_store.DEFAULT_CONFIG_PATH).with_name('spidey_scores.json')

        cfg = load_config(config_path) if persist else {
            'mode': 'cloud',
            'provider': 'openai',
            'models': {'openai': None, 'gemini': None, 'ollama': 'qwen3:4b'},
            'auto_fallback': False,
            'fallback_provider': 'ollama',
        }

        self.mode: str = cfg['mode']
        if preferred_provider in ('openai', 'gemini', 'ollama', 'nvidia', 'auto'):
            self.preferred_provider = preferred_provider
        elif self.persist and Path(config_path or config_store.DEFAULT_CONFIG_PATH).is_file():
            self.preferred_provider = cfg['provider']
        elif self.gemini.is_configured():
            self.preferred_provider = 'gemini'
        elif self.nvidia.is_configured():
            self.preferred_provider = 'nvidia'
        elif self.openai.is_configured():
            self.preferred_provider = 'openai'
        else:
            self.preferred_provider = cfg['provider']

        if self.preferred_provider == 'ollama':
            self.mode = 'local'
        else:
            self.mode = 'cloud'

        self.models: Dict[str, Optional[str]] = cfg['models']
        self.selected_model: Optional[str] = self.models.get(self.preferred_provider or 'openai')

        env_fb = _env_ollama_fallback()
        if enable_ollama_fallback is not None:
            self.enable_ollama_fallback = bool(enable_ollama_fallback)
        elif env_fb is not None:
            self.enable_ollama_fallback = env_fb
        else:
            self.enable_ollama_fallback = bool(cfg.get('auto_fallback', False))

        self.fallback_provider: str = cfg.get('fallback_provider', 'ollama')
        self.health_ttl = health_ttl
        self._cached_ollama_health: Optional[Dict[str, object]] = None
        self._cached_ollama_ts: float = 0.0
        self.last_tests: Dict[str, Dict[str, object]] = {}

    @property
    def ollama(self) -> OllamaProvider:
        if self._ollama is None:
            self._ollama = OllamaProvider()
        return self._ollama

    def invalidate_ollama_cache(self) -> None:
        self._cached_ollama_health = None
        self._cached_ollama_ts = 0.0

    def check_ollama_now(self) -> Dict[str, object]:
        return self._get_ollama_health(force=True)

    def _get_ollama_health(self, force: bool = False) -> Dict[str, object]:
        now = time.monotonic()
        if not force and self._cached_ollama_health is not None and (now - self._cached_ollama_ts) < self.health_ttl:
            return self._cached_ollama_health
        health = self.ollama.check_health(self.models.get('ollama') or self.ollama.default_model)
        self._cached_ollama_health = health
        self._cached_ollama_ts = now
        return health

    def _save(self) -> None:
        if not self.persist:
            return
        save_config({
            'mode': self.mode,
            'provider': self.preferred_provider or 'openai',
            'models': self.models,
            'auto_fallback': self.enable_ollama_fallback,
            'fallback_provider': self.fallback_provider,
        }, path=self.config_path)

    def candidates(self, complex_task=False):
        # Manual local mode never sends prompts to another provider.
        primary = self.preferred_provider or 'openai'
        if primary == 'auto':
            order = ('nvidia','gemini') if complex_task else ('gemini','nvidia')
            options = [pid for pid in order if getattr(self, pid).is_configured()] + ['ollama']
            scores = read_scores(self.score_path) if self.persist else {}
            models = {pid: self._active_model_for(pid) for pid in options}
            return rank(options, models, scores, complex_task)
        ids = [primary]
        if (primary != 'ollama' and self.enable_ollama_fallback
                and self.fallback_provider != primary):
            ids.append(self.fallback_provider)
        return ids

    def _active_model_for(self, pid: str) -> str:
        if pid == 'auto':
            return self._active_model_for(self.candidates()[0])
        custom = self.models.get(pid)
        if custom:
            return custom
        if pid == 'openai':
            return self.openai.default_model
        if pid == 'gemini':
            return self.gemini.default_model
        if pid == 'nvidia':
            return self.nvidia.default_model
        return self.ollama.default_model

    def get_status(self, force_refresh: bool = False, skip_ollama_if_openai: bool = False) -> Dict[str, object]:
        pid = self.preferred_provider or 'openai'
        openai_ready = self.openai.is_configured()
        gemini_ready = self.gemini.is_configured()

        local_models = []
        ollama_connected = False
        if pid == 'ollama' or (not skip_ollama_if_openai and force_refresh):
            ol = self._get_ollama_health(force=force_refresh)
            local_models = ol.get('models', [])
            ollama_connected = bool(ol.get('connected'))

        if pid == 'auto':
            model = self._active_model_for(pid)
            if not (gemini_ready or self.nvidia.is_configured()):
                ol = self._get_ollama_health()
                ollama_connected = bool(ol.get('connected') and ol.get('has_model'))
                local_models = ol.get('models', [])
            connected = gemini_ready or self.nvidia.is_configured() or ollama_connected
            provider_name = 'Auto'
            label = 'Auto - ' + ' / '.join(self.candidates())
        elif pid == 'nvidia':
            model = self._active_model_for(pid)
            connected = self.nvidia.is_configured()
            label = 'NVIDIA - Key configured' if connected else 'NVIDIA - Set NVIDIA_API_KEY in .env'
            provider_name = 'NVIDIA'
        elif pid == 'gemini':
            model = self._active_model_for('gemini')
            label = 'Gemini Cloud — Connected' if gemini_ready else 'Gemini Cloud — Connection error'
            connected = gemini_ready
            provider_name = 'Gemini'
        elif pid == 'ollama':
            ol = self._get_ollama_health(force=force_refresh)
            local_models = ol.get('models', [])
            ollama_connected = bool(ol.get('connected'))
            model = self._active_model_for('ollama')
            if ollama_connected and (model in local_models or not local_models):
                connected = bool(local_models)
                label = 'Ollama Local — Active' if connected else 'Ollama Local — Model unavailable'
            else:
                connected = False
                label = 'Ollama Local — Service unavailable'
            provider_name = 'Ollama'
        else:
            pid = 'openai'
            model = self._active_model_for('openai')
            connected = openai_ready
            label = 'OpenAI Cloud — Connected' if openai_ready else 'OpenAI Cloud — Connection error'
            provider_name = 'OpenAI'

        available = ['NVIDIA'] if self.nvidia.is_configured() else []
        if openai_ready:
            available.append('OpenAI')
        if gemini_ready:
            available.append('Gemini')
        if ollama_connected and local_models:
            available.append('Ollama')

        return {
            'ok': True,
            'connected': connected,
            'mode': self.mode,
            'provider': provider_name,
            'provider_id': pid,
            'model': model,
            'status_label': label,
            'auto_routes': {'everyday': self.candidates(), 'complex': self.candidates(True)} if pid == 'auto' else {},
            'preferred_provider': pid,
            'auto_fallback': pid == 'auto' or self.enable_ollama_fallback,
            'ollama_fallback_enabled': self.enable_ollama_fallback,
            'fallback_provider': self.fallback_provider,
            'available_providers': available,
            'local_models': local_models,
            'configured': {
                'openai': openai_ready,
                'gemini': gemini_ready,
                'nvidia': self.nvidia.is_configured(),
                'ollama': ollama_connected,
            },
            'masked_keys': {
                'openai': _mask_key(self.openai.api_key),
                'gemini': _mask_key(self.gemini.api_key),
            },
            'models': {
                'openai': self._active_model_for('openai'),
                'gemini': self._active_model_for('gemini'),
                'nvidia': self._active_model_for('nvidia'),
                'ollama': self._active_model_for('ollama'),
            },
            'last_tests': self.last_tests,
        }

    def set_provider(
        self,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        mode: Optional[str] = None,
        auto_fallback: Optional[bool] = None,
        fallback_provider: Optional[str] = None,
    ) -> Dict[str, object]:
        if mode in ('cloud', 'local'):
            self.mode = mode
        if provider in ('openai', 'gemini', 'ollama', 'nvidia', 'auto'):
            self.preferred_provider = provider
            self.mode = 'local' if provider == 'ollama' else 'cloud'
        if model is not None and self.preferred_provider != 'auto':
            pid = self.preferred_provider or 'openai'
            self.models[pid] = model.strip() or None
            self.selected_model = self.models[pid]
        if isinstance(auto_fallback, bool):
            self.enable_ollama_fallback = auto_fallback
        if fallback_provider in ('openai', 'gemini', 'ollama', 'nvidia'):
            self.fallback_provider = fallback_provider
        self._save()
        return self.get_status(force_refresh=(self.preferred_provider == 'ollama'))

    def test_provider(self, provider_id: Optional[str] = None, model: Optional[str] = None) -> Dict[str, Any]:
        pid = provider_id or self.preferred_provider or 'openai'
        if pid == 'auto':
            pid = self.candidates()[0]
        target_model = model or self._active_model_for(pid)
        if pid == 'openai':
            res = self.openai.test_connection(target_model)
        elif pid == 'gemini':
            res = self.gemini.test_connection(target_model)
        elif pid == 'nvidia':
            res = self.nvidia.test_connection(target_model)
        elif pid == 'ollama':
            res = self.ollama.test_connection(target_model)
        else:
            res = {'ok': False, 'status': 'Service unavailable', 'model': target_model, 'error': 'Unknown provider.'}
        self.last_tests[pid] = res
        return res
