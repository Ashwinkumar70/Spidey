"""Stateful streaming and non-streaming output sanitizer for SPIDEY AI.

Prevents <think>...</think> blocks (even split across chunks) and leading
internal-monologue planning paragraphs from reaching the user, while preserving
legitimate answers containing words like "think", "analysis", or "reason".
"""

import re
from typing import Optional

OPEN_TAGS = ('<think>', '<reasoning>', '<scratchpad>')
CLOSE_TAGS = ('</think>', '</reasoning>', '</scratchpad>')

LEADING_MONOLOGUE_RE = re.compile(
    r'^(?:'
    r'okay,\s*(?:the user|let(?:\'s| me)|so i|i need)\b|'
    r'let me\s+(?:think|check|recall|analyze|structure|see|break|figure)\b|'
    r'let\'s\s+(?:think|analyze|break)\b|'
    r'first,\s*i\s+(?:need|should|have|must)\s+to\b|'
    r'the user\s+(?:is asking|just asked|asked|wants)\b|'
    r'i should\s+(?:first|start|check|recall|explain|answer)\b|'
    r'we are given (?:a |the )?question\b|'
    r'important constraints\b|'
    r'we must\s+(?:produce|avoid|be|reply)\b|'
    r'(?:the )?instructions say\b|'
    r'(?:but|however),?\s*(?:note:\s*)?(?:the )?(?:instructions|this question)\b'
    r')',
    re.I,
)

SAFE_FALLBACK = "I couldn't generate a clean answer. Please try asking again."


def _trailing_partial_tag_len(text: str, tags: tuple) -> int:
    """Return length of any trailing prefix of a tag so split markers aren't leaked."""
    lower = text.lower()
    max_len = 0
    for tag in tags:
        limit = min(len(lower), len(tag) - 1)
        for k in range(1, limit + 1):
            if lower.endswith(tag[:k]):
                max_len = max(max_len, k)
    return max_len


class ReasoningOutputFilter:
    """Incremental filter for streaming and complete model outputs."""

    def __init__(self):
        self._buf = ''
        self._in_tag: Optional[str] = None
        self._emitted_any = False

    def _find_first_open_tag(self, text: str):
        lower = text.lower()
        best_idx = -1
        best_tag = None
        for tag in OPEN_TAGS:
            idx = lower.find(tag)
            if idx != -1 and (best_idx == -1 or idx < best_idx):
                best_idx = idx
                best_tag = tag
        return best_idx, best_tag

    def _close_tag_for(self, open_tag: str) -> str:
        idx = OPEN_TAGS.index(open_tag)
        return CLOSE_TAGS[idx]

    def _emit_leading_safe(self, text: str, final: bool) -> str:
        """Drop leading internal-monologue paragraphs before user-facing output starts."""
        if self._emitted_any:
            return text

        out_parts = []
        rem = text
        while rem:
            rem = rem.lstrip('\r\n ')
            if not rem:
                break

            # Split on single or double newline if available before user-facing output starts
            sep_idx = rem.find('\n')
            if sep_idx != -1:
                para = rem[:sep_idx].strip()
                if LEADING_MONOLOGUE_RE.match(para):
                    rem = rem[sep_idx + 1:]
                    continue
                self._emitted_any = True
                out_parts.append(rem)
                rem = ''
                break

            # Single-line or incomplete leading line
            if not final:
                if (
                    LEADING_MONOLOGUE_RE.match(rem)
                    or any(
                        prefix.startswith(rem.lower())
                        for prefix in (
                            'okay, the user', "okay, let's", 'okay, let me',
                            'okay, so i', 'okay, i need', 'let me', "let's", 'first, i', 'the user',
                            'i should', 'we are given', 'important constraints',
                            'we must', 'the instructions', 'instructions say',
                        )
                    )
                ):
                    self._buf = rem + self._buf
                    rem = ''
                    break

            if LEADING_MONOLOGUE_RE.match(rem.strip()):
                # Final flush and the entire remaining text is monologue -> drop it
                rem = ''
                break

            self._emitted_any = True
            out_parts.append(rem)
            rem = ''
            break

        return ''.join(out_parts)

    def feed(self, chunk: str) -> str:
        if not chunk:
            return ''
        self._buf += chunk
        out = []

        while self._buf:
            if self._in_tag is not None:
                close_tag = self._close_tag_for(self._in_tag)
                close_idx = self._buf.lower().find(close_tag)
                if close_idx != -1:
                    self._buf = self._buf[close_idx + len(close_tag):].lstrip('\r\n ')
                    self._in_tag = None
                    continue
                keep = _trailing_partial_tag_len(self._buf, (close_tag,))
                self._buf = self._buf[len(self._buf) - keep:] if keep else ''
                break

            open_idx, open_tag = self._find_first_open_tag(self._buf)
            if open_idx != -1:
                before = self._buf[:open_idx]
                if before:
                    safe = self._emit_leading_safe(before, final=False)
                    if safe:
                        out.append(safe)
                self._buf = self._buf[open_idx + len(open_tag):]
                self._in_tag = open_tag
                continue

            hold = _trailing_partial_tag_len(self._buf, OPEN_TAGS)
            safe_part = self._buf[:len(self._buf) - hold] if hold else self._buf
            self._buf = self._buf[len(self._buf) - hold:] if hold else ''
            if safe_part:
                safe = self._emit_leading_safe(safe_part, final=False)
                if safe:
                    out.append(safe)
            break

        return ''.join(out)

    def flush(self) -> str:
        if self._in_tag is not None:
            self._buf = ''
            self._in_tag = None
            return '' if self._emitted_any else SAFE_FALLBACK

        rem = self._buf
        self._buf = ''
        safe = self._emit_leading_safe(rem, final=True) if rem else ''
        if not self._emitted_any and not safe.strip():
            return SAFE_FALLBACK
        return safe


def filter_text(text: str) -> str:
    """Apply the exact same output filter to a complete non-streaming response."""
    flt = ReasoningOutputFilter()
    res = flt.feed(text or '') + flt.flush()
    return res.strip()
