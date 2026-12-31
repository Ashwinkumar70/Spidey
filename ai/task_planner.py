"""Fast intent parsing and constrained model planning. Model output is never shell input."""
import json
import re

from windows_agent.action_planner import BLOCKED_PHRASES

MUSIC = re.compile(r'\b(song|songs|music|album|lyrics|soundtrack|playlist|remix|karaoke|official audio|paattu|pattu|paadal)\b|பாடல்|பாட்டு|இசை|சாங்', re.I)
PLAY = re.compile(r'\b(play|watch|start playing|put on)\b', re.I)
YOUTUBE = re.compile(r'\byou\s*tube\b', re.I)
SCHEMA = """Return one JSON object only. Plan a Windows desktop request.
Allowed format {"steps":[{"tool":"open","value":"Calculator"}]}.
Choose one to five steps. Supported tools: open (installed application name),
inspect (open window title), list_windows, list_apps, system_info, battery,
search_files (name), youtube (search term), youtube_play (non-music instructional
video search term only), project_status.
Use only what the user actually requested. Do not invent files, targets or URLs.
Never include terminal commands, code, credentials, navigation instructions or
extra keys. If unclear or unsupported return {"steps":[]}."""


def youtube_intent(text):
    """Return query, playback and the media category, or None for unrelated requests."""
    q = re.sub(r'^(?:hey spidey[,\s]+)?(?:(?:can|could|would) you )?(?:please )?', '', text.strip(), flags=re.I)
    # Normalize Tamil and Romanized Tamil search instructions, retaining the title.
    site = r'(?:you\s*tube|[யஉ]ூ?டியூப(?:்|ில்)|யூட்யூப(?:்|ில்))(?:[ -]?(?:la|le|il|ல|ல்|இல்))?'
    search = r'(?:search|சர்ச்|தேடு|தேடவும்|தேடுங்க|தேடுங்கள்|thed[uoa]|thedunga)(?:\s*(?:pannu(?:nga)?|panni kudu|பண்ணு(?:ங்க)?|செய்(?:யவும்)?))?'
    mixed = re.fullmatch(site + r'[,\s]+(.+?)[,\s]+' + search + r'[,.!?]*', q, re.I)
    if not mixed:
        mixed = re.fullmatch(r'(.+?)[,\s]+' + site + r'[,\s]+' + search + r'[.!?]*', q, re.I)
    if mixed:
        query = re.sub(r',\s+', ' ', mixed[1].strip(' ,."'))
        query = re.sub(r'\s+பாட்டல்$', ' பாடல்', query)
        return query, False, bool(MUSIC.search(query))
    q = re.sub('^' + site + r'[,\s]+' + search + r'\s+', 'Search YouTube for ', q, flags=re.I)
    q = re.sub(r'^(?:in|on)\s+(?:the\s+)?you\s*tube[,\s]+(?:please\s+)?'
               r'(?=(?:play|watch|search|find|look up|put on)\b)', 'YouTube ', q, flags=re.I)
    if not YOUTUBE.search(q) or not re.match(
        r'^(?:open|start|launch|go to|search|find|look up|play|watch|put on|youtube|you tube|take me to)\b', q, re.I
    ):
        return None
    if re.match(r'^(?:open|launch|start) (?!((the )?(google )?(chrome|you\s*tube|browser))\b)', q, re.I):
        return None
    if re.fullmatch(r'(?:open|launch|go to|start) (?:the )?youtube[.!?]*', q, re.I):
        return None
    play = bool(PLAY.search(q))
    music = bool(MUSIC.search(q))
    q = re.sub(r'\s*(?:,?\s+(?:and |then |and then )?(?:play|watch|open) (?:it|that|the (?:first|top|best) (?:one|video|result)|the video|the song))\s*[.!?]*$', '', q, flags=re.I)
    q = re.sub(r'\s+(?:and|then|and then) play[.!?]*$', '', q, flags=re.I)
    q = re.sub(r'\s+(?:on|in|from|using)\s+(?:the\s+)?you\s*tube(?:\s+(?:in|using)\s+(?:google )?chrome)?[.!?]*$', '', q, flags=re.I)
    # Strip navigation clauses up to the final search field, retaining the requested words.
    q = re.sub(r'^.*?\byou\s*tube\b(?:[,\s]+(?:and|then|and then|in the|in its|in|on))*(?:\s+search bar)?[,:.\s]*', '', q, flags=re.I)
    q = re.sub(r'^.*\byou\s*tube\b(?:\s+search bar)?[,:.\s]*', '', q, flags=re.I)
    q = re.sub(r'^(?:(?:and |then |please )?(?:search(?: for)?|find|play|watch|look up|put on|for)\s+)+', '', q, flags=re.I)
    q = re.sub(r'^(?:a |an |the )?(?:video|tutorial|song) (?:called|named|about|on|for) ', '', q, flags=re.I)
    q = q.strip(' \t\n.,!?"“”')
    q = re.sub(r'\s+a\s+video song$', ' video song', q, flags=re.I)
    if re.fullmatch(r'(?:(?:a|the|any|some) )?(?:song|music|video|tutorial|something|search|play|search for|search bar)', q, re.I):
        q = ''
    return q, play, music


