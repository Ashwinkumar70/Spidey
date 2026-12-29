"""Intelligent question routing (FAST / NORMAL / COMPLEX) for SPIDEY AI."""

import re
from typing import Dict

from .web_search import needs_web_search

GREETING_RE = re.compile(
    r'^(?:hi|hello|hey|good\s+(?:morning|afternoon|evening)|vanakkam|வணக்கம்)(?:\s+spidey)?[!.?]*$',
    re.I,
)
SIMPLE_CALC_RE = re.compile(
    r'^(?:solve|calculate|what\s+is)?\s*[\d\s+\-*/().%]+(?:\s*(?:percent|of)\s*\d+)?[?.!]*$',
    re.I,
)
DEFINITION_RE = re.compile(
    r'^(?:what\s+is\s+(?:a|an|the)?\s*\w+(?:\s+\w+)?|define\s+\w+(?:\s+\w+)?|meaning\s+of\s+\w+)[?.!]*$',
    re.I,
)
DETAIL_RE = re.compile(
    r'\b(explain\s+in\s+detail|in\s+detail|elaborate|complete\s+explanation|step\s+by\s+step|tell\s+me\s+more)\b|'
    r'(விளக்கமாக|விரிவாக)',
    re.I,
)
COMPLEX_CODE_RE = re.compile(
    r'\b(write\s+a\s+.*program|implement|build\s+a|create\s+a\s+.*(?:app|system|algorithm)|full\s+code|architecture|debug)\b',
    re.I,
)
NORMAL_TECH_RE = re.compile(
    r'\b(vs|versus|difference\s+between|compare|how\s+does|why\s+does|explain|example|code|python|java|sql|nosql|api)\b',
    re.I,
)


def classify_question(query: str, detail: bool = False) -> str:
    """Classify incoming request into FAST, NORMAL, or COMPLEX."""
    q = (query or '').strip()
    if not q:
        return 'FAST'

    if detail or DETAIL_RE.search(q) or COMPLEX_CODE_RE.search(q) or len(q) > 220:
        return 'COMPLEX'

    if GREETING_RE.match(q) or SIMPLE_CALC_RE.match(q):
        return 'FAST'

    if DEFINITION_RE.match(q) and not needs_web_search(q):
        return 'FAST'

    if needs_web_search(q) or NORMAL_TECH_RE.search(q):
        return 'NORMAL'

    words = q.split()
    if len(words) <= 7:
        return 'FAST'

    return 'NORMAL'


def route_config(route: str) -> Dict[str, object]:
    """Return provider-agnostic budgets for FAST, NORMAL, and DEEP/COMPLEX routes."""
    if route == 'FAST':
        return {
            'history_turns': 2,
            'history_chars': 300,
            'openai_max_tokens': 350,
            'gemini_thinking_level': 'MINIMAL',
            'ollama_num_predict': 1200,
            'ollama_num_ctx': 1536,
        }
    if route in ('COMPLEX', 'DEEP'):
        return {
            'history_turns': 6,
            'history_chars': 2000,
            'openai_max_tokens': 2500,
            'gemini_thinking_level': 'MEDIUM',
            'ollama_num_predict': 1800,
            'ollama_num_ctx': 4096,
        }
    return {
        'history_turns': 4,
        'history_chars': 700,
        'openai_max_tokens': 700,
        'gemini_thinking_level': 'LOW',
        'ollama_num_predict': 1400,
        'ollama_num_ctx': 2048,
    }
