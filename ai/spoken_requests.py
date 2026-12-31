"""Conservative repairs for conversational desktop and media requests."""
import re

APPLE_QUESTION = 'Which playlist in your Apple Music library?'
SONG_QUESTION = 'Which song or artist should I search for on YouTube?'
_PREFIX = re.compile(
    r'^(?:hey spidey|okay|ok|um+|uh+|erm|please|kindly|actually|just|'
    r'(?:or )?(?:can|could|would|will) (?:you|u)(?: please)?|i (?:want|need) (?:you )?to)'
    r'(?:[,.?!: ]+)', re.I)
_NEGATIVE = re.compile(r"\b(?:never|not|don['’]?t|dont|cancel|stop|instead|except|without|avoid)\b", re.I)
_APP = r'apple\s*music'


def repair(text):
    """Leave conversation, negations, quoted input and sensitive verbs alone."""
    original = text.strip()
    if len(original) > 600 or _NEGATIVE.search(original) or re.search(
            r'\b(?:type|write|enter|delete|remove|send|press|run|confirm|shut down|install)\b', original, re.I):
        return original
    q = ' '.join(original.split())
    for _ in range(8):
        trimmed = _PREFIX.sub('', q, count=1)
        if trimmed == q:
            break
        q = trimmed
    q = re.sub(r'^(open|launch|start|play|search|find)(?:[,. ]+\1)+\b', r'\1', q, flags=re.I)
    q = re.sub(r'^(?:bring up|pull up|start up|go ahead and open|open up)\s+', 'open ', q, flags=re.I)
    q = re.sub(r'^(open|play|search|find)\s+(?:me |for me |um+ |uh+ )+', r'\1 ', q, flags=re.I)
    q = re.sub(r'^(?:the )?(you\s*tube|apple music|notepad|calculator|chrome|spotify|word|excel)'
               r'[ ,]+open(?:\s+(?:pannu(?:nga)?|panni|செய்|பண்ணு))?\b', r'open \1', q, flags=re.I)
    q = re.sub(r'^(open|play|find|search|launch)\s*,\s*', r'\1 ', q, flags=re.I)
    if not re.match(r'^(?:open|play|launch|start|search|find|watch|show|check|what|list|youtube|you tube|apple music|on youtube|in youtube)\b', q, re.I):
        return original
    if not re.search(r'search pannu', q, re.I):
        q = re.sub(r',?\s+(?:please|for me|pannu(?:nga)?)([.?!]*)$', r'\1', q, flags=re.I)
    q = re.sub(r'\b(?:you tube|u tube|you toob)\b', 'YouTube', q, flags=re.I)
    q = re.sub(r'^(open (?:the )?youtube)[, .]+(?:(?:and|then|uh+|um+|just|please|and then)[, .]+)*(play|find|search|watch)\b',
               r'\1 and \2', q, flags=re.I)
    q = re.sub(r'^(open (?:the )?youtube and )(play|find|search|watch)(?:[,. ]+\2)+\b', r'\1\2', q, flags=re.I)
    return q


def playlist_name(value):
    title = value.strip(' ,.!?"“”')
    title = re.sub(r'^(?:(?:my|the|a|an|our) )+', '', title, flags=re.I)
    title = re.sub(r'^playlist(?: (?:called|named|of|for))?\b\s*', '', title, flags=re.I)
    title = re.sub(r'^(?:my|a|the) ', '', title, flags=re.I)
    title = re.sub(r'\s+playlist$', '', title, flags=re.I)
    return title.strip(' ,.!?"“”')


def apple_intent(text):
    """None for unrelated text, 'open' for launch, 'playlist' for library requests."""
    if _NEGATIVE.search(text) or not re.search(r'\b'+_APP+r'\b', text, re.I):
        return None
    q = re.sub(r'\b(?:play|plot|plod)\s*list\b', 'playlist', text.strip(' ,.?!'), flags=re.I)
    if re.fullmatch(r'(?:open|start|launch) (?:the |my )?' + _APP, q, re.I):
        return 'open', ''
    q = re.sub(r'^(?:(?:open|start|launch|in|on) )?(?:the |my )?' + _APP +
               r'(?:[ ,.:]+(?:and|then|please|la|in it))*[ ,.:]+', '', q, flags=re.I)
    q = re.sub(r' (?:on|in|from|using) (?:my |the )?' + _APP + r'$', '', q, flags=re.I)
    q = re.sub(r'^(?:play[ ,]+)?(?:(?:i )?(?:have|got)|there is) ', 'play ', q, flags=re.I)
    q = re.sub(r'[ ,.]+(?:and )?(?:play|played) (?:it|that|the playlist|that playlist)$', '', q, flags=re.I)
    q = re.sub(r'^(.+? playlist) play(?: pannu(?:nga)?)?$', r'play \1', q, flags=re.I)
    m = re.fullmatch(r'(?:play|start|put on)(?:[ ,]+(.+))?', q, re.I)
    if not m:
        return None
    value = m[1] or ''
    if value and not re.search(r'\bplaylist\b', value, re.I):
        return None
    return 'playlist', playlist_name(value)