def validate_youtube(params):
    query = params.get('query')
    if not isinstance(query, str) or not query.strip() or len(query) > 250 or not query.isprintable():
        return False, 'Give me a video title or a short search phrase.'
    if not isinstance(params.get('play'), bool) or not isinstance(params.get('first', False), bool):
        return False, 'Invalid playback choice.'
    if MUSIC.search(query):
        params['play'] = False
    return True, ''


class TaskPlanner:
    def __init__(self, brain, local):
        self.brain = brain
        self.local = local

    def propose(self, text, source):
        if len(text) > 1500 or any(p.search(text) for p, _ in BLOCKED_PHRASES):
            return None, 'Please specify a supported desktop task.'
        from .personalization import contains_secret
        if contains_secret(text):
            return None, 'Remove credentials from the request before planning.'
        manager = self.brain.manager
        providers = manager.candidates(True) if manager.preferred_provider == 'auto' else [manager.preferred_provider or 'openai']
        for provider in providers:
            model = manager._active_model_for(provider)
            try:
                if provider == 'ollama':
                    raw = manager.ollama.chat([{'role':'system','content':SCHEMA},
                                               {'role':'user','content':text}], model=model, num_predict=700)
                else:
                    engine = getattr(manager, provider)
                    raw = engine.chat(query=text, instructions=SCHEMA, model=model, max_output_tokens=500)
                raw = re.sub(r'^' + '\x60'*3 + r'(?:json)?\s*|\s*' + '\x60'*3 + '$', '', raw.strip())
                steps = self.compile(json.loads(raw), source, text)
                break
            except Exception:
                continue
        else:
            return None, 'I couldn’t validate a plan. Nothing ran. Try a shorter goal or a direct command.'
        if not steps:
            return None, 'I need a more specific app, window, or task. Nothing ran.'
        return self.local._build('planned_task', {'steps': steps}, source)

    def compile(self, obj, source, goal):
        if not isinstance(obj, dict) or set(obj) != {'steps'} or not isinstance(obj['steps'], list) or len(obj['steps']) > 5:
            raise ValueError('Malformed plan')
        steps = []
        simple = {'system_info':'get_system_info', 'battery':'get_battery',
                  'list_windows':'list_windows', 'list_apps':'list_apps', 'project_status':'project_status'}
        for entry in obj['steps']:
            if not isinstance(entry, dict) or set(entry) - {'tool','value'}:
                raise ValueError('Unknown arguments')
            tool, value = entry['tool'], entry.get('value', '')
            if not isinstance(value, str) or len(value) > 250 or (value and not value.isprintable()):
                raise ValueError('Invalid value')
            if tool in simple and not value:
                action, params = simple[tool], {}
            elif tool in ('youtube', 'youtube_play'):
                action, params = 'youtube_task', {'query':value, 'play':bool(tool == 'youtube_play' and PLAY.search(goal) and not MUSIC.search(goal))}
            elif tool == 'open':
                from windows_agent.application_manager import APP_ALIASES
                if value.lower() not in APP_ALIASES:
                    raise ValueError('Use a direct installed app command')
                action, params = 'open_application', {'application':value}
            elif tool == 'inspect':
                action, params = 'inspect_ui', {'target':value}
            elif tool == 'search_files':
                action, params = 'search_files', {'query':value}
            else:
                raise ValueError('Unknown tool')
            request, error = self.local._build(action, params, source)
            if error or not request:
                raise ValueError('Rejected tool')
            steps.append({'name': request.action_name, 'params': request.parameters})
        return steps
