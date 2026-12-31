(function () {
  'use strict';

  const PREFS_KEY = 'spidey_prefs_v4';
  const CONVS_KEY = 'spidey_convs_v3';

  const defaultPrefs = {
    assistantName: 'SPIDEY',
    userName: 'Ashwin',
    micLang: 'local',
    replyLang: 'en',
    detail: 'brief',
    responseMode: 'fast',
    webSearch: true,
    toolsEnabled: true,
    readAloud: false,
    speechRate: 1.0,
    voiceURI: '',
    animIntensity: 'balanced',
    reducedMotion: window.matchMedia?.('(prefers-reduced-motion: reduce)').matches || false,
  };

  function loadJson(key, fallback) {
    try {
      const raw = localStorage.getItem(key);
      return raw ? JSON.parse(raw) : fallback;
    } catch {
      return fallback;
    }
  }

  function saveJson(key, val) {
    try {
      localStorage.setItem(key, JSON.stringify(val));
    } catch {
      // Ignore storage quota errors
    }
  }

  const prefs = { ...defaultPrefs, ...loadJson(PREFS_KEY, {}) };
  if (prefs.userName === 'Anbu') {
    prefs.userName = 'Ashwin';
    saveJson(PREFS_KEY, prefs);
  }

  let conversations = loadJson(CONVS_KEY, []);
  if (!Array.isArray(conversations)) conversations = [];
  let activeConvId = conversations[0]?.id || null;

  let activeAbort = null;
  let recognition = null;
  let isListening = false;
  let userScrolledUp = false;
  let attachedFile = null; // { name, content }
  let serverStatus = { ok: true, provider: 'Gemini', provider_id: 'gemini', model: 'MODE_LABEL', status_label: 'Connected' };

  const el = (id) => document.getElementById(id);
  const appShell = el('app-shell');
  const mainStage = el('main-stage');
  const chatFeed = el('chat-feed');
  const chatFeedInner = el('chat-feed-inner');
  const qInput = el('q');
  const sendBtn = el('ask');
  const micBtn = el('talk');
  const stopGenBtn = el('stop-gen-btn');
  const coreStateText = el('core-state-text');
  const compactCoreLabel = el('compact-core-label');

  const spiderMount = el('spider-core-mount');
  const mainCore = spiderMount
    ? new window.SpideyCore3D(spiderMount, {
        intensity: prefs.animIntensity,
        reducedMotion: prefs.reducedMotion,
      })
    : { setState() {}, setOptions() {}, setAudioLevel() {} };
  const compactCore = new window.SpideyCore(el('compact-core-canvas'), {
    compact: true,
    intensity: prefs.animIntensity,
    reducedMotion: prefs.reducedMotion,
  });

  function setCoreState(state, message = '') {
    mainCore.setState(state);
    compactCore.setState(state);

    const labels = {
      IDLE: '',
      LISTENING: 'Listening...',
      THINKING: 'Thinking...',
      SPEAKING: 'Speaking...',
      ERROR: message || 'Connection or speech error.',
    };
    const text = message || labels[state] || '';
    if (coreStateText) {
      coreStateText.textContent = text;
      coreStateText.classList.toggle('error', state === 'ERROR');
    }
    compactCoreLabel.textContent = text ? `${prefs.assistantName} · ${text}` : `${prefs.assistantName} · Ready`;
    compactCoreLabel.classList.toggle('active', state !== 'IDLE');
  }

  function updateGreeting() {
    const titleEl = el('greeting-title');
    if (!titleEl) return;
    const hr = new Date().getHours();
    const part = hr < 12 ? 'Good morning' : hr < 17 ? 'Good afternoon' : 'Good evening';
    titleEl.innerHTML = '';
    titleEl.appendChild(document.createTextNode(`${part}, `));
    const span = document.createElement('span');
    span.id = 'greeting-name';
    span.textContent = prefs.userName || 'Ashwin';
    titleEl.appendChild(span);
    titleEl.appendChild(document.createTextNode(' 👋'));
  }

  function applyPrefsToUI() {
    el('sidebar-brand-name').textContent = prefs.assistantName || 'SPIDEY';
    el('toggle-web-search').checked = prefs.webSearch !== false;
    el('toggle-tools').checked = prefs.toolsEnabled !== false;
    document.querySelectorAll('.mode-pill').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.mode === prefs.responseMode);
    });
    mainCore.setOptions({ intensity: prefs.animIntensity, reducedMotion: prefs.reducedMotion });
    compactCore.setOptions({ intensity: prefs.animIntensity, reducedMotion: prefs.reducedMotion });
    updateGreeting();
  }

  function getActiveConv() {
    return conversations.find((c) => c.id === activeConvId) || null;
  }

  function createConversation(initialTitle = 'New Conversation') {
    live?.end();
    const conv = {
      id: 'conv_' + Date.now() + '_' + Math.random().toString(36).slice(2, 6),
      title: initialTitle,
      updatedAt: Date.now(),
      messages: [],
    };
    conversations.unshift(conv);
    activeConvId = conv.id;
    saveJson(CONVS_KEY, conversations);
    renderConversationList();
    renderActiveConversation();
    return conv;
  }

  function switchView(viewName) {
    if (viewName !== 'chat') live?.end();
    document.querySelectorAll('.nav-item[data-view]').forEach((b) => {
      b.classList.toggle('active', b.dataset.view === viewName);
    });
    document.querySelectorAll('.console-view').forEach((v) => {
      const match = v.id === `view-${viewName}`;
      v.hidden = !match;
      v.classList.toggle('active', match);
    });
    if (viewName === 'history') renderConversationList();
    if (viewName === 'memory') renderMemorySummary();
    if (viewName === 'files') renderFilesView();
    appShell.classList.remove('mobile-drawer-open');
  }

  function renderMemorySummary() {
    const box = el('memory-summary-box');
    if (!box) return;
    const conv = getActiveConv();
    const recent = (conv?.messages || []).filter((m) => !m.loading && m.text).slice(-6);
    if (!recent.length) {
      box.textContent = 'No active conversation context in memory yet.';
      return;
    }
    box.textContent = recent.map((m) => `${m.role.toUpperCase()}: ${m.text.slice(0, 180)}`).join('\n\n');
  }

  function renderFilesView() {
    const empty = el('files-list-empty');
    const box = el('files-preview-box');
    if (!attachedFile) {
      empty.hidden = false;
      box.hidden = true;
      box.textContent = '';
    } else {
      empty.hidden = true;
      box.hidden = false;
      box.textContent = `${attachedFile.name} (${attachedFile.content.length} chars)\n\n${attachedFile.content.slice(0, 1200)}`;
    }
  }

  function renderConversationList() {
    const list = el('conversation-list');
    if (!list) return;
    const query = (el('search-conv-input')?.value || '').trim().toLowerCase();
    list.innerHTML = '';

    const filtered = conversations.filter((c) => {
      if (!query) return true;
      return c.title.toLowerCase().includes(query) || c.messages.some((m) => m.text.toLowerCase().includes(query));
    });

    if (filtered.length === 0) {
      const empty = document.createElement('div');
      empty.className = 'sub-panel-note';
      empty.textContent = query ? 'No matching conversations.' : 'No recent conversations.';
      list.appendChild(empty);
      return;
    }

    for (const conv of filtered) {
      const item = document.createElement('div');
      item.className = 'conv-item' + (conv.id === activeConvId ? ' active' : '');
      item.setAttribute('role', 'listitem');

      const titleBtn = document.createElement('button');
      titleBtn.type = 'button';
      titleBtn.className = 'conv-title';
      titleBtn.textContent = conv.title;
      titleBtn.onclick = () => {
        live?.end();
        activeConvId = conv.id;
        renderActiveConversation();
        switchView('chat');
      };

      const delBtn = document.createElement('button');
      delBtn.type = 'button';
      delBtn.className = 'conv-del';
      delBtn.title = 'Delete conversation';
      delBtn.setAttribute('aria-label', `Delete ${conv.title}`);
      delBtn.textContent = '✕';
      delBtn.onclick = (e) => {
        e.stopPropagation();
        live?.end();
        conversations = conversations.filter((c) => c.id !== conv.id);
        if (activeConvId === conv.id) activeConvId = conversations[0]?.id || null;
        saveJson(CONVS_KEY, conversations);
        renderConversationList();
        renderActiveConversation();
      };

      item.append(titleBtn, delBtn);
      list.appendChild(item);
    }
  }

  function createSpiderAvatarSvg() {
    return `<svg width="18" height="18" viewBox="0 0 32 32" fill="none" aria-hidden="true">
      <path d="M16 7L20 11L18 15H14L12 11L16 7Z" fill="#FF304F"/>
      <path d="M16 15L21 20L16 27L11 20L16 15Z" fill="#11182A" stroke="#FF304F" stroke-width="1.5"/>
      <path d="M12 12L5 7M12 14L4 14M12 17L5 23M13 19L8 27M20 12L27 7M20 14L28 14M20 17L27 23M19 19L24 27" stroke="#FF304F" stroke-width="1.5" stroke-linecap="round"/>
    </svg>`;
  }

  function buildMessageRow(msg, canRegenerate, animate = false) {
    const row = document.createElement('div');
    row.className = `msg-row ${msg.role}` + (animate ? ' msg-enter' : '');

    if (msg.role === 'assistant') {
      const avatar = document.createElement('div');
      avatar.className = 'msg-avatar';
      avatar.innerHTML = createSpiderAvatarSvg();
      row.appendChild(avatar);
    }

    const bubble = document.createElement('div');
    bubble.className = 'msg-bubble';
    row.appendChild(bubble);
    populateMessageBubble(bubble, msg, canRegenerate);
    return row;
  }

  function populateMessageBubble(bubble, msg, canRegenerate) {
    if (msg.role === 'user') {
      bubble.textContent = msg.text;
      return;
    }
    if (msg.loading) {
      bubble.innerHTML = '<div class="typing-dots" aria-label="Thinking"><span></span><span></span><span></span></div>';
      return;
    }

    const body = document.createElement('div');
    body.className = 'msg-body';
    const confirmPrefix = '[[SPIDEY_CONFIRM:';
    if (msg.provider === 'WindowsAgent' && msg.text && msg.text.startsWith(confirmPrefix) && msg.text.endsWith(']]')) {
      try {
        const pc = JSON.parse(msg.text.slice(confirmPrefix.length, -2));
        const card = document.createElement('div');
        card.className = 'win-confirm-card';
        const head = document.createElement('div');
        head.className = 'win-confirm-head';
        const title = document.createElement('span');
        title.style.whiteSpace = 'pre-line';
        title.textContent = pc.description || `Confirm ${pc.action_name}`;
        const badge = document.createElement('span');
        badge.className = 'win-risk-badge';
        badge.textContent = `${pc.risk_level || 'medium'} risk`;
        head.append(title, badge);
        card.appendChild(head);

        if (Array.isArray(pc.affected_paths) && pc.affected_paths.length) {
          const paths = document.createElement('div');
          paths.className = 'win-confirm-meta';
          paths.textContent = `Path(s): ${pc.affected_paths.join(', ')}`;
          card.appendChild(paths);
        }
        if (pc.destination) {
          const dest = document.createElement('div');
          dest.className = 'win-confirm-meta';
          dest.textContent = `Destination: ${pc.destination}`;
          card.appendChild(dest);
        }

        const btns = document.createElement('div');
        btns.className = 'win-confirm-btns';
        const okBtn = document.createElement('button');
        okBtn.type = 'button';
        okBtn.className = 'new-chat-pill';
        okBtn.textContent = 'Confirm';
        const cancelBtn = document.createElement('button');
        cancelBtn.type = 'button';
        cancelBtn.className = 'danger-btn';
        cancelBtn.textContent = 'Cancel';

        okBtn.onclick = async () => {
          okBtn.disabled = true;
          cancelBtn.disabled = true;
          if (['planned_task', 'navigate_ui'].includes(pc.action_name)) {
            cancelBtn.disabled = false;
            cancelBtn.textContent = 'Stop plan';
            cancelBtn.onclick = () => {
              cancelBtn.disabled = true;
              fetch('/task/status', {method: 'POST', headers: {'Content-Type':'application/json'},
                body: JSON.stringify({task_id: pc.action_id, cancel: true})}).catch(() => {});
            };
          }
          okBtn.textContent = 'Running…';
          const r = await fetch('/windows/action', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'confirm', action_id: pc.action_id, parameters: pc.parameters }),
          }).catch(() => null);
          const data = r && r.ok ? await r.json() : { message: 'Confirmation request failed.' };
          msg.text = data.message || 'Done.';
          if (Array.isArray(data.data?.items)) {
            msg.text += '\n\n' + data.data.items.map(label => '- ' + label).join('\n');
          }
          saveJson(CONVS_KEY, conversations);
          populateMessageBubble(bubble, msg, canRegenerate);
        };
        cancelBtn.onclick = async () => {
          okBtn.disabled = true;
          cancelBtn.disabled = true;
          await fetch('/windows/action', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'cancel', action_id: pc.action_id }),
          }).catch(() => null);
          msg.text = 'Action cancelled.';
          saveJson(CONVS_KEY, conversations);
          populateMessageBubble(bubble, msg, canRegenerate);
        };
        btns.append(okBtn, cancelBtn);
        card.appendChild(btns);
        body.appendChild(card);
      } catch {
        body.innerHTML = window.SpideyMarkdown.render(msg.text);
      }
    } else if (msg.provider === 'WindowsAgent' && ['inspect_ui', 'read_ui', 'list_apps'].includes(msg.model)) {
      body.style.whiteSpace = 'pre-wrap';
      body.textContent = msg.text;
    } else {
      body.innerHTML = window.SpideyMarkdown.render(msg.text);
    }

    body.querySelectorAll('.md-copy-code').forEach((btn) => {
      btn.onclick = () => {
        const pre = btn.closest('.md-code-wrap')?.querySelector('pre');
        if (!pre) return;
        navigator.clipboard?.writeText(pre.textContent || '');
        btn.textContent = 'Copied';
        setTimeout(() => { btn.textContent = 'Copy code'; }, 1500);
      };
    });

    const actions = document.createElement('div');
    actions.className = 'msg-actions';

    const copyBtn = document.createElement('button');
    copyBtn.type = 'button';
    copyBtn.className = 'msg-act-btn';
    copyBtn.textContent = 'Copy';
    copyBtn.onclick = () => {
      navigator.clipboard?.writeText(msg.text);
      copyBtn.textContent = 'Copied';
      setTimeout(() => { copyBtn.textContent = 'Copy'; }, 1500);
    };

    const speakBtn = document.createElement('button');
    speakBtn.type = 'button';
    speakBtn.className = 'msg-act-btn';
    speakBtn.textContent = 'Read aloud';
    speakBtn.onclick = () => speakText(msg.text, msg.lang || prefs.replyLang);

    const stopSpeakBtn = document.createElement('button');
    stopSpeakBtn.type = 'button';
    stopSpeakBtn.className = 'msg-act-btn';
    stopSpeakBtn.textContent = 'Stop';
    stopSpeakBtn.onclick = stopSpeaking;

    actions.append(copyBtn, speakBtn, stopSpeakBtn);

    if (canRegenerate) {
      const regenBtn = document.createElement('button');
      regenBtn.type = 'button';
      regenBtn.className = 'msg-act-btn';
      regenBtn.textContent = 'Regenerate';
      regenBtn.onclick = () => regenerateLast();
      actions.appendChild(regenBtn);
    }

    if (msg.provider) {
      const provTag = document.createElement('span');
      provTag.className = 'msg-provider-tag';
      provTag.textContent = msg.model ? `${msg.provider} · ${msg.model}` : msg.provider;
      actions.appendChild(provTag);
    }

    bubble.replaceChildren(body, actions);
  }

  function renderActiveConversation() {
    const conv = getActiveConv();
    const hasMessages = Boolean(conv && conv.messages.length > 0);
    mainStage.classList.toggle('has-messages', hasMessages);
    chatFeedInner.innerHTML = '';

    if (!hasMessages) return;

    conv.messages.forEach((msg, index) => {
      const canRegen = msg.role === 'assistant' && index === conv.messages.length - 1 && index > 0 && conv.messages[index - 1]?.role === 'user';
      chatFeedInner.appendChild(buildMessageRow(msg, canRegen, false));
    });

    if (!userScrolledUp) {
      chatFeed.scrollTop = chatFeed.scrollHeight;
    }
  }

  const jumpBottomBtn = el('jump-bottom-btn');

  chatFeed.addEventListener('scroll', () => {
    const distFromBottom = chatFeed.scrollHeight - chatFeed.scrollTop - chatFeed.clientHeight;
    userScrolledUp = distFromBottom > 80;
    if (jumpBottomBtn) jumpBottomBtn.hidden = !userScrolledUp;
  }, { passive: true });

  jumpBottomBtn?.addEventListener('click', () => {
    userScrolledUp = false;
    chatFeed.scrollTo({ top: chatFeed.scrollHeight, behavior: 'smooth' });
    jumpBottomBtn.hidden = true;
  });

  // Speech Synthesis
  let speechRequest = null;
  let speechAudio = null;
  function stopSpeaking() {
    speechRequest?.abort();
    speechRequest = null;
    if (speechAudio) {
      speechAudio.pause();
      URL.revokeObjectURL(speechAudio.src);
      speechAudio = null;
    }
    window.speechSynthesis?.cancel();
    if (!isListening && !activeAbort) setCoreState('IDLE');
  }

  async function speakText(text, lang) {
    if (!text) return;
    stopSpeaking();
    if (!prefs.voiceURI) {
      const request = new AbortController();
      speechRequest = request;
      setCoreState('SPEAKING');
      try {
        const parts = text.match(/[\s\S]{1,480}(?:[.!?]\s+|$)|[\s\S]{1,480}/g) || [];
        for (const part of parts) {
          const res = await fetch('/voice/speech', {
            method: 'POST', headers: {'Content-Type':'application/json'},
            signal: request.signal, body: JSON.stringify({text:part}),
          });
          if (!res.ok) throw new Error('Speech unavailable');
          const blob = await res.blob();
          if (request.signal.aborted) return;
          const url = URL.createObjectURL(blob);
          const player = speechAudio = new Audio(url);
          player.playbackRate = Number(prefs.speechRate) || 1;
          try {
            await new Promise((resolve, reject) => {
              request.signal.addEventListener('abort', resolve, {once:true});
              player.onended = resolve;
              player.onerror = reject;
              player.play().catch(reject);
            });
          } finally {
            URL.revokeObjectURL(url);
            if (speechAudio === player) speechAudio = null;
          }
          if (request.signal.aborted) return;
        }
        setCoreState('IDLE');
        return;
      } catch {
        if (request.signal.aborted) return;
        setCoreState('IDLE');
      }
    }
    if (!window.speechSynthesis) return;
    const clean = text.replace(/```[\s\S]*?```/g, 'Code block.').replace(/[*#`>]/g, '');
    const utter = new SpeechSynthesisUtterance(clean);
    utter.lang = lang === 'ta' ? 'ta-IN' : 'en-IN';
    utter.rate = Number(prefs.speechRate) || 1.0;

    if (prefs.voiceURI) {
      const match = window.speechSynthesis.getVoices().find((v) => v.voiceURI === prefs.voiceURI);
      if (match) utter.voice = match;
    }

    utter.onstart = () => setCoreState('SPEAKING');
    utter.onboundary = () => mainCore.pulseSpeech(0.9);
    utter.onend = () => setCoreState('IDLE');
    utter.onerror = () => setCoreState('IDLE');

    window.speechSynthesis.speak(utter);
  }

  function populateVoices() {
    const sel = el('set-voice-uri');
    if (!sel || !window.speechSynthesis) return;
    const voices = window.speechSynthesis.getVoices();
    sel.innerHTML = '<option value="">Spidey voice (local)</option>';
    for (const v of voices) {
      const opt = document.createElement('option');
      opt.value = v.voiceURI;
      opt.textContent = `${v.name} (${v.lang})`;
      if (v.voiceURI === prefs.voiceURI) opt.selected = true;
      sel.appendChild(opt);
    }
  }

  if (window.speechSynthesis) {
    populateVoices();
    window.speechSynthesis.onvoiceschanged = populateVoices;
  }

  // Speech Recognition
  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  let localMic = null;
  async function dictateLocally() {
    const session = activeConvId;
    let stream, context, timer, node;
    const chunks = [];
    let voiced = 0, quiet = 0, finish;
    const done = new Promise(resolve => { finish = resolve; });
    const job = {cancelled: false, stop: () => finish()};
    localMic = job;
    const cancel = () => { job.cancelled = true; finish(); };
    const escape = e => { if (e.key === 'Escape') cancel(); };
    const hidden = () => { if (document.hidden) cancel(); };
    const release = () => {
      clearTimeout(timer);
      if (node) node.port.onmessage = null;
      stream?.getTracks().forEach(track => track.stop());
      if (context && context.state !== 'closed') context.close().catch(() => {});
      context = null;
      isListening = false;
      micBtn.classList.remove('listening');
      mainCore.setAudioLevel(0);
    };
    window.addEventListener('pagehide', cancel);
    document.addEventListener('visibilitychange', hidden);
    window.addEventListener('keydown', escape);
    try {
      stopSpeaking();
      setCoreState('LISTENING', 'Waiting for microphone…');
      context = new AudioContext({sampleRate: 16000});
      await context.audioWorklet.addModule('/mic.js');
      if (job.cancelled) return;
      stream = await navigator.mediaDevices.getUserMedia({audio: {channelCount: 1}});
      if (job.cancelled) return;
      await context.resume();
      node = new AudioWorkletNode(context, 'spidey-capture');
      node.port.onmessage = ({data}) => {
        chunks.push(data);
        const level = Math.sqrt(data.reduce((sum, v) => sum + v*v, 0) / data.length) / 32768;
        mainCore.setAudioLevel(Math.min(1, level * 12));
        if (level > 0.008) { voiced++; quiet = 0; } else quiet++;
        if ((voiced >= 2 && quiet >= 11) || chunks.length >= 200) finish();
      };
      context.createMediaStreamSource(stream).connect(node).connect(context.destination);
      timer = setTimeout(finish, 20000);
      isListening = true;
      micBtn.classList.add('listening');
      setCoreState('LISTENING', 'Listening locally · click to finish · Esc to cancel');
      await done;
      release();
      if (job.cancelled || session !== activeConvId) return;
      if (!chunks.length || !voiced) throw new Error('No speech detected. Try again.');
      setCoreState('THINKING', 'Transcribing locally…');
      const res = await fetch('/voice/transcribe', {method:'POST',
        headers:{'Content-Type':'application/octet-stream'}, body:new Blob(chunks.slice(0, 200))});
      if (!res.ok) throw new Error(res.status === 429 ? 'Another transcription is running.' : 'Local dictation failed.');
      const result = await res.json();
      if (job.cancelled || session !== activeConvId) return;
      if (!result.ok) throw new Error('No transcript. Check the voice model and try again.');
      qInput.value = [qInput.value.trimEnd(), result.text].filter(Boolean).join(' ');
      autoResizeInput();
      qInput.focus();
    } catch (error) {
      if (!job.cancelled) setCoreState('ERROR', error.name === 'NotAllowedError'
        ? 'Allow microphone access to dictate.' : error.message);
    } finally {
      release();
      window.removeEventListener('pagehide', cancel);
      document.removeEventListener('visibilitychange', hidden);
      window.removeEventListener('keydown', escape);
      localMic = null;
      if (!activeAbort && !coreStateText.classList.contains('error')) setCoreState('IDLE');
    }
  }

  function startDictation() {
    if (localMic) return localMic.stop();
    if (prefs.micLang === 'local') return dictateLocally();
    if (!SpeechRec) {
      setCoreState('ERROR', 'Voice dictation is unavailable in this browser. Try Chrome or type instead.');
      return;
    }
    if (isListening && recognition) {
      recognition.stop();
      return;
    }
    stopSpeaking();

    recognition = new SpeechRec();
    recognition.lang = prefs.micLang || 'en-IN';
    recognition.interimResults = true;

    recognition.onstart = () => {
      isListening = true;
      micBtn.classList.add('listening');
      setCoreState('LISTENING');
    };

    recognition.onresult = (e) => {
      let transcript = '';
      for (let i = 0; i < e.results.length; i++) transcript += e.results[i][0].transcript;
      qInput.value = transcript;
      autoResizeInput();
      mainCore.setAudioLevel(0.65);
    };

    recognition.onerror = (e) => {
      isListening = false;
      micBtn.classList.remove('listening');
      setCoreState('ERROR', `Dictation error: ${e.error}`);
    };

    recognition.onend = () => {
      isListening = false;
      micBtn.classList.remove('listening');
      mainCore.setAudioLevel(0);
      if (!activeAbort && !coreStateText.classList.contains('error')) setCoreState('IDLE');
    };

    recognition.start();
  }

  micBtn.onclick = startDictation;

  const live = window.createLiveVoice({
    prepare() {
      if (localMic || isListening || activeAbort || attachedFile) return false;
      stopSpeaking();
      if (!getActiveConv()) createConversation();
      switchView('chat');
      return true;
    },
    state: setCoreState,
    send: (text, turn) => sendMessage(text, turn),
    interrupt() { activeAbort?.abort(); stopSpeaking(); },
    rate: () => Number(prefs.speechRate) || 1,
  });

  // Send / Ask Backend
  async function sendMessage(overrideText = null, turn = null) {
    if (!turn && live.active) live.end();
    const rawText = (overrideText !== null ? overrideText : qInput.value).trim();
    if (!rawText || activeAbort || localMic) return;

    const hasAttachment = Boolean(attachedFile && overrideText === null);
    const text = hasAttachment
      ? `[Attached file: ${attachedFile.name}]\n\`\`\`\n${attachedFile.content}\n\`\`\`\n\n${rawText}`
      : rawText;

    stopSpeaking();
    userScrolledUp = false;
    switchView('chat');

    let conv = getActiveConv();
    if (!conv) conv = createConversation(rawText.slice(0, 42));
    else if (conv.messages.length === 0) conv.title = rawText.slice(0, 42);

    const userMsg = { role: 'user', text: rawText };
    conv.messages.push(userMsg);
    conv.updatedAt = Date.now();
    if (overrideText === null) {
      qInput.value = '';
      autoResizeInput();
      attachedFile = null;
      el('attached-file-bar').hidden = true;
    }

    mainStage.classList.add('has-messages');

    const history = conv.messages
      .slice(0, -1)
      .filter((m) => !m.loading && m.text && !m.desktopCommand && m.provider !== 'WindowsAgent')
      .slice(-6)
      .map((m) => ({ role: m.role, text: m.text }));

    const loadingMsg = { role: 'assistant', text: '', loading: true, lang: prefs.replyLang };
    conv.messages.push(loadingMsg);
    saveJson(CONVS_KEY, conversations);

    chatFeedInner.appendChild(buildMessageRow(userMsg, false, true));
    const assistantRow = buildMessageRow(loadingMsg, false, true);
    const assistantBubble = assistantRow.querySelector('.msg-bubble');
    chatFeedInner.appendChild(assistantRow);
    if (!userScrolledUp) chatFeed.scrollTop = chatFeed.scrollHeight;

    activeAbort = new AbortController();
    const controller = activeAbort;
    const task_id = crypto.randomUUID();
    const taskStatus = cancel => fetch('/task/status', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({task_id, cancel}),
    }).then(res => res.json()).catch(() => null);
    controller.signal.addEventListener('abort', () => taskStatus(true), {once: true});
    const progressTimer = setInterval(async () => {
      const info = await taskStatus(false);
      if (info?.running && activeAbort === controller && !controller.signal.aborted)
        coreStateText.textContent = info.stage;
      if (!info?.running) clearInterval(progressTimer);
    }, 800);
    sendBtn.disabled = true;
    stopGenBtn.classList.add('visible');
    setCoreState('THINKING');

    try {
      const res = await fetch('/ask_stream', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          q: text, task_id, session: conv.id,
          lang: prefs.replyLang,
          detail: !turn && (prefs.responseMode === 'deep' || prefs.detail === 'detailed'),
          mode: turn ? 'fast' : prefs.responseMode,
          spoken: Boolean(turn),
          web_search: hasAttachment || prefs.webSearch === false ? false : null,
          tools: !hasAttachment && prefs.toolsEnabled !== false,
          has_attachment: hasAttachment,
          history,
        }),
        signal: activeAbort.signal,
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);

      const usedProvider = res.headers.get('X-Spidey-Provider') || '';
      const usedModel = res.headers.get('X-Spidey-Model') || '';
      if (usedProvider) {
        loadingMsg.provider = usedProvider;
        loadingMsg.model = usedModel;
        if (usedProvider === 'WindowsAgent') userMsg.desktopCommand = true;
        // A tool reply or fallback describes this message, not the selected provider.
      }

      if (res.body && res.body.getReader) {
        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let accumulated = '';
        let streamBodyEl = null;
        let rafPending = false;
        const request = activeAbort;

        const flushStreamDom = () => {
          rafPending = false;
          if (!accumulated || request !== activeAbort) return;
          loadingMsg.loading = false;
          loadingMsg.text = accumulated;
          if (!streamBodyEl && assistantBubble) {
            streamBodyEl = document.createElement('div');
            streamBodyEl.className = 'msg-body';
            assistantBubble.replaceChildren(streamBodyEl);
          }
          if (streamBodyEl && usedProvider === 'WindowsAgent') streamBodyEl.textContent = accumulated;
          else if (streamBodyEl) streamBodyEl.innerHTML = window.SpideyMarkdown.render(accumulated);
          if (!userScrolledUp) chatFeed.scrollTop = chatFeed.scrollHeight;
        };

        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          accumulated += decoder.decode(value, { stream: true });
          if (turn && usedProvider !== 'WindowsAgent') turn.feed(accumulated);
          if (accumulated && !rafPending) {
            rafPending = true;
            requestAnimationFrame(flushStreamDom);
          }
        }
        accumulated += decoder.decode();
        flushStreamDom();
        loadingMsg.loading = false;
        loadingMsg.text = accumulated || 'No response received.';
      } else {
        loadingMsg.loading = false;
        loadingMsg.text = await res.text();
      }
      if (turn) turn.feed(loadingMsg.text, true);
      else setCoreState('IDLE');
    } catch (err) {
      loadingMsg.loading = false;
      if (err.name === 'AbortError') {
        loadingMsg.text = loadingMsg.text ? `${loadingMsg.text}\n\n[Stopped]` : 'Response stopped.';
        setCoreState('IDLE');
      } else {
        loadingMsg.text = 'Request failed. Check the local server.';
        setCoreState('ERROR', 'Request failed. Check the local server.');
      }
    } finally {
      clearInterval(progressTimer);
      activeAbort = null;
      sendBtn.disabled = false;
      stopGenBtn.classList.remove('visible');
      conv.updatedAt = Date.now();
      saveJson(CONVS_KEY, conversations);
      if (assistantBubble) populateMessageBubble(assistantBubble, loadingMsg, true);
      if (!userScrolledUp) chatFeed.scrollTop = chatFeed.scrollHeight;

      if (!turn && !controller.signal.aborted && prefs.readAloud && loadingMsg.text && loadingMsg.text !== 'Response stopped.'
          && !loadingMsg.text.startsWith('[[SPIDEY_CONFIRM:')) {
        speakText(loadingMsg.text, loadingMsg.lang);
      }
    }
  }

  function regenerateLast() {
    const conv = getActiveConv();
    if (!conv || conv.messages.length < 2 || activeAbort) return;
    const lastUser = conv.messages[conv.messages.length - 2];
    if (lastUser?.role !== 'user') return;
    conv.messages.splice(conv.messages.length - 2, 2);
    if (chatFeedInner.lastElementChild) chatFeedInner.lastElementChild.remove();
    if (chatFeedInner.lastElementChild) chatFeedInner.lastElementChild.remove();
    saveJson(CONVS_KEY, conversations);
    sendMessage(lastUser.text);
  }

  stopGenBtn.onclick = () => { if (live.active) live.interrupt(); else activeAbort?.abort(); };
  sendBtn.onclick = () => sendMessage();

  function autoResizeInput() {
    qInput.style.height = 'auto';
    qInput.style.height = Math.min(140, qInput.scrollHeight) + 'px';
  }

  qInput.addEventListener('input', autoResizeInput);
  qInput.addEventListener('keydown', (e) => {
    const isMobile = window.matchMedia('(max-width: 900px)').matches;
    if (e.key === 'Enter' && !e.shiftKey && !isMobile) {
      e.preventDefault();
      sendMessage();
    }
  });

  // Action Cards
  document.querySelectorAll('.action-card[data-prompt]').forEach((card) => {
    card.onclick = () => {
      qInput.value = card.getAttribute('data-prompt') || '';
      autoResizeInput();
      qInput.focus();
    };
  });

  // Response Modes (Fast / Balanced / Deep)
  document.querySelectorAll('.mode-pill[data-mode]').forEach((pill) => {
    pill.onclick = () => {
      prefs.responseMode = pill.dataset.mode;
      saveJson(PREFS_KEY, prefs);
      applyPrefsToUI();
    };
  });

  // Web Search & Tools Toggles
  el('toggle-web-search').onchange = (e) => {
    prefs.webSearch = e.target.checked;
    saveJson(PREFS_KEY, prefs);
  };
  el('toggle-tools').onchange = (e) => {
    prefs.toolsEnabled = e.target.checked;
    saveJson(PREFS_KEY, prefs);
  };

  // File Attachment
  const fileInput = el('file-input');
  el('attach-btn').onclick = () => fileInput.click();
  el('files-attach-btn').onclick = () => fileInput.click();
  el('remove-attachment-btn').onclick = () => {
    attachedFile = null;
    el('attached-file-bar').hidden = true;
    renderFilesView();
  };
  fileInput.onchange = () => {
    const file = fileInput.files && fileInput.files[0];
    if (!file) return;
    if (file.size > 24000) {
      setCoreState('ERROR', 'File too large (max 24 KB text/code).');
      fileInput.value = '';
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      attachedFile = { name: file.name, content: String(reader.result || '') };
      el('attached-file-name').textContent = file.name;
      el('attached-file-bar').hidden = false;
      renderFilesView();
    };
    reader.readAsText(file);
    fileInput.value = '';
  };

  // Sidebar Navigation
  document.querySelectorAll('.nav-item[data-view]').forEach((btn) => {
    btn.onclick = () => switchView(btn.dataset.view);
  });

  el('new-chat-btn').onclick = () => {
    stopSpeaking();
    createConversation('New Conversation');
    switchView('chat');
    qInput.focus();
  };
  el('history-new-chat-btn').onclick = () => el('new-chat-btn').click();
  el('search-conv-input').addEventListener('input', renderConversationList);
  el('tool-local-time-btn').onclick = () => sendMessage('What time is it?');
  function requestDesktopList(command) {
    if (prefs.toolsEnabled === false) {
      switchView('chat');
      setCoreState('ERROR', 'Turn on Tools below the message box to use Windows commands.');
      return;
    }
    sendMessage(command);
  }
  el('tool-apps-btn').onclick = () => requestDesktopList('List installed apps');
  el('tool-windows-btn').onclick = () => requestDesktopList('List windows');
  el('memory-clear-btn').onclick = () => el('clear-history-btn').click();

  el('mobile-menu-btn').onclick = () => appShell.classList.toggle('mobile-drawer-open');
  el('sidebar-backdrop').onclick = () => appShell.classList.remove('mobile-drawer-open');

  // Settings Modal
  const settingsModal = el('settings-modal');
  function openSettings() {
    live.end();
    el('set-assistant-name').value = prefs.assistantName;
    el('set-user-name').value = prefs.userName;
    el('set-mic-lang').value = prefs.micLang;
    el('set-reply-lang').value = prefs.replyLang;
    el('set-detail').value = prefs.detail;
    el('set-read-aloud').checked = prefs.readAloud;
    el('set-speech-rate').value = prefs.speechRate;
    el('speech-rate-val').textContent = `${Number(prefs.speechRate).toFixed(1)}x`;
    el('set-anim-intensity').value = prefs.animIntensity;
    el('set-reduced-motion').checked = prefs.reducedMotion;
    el('set-provider-info').textContent = `${serverStatus.status_label || serverStatus.provider} (${serverStatus.model})`;
    populateVoices();
    settingsModal.classList.add('open');
    fetch('/metrics', { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((m) => {
        const elMetrics = el('set-dev-metrics');
        if (!elMetrics) return;
        const latest = m && m.latest;
        if (!latest) {
          elMetrics.textContent = 'No requests recorded yet.';
          return;
        }
        elMetrics.textContent =
          `Route: ${latest.route} · ${latest.provider} (${latest.model}) · ` +
          `TTFT: ${latest.first_token_ms ?? '-'}ms · Visible: ${latest.first_visible_ms ?? '-'}ms · ` +
          `Total: ${latest.total_ms ?? '-'}ms · Tool: ${latest.tool_time_ms ?? 0}ms`;
      })
      .catch(() => {});
    fetch('/personalization', { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((state) => { if (state) renderPersonalizationState(state); })
      .catch(() => {});
    fetch('/voice/status', { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((v) => { if (v) renderVoiceAgentSettings(v); })
      .catch(() => {});
    fetch('/windows/status', { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((w) => { if (w) renderWindowsControlSettings(w); })
      .catch(() => {});
  }

  function renderWindowsControlSettings(data) {
    if (el('win-ctrl-enabled')) el('win-ctrl-enabled').checked = data.enabled !== false;
    if (el('win-confirm-medium')) el('win-confirm-medium').checked = data.confirm_medium !== false;
    if (el('win-allowed-roots')) el('win-allowed-roots').value = (data.allowed_roots || []).join('\n');
    if (el('win-ctrl-status')) {
      el('win-ctrl-status').textContent = data.emergency_stopped ? 'PAUSED (Emergency Stop)' : (data.enabled ? 'Active' : 'Disabled');
    }
    if (el('win-emergency-stop-btn')) {
      el('win-emergency-stop-btn').textContent = data.emergency_stopped ? 'Resume Computer Control' : 'Emergency Stop';
      el('win-emergency-stop-btn').dataset.stopped = data.emergency_stopped ? '1' : '0';
    }
    const listEl = el('win-audit-list');
    if (!listEl) return;
    listEl.innerHTML = '';
    const items = Array.isArray(data.audit) ? data.audit : [];
    if (!items.length) {
      const empty = document.createElement('div');
      empty.className = 'setting-hint';
      empty.textContent = 'No Windows actions recorded yet.';
      listEl.appendChild(empty);
      return;
    }
    for (const row of items.slice(0, 12)) {
      const div = document.createElement('div');
      div.className = 'memory-item-row';
      div.textContent = `[${row.execution_status}] ${row.action_name} (${row.source}) — ${row.message || row.error || ''}`;
      listEl.appendChild(div);
    }
  }

  function renderVoiceAgentSettings(data) {
    const cfg = data.config || {};
    const startup = data.startup || {};
    if (el('voice-agent-status-text')) {
      el('voice-agent-status-text').textContent = !cfg.enabled ? 'Disabled' : cfg.muted ? 'Muted'
        : data.listening ? 'Listening for Hey Spidey' : 'Wake listener inactive';
    }
    if (el('voice-enabled')) el('voice-enabled').checked = cfg.enabled !== false;
    if (el('voice-startup-enabled')) el('voice-startup-enabled').checked = Boolean(startup.enabled);
    if (el('voice-muted')) el('voice-muted').checked = Boolean(cfg.muted);
    if (el('voice-threshold')) el('voice-threshold').value = String(cfg.wake_threshold ?? 0.72);
    if (el('voice-thresh-val')) el('voice-thresh-val').textContent = Number(cfg.wake_threshold ?? 0.72).toFixed(2);
    if (el('voice-stt-model')) el('voice-stt-model').value = cfg.stt_model || 'tiny';
    if (el('voice-lang')) el('voice-lang').value = cfg.stt_language || 'auto';
    if (el('voice-names') && document.activeElement !== el('voice-names')) el('voice-names').value = cfg.stt_names || '';
    if (el('voice-tts-rate')) el('voice-tts-rate').value = String(cfg.tts_rate ?? 175);
    if (el('voice-rate-val')) el('voice-rate-val').textContent = `${cfg.tts_rate ?? 175} wpm`;

    const micSel = el('voice-mic-select');
    if (micSel) {
      micSel.innerHTML = '';
      const defOpt = document.createElement('option');
      defOpt.value = '';
      defOpt.textContent = 'Default Windows Microphone';
      micSel.appendChild(defOpt);
      for (const m of (data.microphones || [])) {
        const opt = document.createElement('option');
        opt.value = String(m.index);
        opt.textContent = m.name;
        micSel.appendChild(opt);
      }
      micSel.value = cfg.mic_device !== null && cfg.mic_device !== undefined ? String(cfg.mic_device) : '';
    }

    const ttsSel = el('voice-tts-select');
    if (ttsSel) {
      ttsSel.innerHTML = '';
      const defOpt = document.createElement('option');
      defOpt.value = '';
      defOpt.textContent = 'Automatic neural voice (English / Tamil)';
      ttsSel.appendChild(defOpt);
      for (const v of (data.voices || [])) {
        const opt = document.createElement('option');
        opt.value = v.id;
        opt.textContent = v.name;
        ttsSel.appendChild(opt);
      }
      ttsSel.value = cfg.tts_voice_id || '';
    }
  }

  function renderPersonalizationState(state) {
    const p = state.personal_profile || {};
    const edu = state.education || {};
    const skills = state.technical_skills || {};
    const career = state.career_goals || {};
    const comm = state.communication_preferences || {};
    const coding = state.coding_preferences || {};
    const projects = Array.isArray(state.active_projects) ? state.active_projects : [];

    if (el('set-memory-enabled')) el('set-memory-enabled').checked = state.memory_enabled !== false;
    if (el('prof-full-name')) el('prof-full-name').value = p.full_name || '';
    if (el('prof-preferred-name')) el('prof-preferred-name').value = p.preferred_name || '';
    if (el('prof-location')) el('prof-location').value = p.location || '';
    if (el('prof-education')) el('prof-education').value = [edu.degree, edu.college].filter(Boolean).join(' · ');
    if (el('prof-grad-cgpa')) el('prof-grad-cgpa').value = [edu.graduation_year, edu.cgpa ? `CGPA ${edu.cgpa}` : ''].filter(Boolean).join(' · ');
    if (el('prof-skills')) el('prof-skills').value = [skills.languages, skills.frontend, skills.backend, skills.databases, skills.ai_ml].filter(Boolean).join(' | ');
    if (el('prof-career')) el('prof-career').value = [career.target_roles, career.interview_focus].filter(Boolean).join(' | ');
    if (el('prof-projects')) el('prof-projects').value = projects.map((pr) => `${pr.name}: ${pr.summary}`).join('\n');
    if (el('prof-prefs')) el('prof-prefs').value = [comm.response_style, coding.java_style].filter(Boolean).join(' | ');

    const listEl = el('prof-memory-list');
    if (!listEl) return;
    listEl.innerHTML = '';
    const memories = Array.isArray(state.memories) ? state.memories : [];
    if (memories.length === 0) {
      const empty = document.createElement('div');
      empty.className = 'setting-hint';
      empty.textContent = 'No custom memories saved yet.';
      listEl.appendChild(empty);
      return;
    }
    for (const mem of memories) {
      const row = document.createElement('div');
      row.className = 'memory-item-row';
      const txt = document.createElement('span');
      txt.className = 'memory-item-text';
      txt.textContent = mem.text;

      const btns = document.createElement('div');
      btns.className = 'memory-item-btns';

      const editBtn = document.createElement('button');
      editBtn.type = 'button';
      editBtn.className = 'msg-act-btn';
      editBtn.textContent = 'Edit';
      editBtn.onclick = async () => {
        const updated = window.prompt('Edit memory:', mem.text);
        if (updated === null || !updated.trim()) return;
        const r = await fetch('/personalization', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: 'update_memory', id: mem.id, text: updated.trim() }),
        });
        if (r.ok) {
          const data = await r.json();
          if (data.state) renderPersonalizationState(data.state);
        }
      };

      const delBtn = document.createElement('button');
      delBtn.type = 'button';
      delBtn.className = 'msg-act-btn';
      delBtn.textContent = 'Delete';
      delBtn.onclick = async () => {
        const r = await fetch('/personalization', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: 'delete_memory', id: mem.id }),
        });
        if (r.ok) {
          const data = await r.json();
          if (data.state) renderPersonalizationState(data.state);
        }
      };

      btns.append(editBtn, delBtn);
      row.append(txt, btns);
      listEl.appendChild(row);
    }
  }

  function closeSettings() { settingsModal.classList.remove('open'); }
  el('sidebar-settings-btn').onclick = () => {
    appShell.classList.remove('mobile-drawer-open');
    openSettings();
  };
  el('close-settings-btn').onclick = closeSettings;
  settingsModal.onclick = (e) => { if (e.target === settingsModal) closeSettings(); };
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      closeSettings();
      appShell.classList.remove('mobile-drawer-open');
    }
  });

  el('set-assistant-name').oninput = (e) => {
    prefs.assistantName = e.target.value.trim() || 'SPIDEY';
    saveJson(PREFS_KEY, prefs);
    applyPrefsToUI();
  };
  el('set-user-name').oninput = (e) => {
    prefs.userName = e.target.value.trim() || 'Ashwin';
    saveJson(PREFS_KEY, prefs);
    applyPrefsToUI();
  };
  el('set-mic-lang').onchange = (e) => { prefs.micLang = e.target.value; saveJson(PREFS_KEY, prefs); };
  el('set-reply-lang').onchange = (e) => { prefs.replyLang = e.target.value; saveJson(PREFS_KEY, prefs); };
  el('set-detail').onchange = (e) => { prefs.detail = e.target.value; saveJson(PREFS_KEY, prefs); };
  el('set-read-aloud').onchange = (e) => { prefs.readAloud = e.target.checked; saveJson(PREFS_KEY, prefs); };
  el('set-speech-rate').oninput = (e) => {
    prefs.speechRate = Number(e.target.value);
    el('speech-rate-val').textContent = `${prefs.speechRate.toFixed(1)}x`;
    saveJson(PREFS_KEY, prefs);
  };
  el('set-voice-uri').onchange = (e) => { prefs.voiceURI = e.target.value; saveJson(PREFS_KEY, prefs); };
  el('set-anim-intensity').onchange = (e) => { prefs.animIntensity = e.target.value; saveJson(PREFS_KEY, prefs); applyPrefsToUI(); };
  el('set-reduced-motion').onchange = (e) => { prefs.reducedMotion = e.target.checked; saveJson(PREFS_KEY, prefs); applyPrefsToUI(); };

  el('clear-history-btn').onclick = () => {
    conversations = [];
    activeConvId = null;
    saveJson(CONVS_KEY, conversations);
    renderConversationList();
    renderActiveConversation();
    renderMemorySummary();
    closeSettings();
  };

  el('set-memory-enabled')?.addEventListener('change', async (e) => {
    const r = await fetch('/personalization', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'set_memory_enabled', enabled: e.target.checked }),
    }).catch(() => null);
    if (r && r.ok && el('prof-save-status')) {
      el('prof-save-status').textContent = e.target.checked ? 'Memory enabled' : 'Memory paused';
    }
  });

  el('prof-save-btn')?.addEventListener('click', async () => {
    const eduParts = (el('prof-education')?.value || '').split('·').map((s) => s.trim());
    const gradParts = (el('prof-grad-cgpa')?.value || '').split('·').map((s) => s.trim());
    const skillParts = (el('prof-skills')?.value || '').split('|').map((s) => s.trim());
    const careerParts = (el('prof-career')?.value || '').split('|').map((s) => s.trim());
    const prefParts = (el('prof-prefs')?.value || '').split('|').map((s) => s.trim());
    const projectLines = (el('prof-projects')?.value || '').split('\n').map((l) => l.trim()).filter(Boolean);
    const activeProjects = projectLines.map((line) => {
      const idx = line.indexOf(':');
      return idx > 0
        ? { name: line.slice(0, idx).trim(), summary: line.slice(idx + 1).trim() }
        : { name: line, summary: '' };
    });

    const patch = {
      personal_profile: {
        full_name: el('prof-full-name')?.value.trim() || '',
        preferred_name: el('prof-preferred-name')?.value.trim() || 'Ashwin',
        location: el('prof-location')?.value.trim() || '',
      },
      education: {
        degree: eduParts[0] || '',
        college: eduParts[1] || '',
        graduation_year: gradParts[0] || '',
        cgpa: (gradParts[1] || '').replace(/^cgpa\s*/i, ''),
      },
      technical_skills: {
        languages: skillParts[0] || '',
        frontend: skillParts[1] || '',
        backend: skillParts[2] || '',
        databases: skillParts[3] || '',
        ai_ml: skillParts[4] || '',
      },
      career_goals: {
        target_roles: careerParts[0] || '',
        interview_focus: careerParts[1] || '',
      },
      active_projects: activeProjects,
      communication_preferences: { response_style: prefParts[0] || '' },
      coding_preferences: { java_style: prefParts[1] || '' },
    };

    const r = await fetch('/personalization', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'update_profile', profile: patch }),
    }).catch(() => null);
    if (r && r.ok) {
      const data = await r.json();
      if (data.state) renderPersonalizationState(data.state);
      if (el('prof-save-status')) el('prof-save-status').textContent = 'Profile saved';
    }
  });

  el('prof-add-memory-btn')?.addEventListener('click', async () => {
    const inp = el('prof-new-memory');
    const text = (inp?.value || '').trim();
    if (!text) return;
    const r = await fetch('/personalization', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'add_memory', text, category: 'preference' }),
    }).catch(() => null);
    if (r && r.ok) {
      const data = await r.json();
      if (inp) inp.value = '';
      if (data.state) renderPersonalizationState(data.state);
      if (el('prof-save-status')) el('prof-save-status').textContent = 'Memory added';
    } else if (el('prof-save-status')) {
      el('prof-save-status').textContent = 'Rejected (empty or secret detected)';
    }
  });

  el('prof-clear-btn')?.addEventListener('click', async () => {
    if (!window.confirm('Clear all saved personalization profile data and memories?')) return;
    const r = await fetch('/personalization', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'clear_all', reset_defaults: false }),
    }).catch(() => null);
    if (r && r.ok) {
      const data = await r.json();
      if (data.state) renderPersonalizationState(data.state);
      if (el('prof-save-status')) el('prof-save-status').textContent = 'Personalization cleared';
    }
  });

  async function saveVoiceConfig(patch) {
    const r = await fetch('/voice/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    }).catch(() => null);
    if (r && r.ok && el('voice-agent-status-text')) el('voice-agent-status-text').textContent = 'Saved';
  }

  el('voice-enabled')?.addEventListener('change', (e) => saveVoiceConfig({ enabled: e.target.checked }));
  el('voice-muted')?.addEventListener('change', (e) => saveVoiceConfig({ muted: e.target.checked }));
  el('voice-mic-select')?.addEventListener('change', (e) => saveVoiceConfig({ mic_device: e.target.value ? Number(e.target.value) : null }));
  el('voice-threshold')?.addEventListener('input', (e) => {
    const val = Number(e.target.value);
    if (el('voice-thresh-val')) el('voice-thresh-val').textContent = val.toFixed(2);
    saveVoiceConfig({ wake_threshold: val });
  });
  el('voice-stt-model')?.addEventListener('change', (e) => saveVoiceConfig({ stt_model: e.target.value }));
  el('voice-lang')?.addEventListener('change', (e) => saveVoiceConfig({ stt_language: e.target.value }));
  el('voice-names')?.addEventListener('change', (e) => saveVoiceConfig({ stt_names: e.target.value }));
  el('voice-tts-select')?.addEventListener('change', (e) => saveVoiceConfig({ tts_voice_id: e.target.value }));
  el('voice-tts-rate')?.addEventListener('input', (e) => {
    const rate = Number(e.target.value);
    if (el('voice-rate-val')) el('voice-rate-val').textContent = `${rate} wpm`;
    saveVoiceConfig({ tts_rate: rate });
  });

  el('voice-startup-enabled')?.addEventListener('change', async (e) => {
    const r = await fetch('/voice/action', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'set_startup', enabled: e.target.checked }),
    }).catch(() => null);
    if (r && r.ok) {
      const res = await r.json();
      if (el('voice-agent-status-text')) {
        el('voice-agent-status-text').textContent = res.ok ? (res.enabled ? 'Startup enabled' : 'Startup disabled') : (res.error || 'Startup error');
      }
    }
  });

  el('voice-test-mic-btn')?.addEventListener('click', async () => {
    if (el('voice-agent-status-text')) el('voice-agent-status-text').textContent = 'Testing mic...';
    const r = await fetch('/voice/action', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'test_mic' }),
    }).catch(() => null);
    if (r && r.ok) {
      const res = await r.json();
      if (el('voice-agent-status-text')) {
        el('voice-agent-status-text').textContent = res.ok ? `Mic OK (RMS ${res.rms})` : (res.error || 'Mic failed');
      }
    }
  });

  el('voice-test-speaker-btn')?.addEventListener('click', async () => {
    if (el('voice-agent-status-text')) el('voice-agent-status-text').textContent = 'Testing speaker...';
    const r = await fetch('/voice/action', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'test_speaker' }),
    }).catch(() => null);
    if (r && r.ok) {
      const res = await r.json();
      if (el('voice-agent-status-text')) {
        el('voice-agent-status-text').textContent = res.ok ? 'Speaker OK' : (res.error || 'Speaker failed');
      }
    }
  });

  async function postWindowsConfig(patch) {
    const saved = await fetch('/windows/action', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'set_config', ...patch }),
    }).catch(() => null);
    const w = await fetch('/windows/status', { cache: 'no-store' }).then((r) => (r.ok ? r.json() : null)).catch(() => null);
    if (w) renderWindowsControlSettings(w);
    if (!saved?.ok && el('win-ctrl-status')) {
      el('win-ctrl-status').textContent = 'Settings not saved. Check the server and allowed folders.';
    }
  }

  el('win-ctrl-enabled')?.addEventListener('change', (e) => postWindowsConfig({ enabled: e.target.checked }));
  el('win-confirm-medium')?.addEventListener('change', (e) => postWindowsConfig({ confirm_medium: e.target.checked }));
  el('win-allowed-roots')?.addEventListener('change', (e) => {
    const roots = e.target.value.split('\n').map((s) => s.trim()).filter(Boolean);
    postWindowsConfig({ allowed_roots: roots });
  });
  el('win-emergency-stop-btn')?.addEventListener('click', () => {
    const currentlyStopped = el('win-emergency-stop-btn')?.dataset.stopped === '1';
    postWindowsConfig({ emergency_stop: !currentlyStopped });
  });
  el('win-clear-audit-btn')?.addEventListener('click', async () => {
    await fetch('/windows/action', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'clear_audit' }),
    }).catch(() => null);
    const w = await fetch('/windows/status', { cache: 'no-store' }).then((r) => (r.ok ? r.json() : null)).catch(() => null);
    if (w) renderWindowsControlSettings(w);
  });
  el('win-test-apps-btn')?.addEventListener('click', async () => {
    const r = await fetch('/windows/action', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'test_apps' }),
    }).catch(() => null);
    if (r && r.ok) {
      const data = await r.json();
      const listEl = el('win-audit-list');
      if (listEl && Array.isArray(data.apps)) {
        listEl.innerHTML = '';
        for (const a of data.apps) {
          const div = document.createElement('div');
          div.className = 'memory-item-row';
          div.textContent = `${a.display}: ${a.installed ? 'Installed' : 'Not found'}${a.running ? ' (Running)' : ''}`;
          listEl.appendChild(div);
        }
      }
    }
  });

  function updateProviderButtons(providerId) {
    document.querySelectorAll('.provider-switch-btn[data-provider]').forEach(button => {
      const selected = button.dataset.provider === providerId;
      button.classList.toggle('active', selected);
      button.setAttribute('aria-pressed', String(selected));
    });
  }

  async function switchTopProvider(targetProvider) {
    live.end();
    if (activeAbort) activeAbort.abort();
    updateProviderButtons(targetProvider);
    try {
      const res = await fetch('/provider', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          provider: targetProvider,
          mode: targetProvider === 'ollama' ? 'local' : 'cloud',
        }),
      });
      if (!res.ok) throw new Error('Provider change failed');
      const data = await res.json();
      serverStatus = data;
      applyStatusToHeader(data);
    } catch {
      await checkServerStatus();
    }
  }

  el('btn-provider-local')?.addEventListener('click', () => switchTopProvider('ollama'));
  el('btn-provider-gemini')?.addEventListener('click', () => switchTopProvider('gemini'));

  for (const provider of ['auto', 'nvidia']) {
    el('btn-provider-' + provider).onclick = () => switchTopProvider(provider);
  }
  el('test-nvidia').onclick = async () => {
    const status = el('nvidia-status');
    status.textContent = 'Testing NVIDIA…';
    try {
      const response = await fetch('/test_connection', {method:'POST',
        headers:{'Content-Type':'application/json'}, body:JSON.stringify({provider:'nvidia'})});
      const result = await response.json();
      status.textContent = result.ok ? 'NVIDIA connected' : result.error || 'NVIDIA unavailable';
    } catch { status.textContent = 'Connection test failed'; }
  };

  function applyStatusToHeader(data) {
    const pill = el('connection-pill');
    const badge = el('model-badge');
    const sideModel = el('sidebar-model-name');
    const sidePill = el('sidebar-conn-pill');
    const sideText = el('sidebar-conn-text');

    updateProviderButtons(data.provider_id);
    const routeName = id => ({gemini: 'Gemini', nvidia: 'Nemotron', ollama: 'Ollama'})[id] || id;
    const routes = data.auto_routes;
    if (data.provider_id === 'auto' && routes?.everyday && routes?.complex) {
      el('btn-provider-auto').title = 'Chat and voice: ' + routes.everyday.map(routeName).join(' -> ')
        + '\nComplex tasks: ' + routes.complex.map(routeName).join(' -> ');
    }
    const label = data.provider_id === 'auto' ? 'Auto · ' + (routeName(routes?.everyday?.[0]) || data.model)
      : data.provider_id === 'nvidia' ? (data.connected ? 'Nemotron' : 'NVIDIA key missing') : data.model || data.provider;
    if (badge) badge.textContent = label;
    if (sideModel) sideModel.textContent = label;

    const connection = el('connection-text');
    if (connection) connection.textContent = data.connected ? 'Connected' : (data.status_label || 'Offline');
    if (data.connected) {
      pill?.classList.remove('offline');
      sidePill?.classList.remove('offline');
      if (sideText) sideText.textContent = 'Connected';
    } else {
      pill?.classList.add('offline');
      sidePill?.classList.add('offline');
      if (sideText) sideText.textContent = data.status_label || 'Connection error';
    }
  }

  async function checkServerStatus() {
    try {
      const res = await fetch('/status', { cache: 'no-store' });
      if (!res.ok) throw new Error();
      const data = await res.json();
      serverStatus = data;
      applyStatusToHeader(data);
    } catch {
      serverStatus = { ok: false, provider: 'Offline', model: 'Disconnected', status_label: 'Connection error' };
      applyStatusToHeader(serverStatus);
    }
  }

  applyPrefsToUI();
  renderConversationList();
  renderActiveConversation();
  checkServerStatus();
  setInterval(checkServerStatus, 30000);
})();
