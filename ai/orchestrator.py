"""Shared chat/voice entry point for desktop actions, plans and conversational follow-ups."""
from contextlib import closing
from pathlib import Path
import re
import sqlite3
import threading
import time
import uuid

from .task_planner import TaskPlanner, youtube_intent, MUSIC
from .personalization import contains_secret
from .spoken_requests import repair, apple_intent, playlist_name, APPLE_QUESTION, SONG_QUESTION
from windows_agent.models import ActionResult

YOUTUBE_QUESTION = 'What should I search for on YouTube?'
MUSIC_NOTICE = 'Automatic YouTube song playback is unavailable. You can select the result in Chrome.'
LOCAL_PLAY = re.compile(
    r'^(?:(?:can|could|would) you )?(?:please )?play '
    r'(?:(?:my|the) (?:local )?copy(?: of (.+?))?|(.+?) (?:locally|from (?:my )?(?:computer|library|music library|local files)))'
    r'[.!?]*$', re.I)
RESULT_FOLLOWUP = re.compile(
    r'(?:(?:can|could|would) you )?(?:please )?(?:play|open|watch|click(?: on)?) '
    r'(?:(?:it|that|this)(?: one)?|(?:the )?(?:first|top|1st) '
    r'(?:one|result|video(?: song)?|song|match)|(?:that|this) (?:video|song))'
    r'(?: and play(?: it)?)?(?: on youtube)?(?: please)?[.!?]*', re.I)


class TaskJournal:
    """Bounded local history of tool names and timing, excluding prompts and page content."""
    def __init__(self, path):
        self.path = path

    def record(self, source, name, status, elapsed):
        if not self.path:
            return
        try:
            with closing(sqlite3.connect(self.path, timeout=1)) as db, db:
                db.execute('CREATE TABLE IF NOT EXISTS tasks (created REAL, source TEXT, name TEXT, status TEXT, ms INTEGER)')
                db.execute('INSERT INTO tasks VALUES(?,?,?,?,?)', (time.time(), source, name, status, elapsed))
                db.execute('DELETE FROM tasks WHERE rowid <= (SELECT MAX(rowid)-200 FROM tasks)')
        except sqlite3.Error:
            pass

    def recent(self):
        if not self.path or not Path(self.path).exists():
            return []
        try:
            with closing(sqlite3.connect(self.path)) as db:
                return [f'{source}: {name} — {status} ({ms} ms)' for source,name,status,ms in
                        db.execute('SELECT source,name,status,ms FROM tasks ORDER BY rowid DESC LIMIT 8')]
        except sqlite3.Error:
            return []


