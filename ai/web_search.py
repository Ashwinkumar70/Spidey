"""Modular live web research tool for SPIDEY AI with official-source preference."""

from dataclasses import dataclass, field
import html
import re
from typing import List
import urllib.error
import urllib.parse
import urllib.request

CURRENT_INFO_KEYWORDS = (
    'current', 'latest', 'today', 'now', 'recent', 'recently', 'currently',
    'news', 'update', 'updates', 'price', 'weather', 'forecast', 'score',
    'standings', 'winner', 'election', 'released', 'release date', 'version',
    'stock', 'exchange rate', 'live', '2025', '2026', '2027',
    'இன்று', 'தற்போது', 'சமீபத்திய', 'புதிய',
)

MUTABLE_FACT_PATTERNS = (
    re.compile(r'\bwho\s+is\s+(?:the\s+)?(?:current\s+)?(?:president|prime\s+minister|chief\s+minister|governor|minister|ceo|chairperson|director|mayor|cm|pm)\b', re.I),
    re.compile(r'\bwhat\s+is\s+(?:the\s+)?(?:current\s+)?(?:population|gdp|inflation|repo\s+rate|interest\s+rate|price|cost|weather)\b', re.I),
)

GOV_POLITICAL_KEYWORDS = (
    'government', 'govt', 'ministry', 'minister', 'president', 'prime minister',
    'chief minister', 'governor', 'parliament', 'lok sabha', 'rajya sabha',
    'supreme court', 'election', 'policy', 'scheme', 'act', 'bill', 'rbi',
    'isro', 'india', 'tamil nadu', 'legislation', 'budget', 'tax',
)

OFFICIAL_DOMAIN_HINTS = ('.gov', '.gov.in', '.nic.in', '.edu', '.ac.in', 'who.int', 'un.org')


@dataclass
class SearchSource:
    title: str
    url: str
    snippet: str
    is_official: bool = False


@dataclass
class SearchResult:
    ok: bool
    query: str
    sources: List[SearchSource] = field(default_factory=list)
    error: str = ''


def needs_web_search(query: str) -> bool:
    """Detect if a query requires live web research for current or mutable facts."""
    q = (query or '').strip().lower()
    if not q:
        return False
    if re.search(r'\b(search (the )?web|look up|web search|search online|research the latest)\b', q):
        return True
    if any(re.search(rf'(?<!\w){re.escape(kw)}(?!\w)', q) for kw in CURRENT_INFO_KEYWORDS):
        return True
    if any(pat.search(q) for pat in MUTABLE_FACT_PATTERNS):
        return True
    return False


def is_political_or_gov_query(query: str) -> bool:
    q = (query or '').lower()
    return any(kw in q for kw in GOV_POLITICAL_KEYWORDS)


def _is_official_url(url: str) -> bool:
    lower = url.lower()
    return any(hint in lower for hint in OFFICIAL_DOMAIN_HINTS)


def _clean_html(raw: str) -> str:
    text = re.sub(r'<[^>]+>', ' ', raw)
    return re.sub(r'\s+', ' ', html.unescape(text)).strip()


def _parse_ddg_html(page: str, max_results: int) -> List[SearchSource]:
    links = re.findall(
        r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
        page,
        re.S,
    )
    snippets = re.findall(
        r'<a[^>]*class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</a>|<div[^>]*class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</div>',
        page,
        re.S,
    )
    results: List[SearchSource] = []
    for idx, (raw_url, raw_title) in enumerate(links[: max_results * 2]):
        url = html.unescape(raw_url)
        if 'uddg=' in url:
            parsed = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            url = parsed.get('uddg', [url])[0]
        if not url.startswith(('http://', 'https://')):
            continue
        title = _clean_html(raw_title)
        snip_raw = ''
        if idx < len(snippets):
            snip_raw = snippets[idx][0] or snippets[idx][1]
        snippet = _clean_html(snip_raw)
        if title:
            results.append(SearchSource(title=title, url=url, snippet=snippet, is_official=_is_official_url(url)))
    return results


def search_web(query: str, max_results: int = 4, timeout: float = 6.0) -> SearchResult:
    """Perform live web search, prioritizing official government/primary sources when relevant."""
    q = (query or '').strip()
    if not q:
        return SearchResult(ok=False, query=q, error='Empty search query.')

    gov_query = is_political_or_gov_query(q)
    search_q = f'{q} site:gov.in OR site:gov' if gov_query and 'site:' not in q.lower() else q
    encoded = urllib.parse.urlencode({'q': search_q})
    url = f'https://html.duckduckgo.com/html/?{encoded}'
    req = urllib.request.Request(
        url,
        headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) SpideyAI/0.3'},
        method='GET',
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode('utf-8', errors='replace')
        sources = _parse_ddg_html(body, max_results=max_results)

        # If strict gov filter returned nothing, retry general query
        if not sources and search_q != q:
            req2 = urllib.request.Request(
                f'https://html.duckduckgo.com/html/?{urllib.parse.urlencode({"q": q})}',
                headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) SpideyAI/0.3'},
                method='GET',
            )
            with urllib.request.urlopen(req2, timeout=timeout) as resp2:
                sources = _parse_ddg_html(resp2.read().decode('utf-8', errors='replace'), max_results=max_results)

        if gov_query:
            sources.sort(key=lambda s: (not s.is_official,))

        sources = sources[:max_results]
        if not sources:
            return SearchResult(ok=False, query=q, error='No live search results returned.')
        return SearchResult(ok=True, query=q, sources=sources)
    except (OSError, ValueError, urllib.error.URLError) as exc:
        return SearchResult(ok=False, query=q, error=f'Live web search unavailable: {exc}')


def format_search_context(result: SearchResult) -> str:
    """Format verified search results or failure notice for the AI model."""
    if not result.ok or not result.sources:
        return (
            "LIVE WEB SEARCH STATUS: FAILED / UNAVAILABLE.\n"
            "Do NOT claim live verification. Clearly inform the user that current information could not be verified live."
        )
    lines = ["LIVE WEB SEARCH RESULTS (cite these exact URLs when answering):"]
    for i, src in enumerate(result.sources, 1):
        tag = " [OFFICIAL]" if src.is_official else ""
        lines.append(f"{i}. {src.title}{tag}\n   URL: {src.url}\n   Snippet: {src.snippet}")
    return '\n'.join(lines)
