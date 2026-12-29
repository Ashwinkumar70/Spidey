"""Safe, lightweight request timing instrumentation (no secrets or user content stored)."""

from collections import deque
import threading
import time
from typing import Deque, Dict, List, Optional


class RequestMetrics:
    def __init__(self, route: str):
        self._t0 = time.perf_counter()
        self.route = route
        self.provider = ''
        self.model = ''
        self.provider_selected_ms: Optional[float] = None
        self.tool_time_ms: float = 0.0
        self.first_token_ms: Optional[float] = None
        self.first_visible_ms: Optional[float] = None
        self.total_ms: Optional[float] = None

    def mark_provider(self, provider: str, model: str) -> None:
        self.provider = provider
        self.model = model
        if self.provider_selected_ms is None:
            self.provider_selected_ms = round((time.perf_counter() - self._t0) * 1000, 1)

    def add_tool_time(self, elapsed_s: float) -> None:
        self.tool_time_ms = round(self.tool_time_ms + elapsed_s * 1000, 1)

    def mark_first_token(self) -> None:
        if self.first_token_ms is None:
            self.first_token_ms = round((time.perf_counter() - self._t0) * 1000, 1)

    def mark_first_visible(self) -> None:
        if self.first_visible_ms is None:
            self.first_visible_ms = round((time.perf_counter() - self._t0) * 1000, 1)

    def finish(self) -> Dict[str, object]:
        self.total_ms = round((time.perf_counter() - self._t0) * 1000, 1)
        return {
            'route': self.route,
            'provider': self.provider,
            'model': self.model,
            'provider_selected_ms': self.provider_selected_ms,
            'tool_time_ms': self.tool_time_ms,
            'first_token_ms': self.first_token_ms,
            'first_visible_ms': self.first_visible_ms,
            'total_ms': self.total_ms,
        }


class MetricsStore:
    def __init__(self, maxlen: int = 10):
        self._lock = threading.Lock()
        self._recent: Deque[Dict[str, object]] = deque(maxlen=maxlen)

    def record(self, entry: Dict[str, object]) -> None:
        with self._lock:
            self._recent.appendleft(entry)

    def summary(self) -> Dict[str, object]:
        with self._lock:
            items: List[Dict[str, object]] = list(self._recent)
        return {
            'count': len(items),
            'latest': items[0] if items else None,
            'recent': items,
        }