class Orchestrator:
    def __init__(self, brain, planner, executor, journal=None):
        self.brain = brain
        self.local = planner
        self.planner = TaskPlanner(brain, planner)
        self.executor = executor
        self.journal = TaskJournal(journal)
        self.context = {}
        self.jobs = {}
        self.lock = threading.RLock()

    def status(self, token, cancel=False):
        with self.lock:
            job = self.jobs.get(token)
            if not job:
                return {'running':False}
            if cancel:
                job['stop'].set()
            return {'running':True, 'stage':job['stage']}

    def _remember(self, key, **context):
        with self.lock:
            self.context[key] = (time.monotonic(), context)
            if len(self.context) > 64:
                self.context.pop(min(self.context, key=lambda k:self.context[k][0]))

    def _plan(self, text, source, key, pending):
        with self.lock:
            ts, prev = self.context.get(key, (0, {}))
        if time.monotonic() - ts > 150:
            prev = {}
        q = repair(text)
        if re.fullmatch(r'(?:cancel|never mind|nevermind|stop)[.!]?', q, re.I):
            self._remember(key)
            return None, 'Cancelled.'
        apple = apple_intent(q)
        if prev.get('apple') and apple is None:
            self._remember(key)
            if not re.match(r'^(?:open|launch|check|search|what|how|why|delete|run|close|start)\b', q, re.I) and not youtube_intent(q):
                apple = ('playlist', playlist_name(re.sub(r'^play ', '', q, flags=re.I)))
        if apple:
            self._remember(key)
            kind, title = apple
            params = {'application': 'Apple Music'}
            if kind == 'playlist':
                if not title or len(title) > 100 or contains_secret(title):
                    self._remember(key, apple=True)
                    return None, APPLE_QUESTION
                params['playlist'] = title
            return self.local._build('installed_launch', params, source)
        if re.fullmatch(r'(?:show |list )?(?:recent tasks|task history)[.?]?', q, re.I):
            return self.local._build('task_history', {}, source)
        if re.fullmatch(r'(?:run |check |show )?(?:spidey |project )?(?:test suite|tests|git status|project status)[.?]?', q, re.I):
            return self.local._build('project_test' if 'test' in q.lower() else 'project_status', {}, source)
        if re.fullmatch(r'(?:(?:please|can you|could you) )?(?:open|go to|launch|start) (?:the )?'
                        r'(?:(?:google )?chrome[,\s]+(?:(?:and|then) )*(?:go to|open|visit) (?:the )?)?'
                        r'you\s*tube(?: (?:in|using) (?:google )?chrome)?[.!?]*', q, re.I):
            self._remember(key)
            return self.local._build('youtube_home', {}, source)
        local_play = LOCAL_PLAY.fullmatch(q)
        if local_play:
            title = local_play[1] or local_play[2] or 'it'
            if title.lower() in ('it', 'that', 'this', 'the song'):
                title = prev.get('last', '')
                title = re.sub(r'\s+(?:video song|official video|song|music video)$', '', title, flags=re.I)
                title = re.sub(r'^the\s+', '', title, flags=re.I)
            if not title or contains_secret(title):
                return None, 'Tell me the local filename, for example “play my copy of Evening Walk”.'
            return self.local._build('local_media', {'title': title.strip(' "“”')}, source)
        yt = youtube_intent(q)
        if prev.get('awaiting') and yt is None:
            self._remember(key)
            if not re.match(r'^(?:open|delete|move|run|close|start|check|launch|inspect|what|how|why)\b', q, re.I):
                yt = (re.sub(r'^(?:play|search for|find) ', '', q, flags=re.I).strip(' ".'), prev['play'], prev['music'])
        if RESULT_FOLLOWUP.fullmatch(q):
            if not prev.get('last'):
                if re.search(r'\b(first|top|1st|song|video|youtube)\b', q, re.I):
                    return None, 'I don’t have a recent YouTube result in this conversation. What should I search for?'
            elif prev.get('music') or MUSIC.search(q):
                title = prev.get('first_title')
                return None, (f'The first matching result was “{title}”. ' if title else '') + MUSIC_NOTICE
            else:
                yt = (prev['last'], True, False)
        if yt:
            query, play, music = yt
            if not query:
                self._remember(key, awaiting=True, play=play, music=music)
                return None, SONG_QUESTION if music and source == 'voice' else YOUTUBE_QUESTION
            if contains_secret(query):
                return None, 'Please remove private credentials from the search.'
            music = bool(music or MUSIC.search(query))
            pending.update(last=query, music=music)
            first = bool(re.search(r'\b(?:first|top|1st) (?:one|result|video|match)\b', q, re.I))
            return self.local._build('youtube_task', {'query':query, 'play':play and not music, 'first':first}, source)
        if re.match(r'^(?:agent[: ,]|plan (?:and (?:do|execute) |this)|help me (?:set up|prepare|organize|open)|get (?:my|the) .* ready)', q, re.I):
            return self.planner.propose(q, source)
        req, error = self.local.plan(q, requested_by=source)
        if not req and not error and re.match(r'^(?:could you|would you|please) (?:bring up|pull up|look for|start up|find me|show me|launch)', q, re.I):
            return self.planner.propose(q, source)
        return req, error

    def confirm(self, action_id, parameters, provider, source, cancelled=lambda: False):
        job = {'stage':'Checking confirmation', 'stop':threading.Event()}
        with self.lock:
            if action_id in self.jobs:
                return ActionResult(False, action_id, 'confirmation', 'failed', 'Already running.')
            self.jobs[action_id] = job
        start = time.monotonic()
        try:
            with self.executor.task_scope(lambda: job['stop'].is_set() or cancelled(),
                                          lambda step: job.update(stage=step)):
                result = self.executor.confirm_and_execute(action_id, parameters, provider)
            self.journal.record(source, result.action_name, result.status, round(1000*(time.monotonic()-start)))
            return result
        finally:
            with self.lock:
                self.jobs.pop(action_id, None)

    def route(self, text, source, session='default', token='', cancelled=lambda: False):
        key = (source, str(session)[:96])
        token = token or uuid.uuid4().hex
        job = {'stage':'Planning', 'stop':threading.Event()}
        with self.lock:
            if token in self.jobs:
                return None, 'That request is already running.', None
            self.jobs[token] = job
        start = time.monotonic()

        def stopped():
            return job['stop'].is_set() or cancelled()

        def progress(message):
            job['stage'] = message

        try:
            pending = {}
            req, error = self._plan(text, source, key, pending)
            if not req:
                return None, error, None
            if stopped():
                return None, 'Cancelled.', None
            provider = self.brain.manager.preferred_provider or 'openai'
            progress(req.action_name.replace('_',' '))
            if req.action_name == 'task_history':
                result = ActionResult(True, req.action_id, 'task_history', 'completed', 'Recent desktop tasks',
                                      data={'items':self.journal.recent()})
            else:
                with self.executor.task_scope(stopped, progress):
                    result = self.executor.execute_request(req, active_provider_id=provider)
            if pending and result.ok:
                pending['first_title'] = result.data.get('first_title')
                self._remember(key, **pending)
                if pending['music']:
                    result.message += ' ' + MUSIC_NOTICE
            self.journal.record(source, req.action_name, result.status, round(1000*(time.monotonic()-start)))
            return req, error, result
        finally:
            with self.lock:
                self.jobs.pop(token, None)
