/* An explicit session owns its microphone, active request and queued speech. */
window.createLiveVoice = function createLiveVoice(ui) {
  const el = id => document.getElementById(id);
  const panel = el('voice-session'), start = el('live-start');
  let current = null;

  function status(session, state, text) {
    if (session !== current) return;
    el('live-status').textContent = text;
    ui.state(state, text);
  }
  function listen(session) {
    status(session, 'LISTENING', 'Listening · auto-send on');
  }
  function interrupt(discard = true) {
    const s = current;
    if (!s) return;
    if (discard) s.discard?.();
    s.turn?.controller.abort();
    s.turn = null;
    s.player?.stop();
    s.player = null;
    ui.interrupt();
    listen(s);
  }
  function end() {
    const s = current;
    if (!s) return;
    interrupt();
    current = null;
    clearTimeout(s.idle);
    if (s.node) s.node.port.onmessage = null;
    s.stream?.getTracks().forEach(track => track.stop());
    s.context?.close().catch(() => {});
    panel.hidden = true;
    start.setAttribute('aria-pressed', 'false');
    start.title = 'Start voice conversation';
    el('talk').disabled = false;
    ui.state('IDLE');
  }
  function expires(s) {
    clearTimeout(s.idle);
    s.idle = setTimeout(() => { if (current === s) end(); }, 180000);
  }

  function makeTurn(s) {
    const controller = new AbortController();
    const signal = controller.signal;
    let consumed = 0, synth = Promise.resolve(), playback = Promise.resolve();
    const alive = () => current === s && !signal.aborted;
    function queue(text) {
      if (!alive() || !text.trim()) return;
      // Synthesize the next sentence during playback of the previous one.
      const next = synth.then(async () => {
        if (!alive()) return;
        const response = await fetch('/voice/speech', {
          method:'POST', headers:{'Content-Type':'application/json'}, signal,
          body: JSON.stringify({text}),
        });
        if (!response.ok) throw new Error('Speech unavailable');
        const bytes = await response.arrayBuffer();
        if (alive()) return s.context.decodeAudioData(bytes);
      }).catch(() => null);
      synth = next.then(() => {});
      playback = playback.then(async () => {
        const audio = await next;
        if (!alive()) return;
        if (!audio) throw new Error('Speech unavailable');
        const player = s.player = s.context.createBufferSource();
        player.buffer = audio;
        player.playbackRate.value = ui.rate();
        player.connect(s.context.destination);
        status(s, 'SPEAKING', 'Speaking · talk to interrupt');
        await new Promise(resolve => { player.onended = resolve; player.start(); });
        if (s.player === player) s.player = null;
        player.disconnect();
      }).catch(() => {
        if (alive()) { end(); ui.state('ERROR', 'Voice reply failed. Check local speech settings.'); }
      });
    }
    return {
      controller,
      feed(full, final = false) {
        if (!alive()) return;
        if (full.startsWith('[[SPIDEY_CONFIRM:')) {
          if (final) { end(); ui.state('IDLE', 'Review the action in chat. Voice ended.'); }
          return;
        }
        while (consumed < full.length) {
          const rest = full.slice(consumed);
          const boundary = /[.!?。！？](?=\s|$)|\n/.exec(rest);
          let length = boundary ? boundary.index + 1 : final ? rest.length : 0;
          if (length > 220 || (!length && rest.length > 220)) {
            const space = rest.lastIndexOf(' ', 220);
            length = space > 60 ? space : 220;
          }
          if (!length) break;
          queue(rest.slice(0, length));
          consumed += length;
        }
      },
      async run(frames) {
        status(s, 'THINKING', 'Transcribing locally…');
        try {
          const body = new Blob(frames);
          let response;
          for (let attempt = 0; attempt < 12 && alive(); attempt++) {
            response = await fetch('/voice/transcribe', {
              method:'POST', headers:{'Content-Type':'application/octet-stream'}, body, signal,
            });
            if (response.status !== 429) break;
            // A previous aborted request may still be finishing in Whisper.
            await new Promise(resolve => setTimeout(resolve, 250));
          }
          if (!alive()) return;
          if (!response.ok) throw new Error('Transcription unavailable');
          const result = await response.json();
          if (!alive()) return;
          const text = result.text?.trim();
          if (!result.ok || !text) return;
          if (/^(?:end voice|stop listening|end conversation|goodbye spidey)[.!?]*$/i.test(text)) return end();
          if (/^(?:stop|cancel|quiet|pause)[.!?]*$/i.test(text)) return;
          status(s, 'THINKING', 'Thinking · talk to interrupt');
          await ui.send(text, this);
          await playback;
        } catch {
          if (alive()) { end(); ui.state('ERROR', 'Voice connection failed. Start voice again.'); }
        } finally {
          if (alive()) {
            s.turn = null;
            expires(s);
            listen(s);
          }
        }
      },
    };
  }

  function capture(s) {
    let pre = [], frames = [], loud = 0, quiet = 0;
    s.discard = () => { pre = []; frames = []; loud = quiet = 0; };
    return ({data}) => {
      if (current !== s) return;
      const rms = Math.sqrt(data.reduce((sum, v) => sum + v*v, 0) / data.length) / 32768;
      const voiced = rms > (s.player && !frames.length ? .022 : .009);
      if (!frames.length) {
        pre.push(data);
        if (pre.length > 5) pre.shift();
        loud = voiced ? loud + 1 : 0;
        if (loud < 2) return;
        interrupt(false);
        expires(s);
        frames = pre;
        pre = [];
        loud = quiet = 0;
        status(s, 'LISTENING', 'Listening…');
        return;
      }
      frames.push(data);
      quiet = voiced ? 0 : quiet + 1;
      if (quiet >= 7) {
        const clip = frames;
        frames = [];
        s.turn = makeTurn(s);
        s.turn.run(clip);
      } else if (frames.length >= 200) {
        end();
        ui.state('ERROR', 'Voice ended. Long recording discarded. Try a shorter request.');
      }
    };
  }
  async function begin() {
    if (current) return end();
    if (!ui.prepare()) return;
    const s = current = {};
    start.setAttribute('aria-pressed', 'true');
    start.title = 'End voice conversation';
    panel.hidden = false;
    el('talk').disabled = true;
    status(s, 'LISTENING', 'Starting voice · auto-send on');
    expires(s);
    try {
      s.context = new AudioContext({sampleRate:16000});
      await s.context.resume();
      await s.context.audioWorklet.addModule('/mic.js');
      if (current !== s) return;
      const stream = await navigator.mediaDevices.getUserMedia({audio:{
        channelCount:1, echoCancellation:true, noiseSuppression:true, autoGainControl:true,
      }});
      if (current !== s) { stream.getTracks().forEach(t => t.stop()); return; }
      s.stream = stream;
      // Load the selected local recognition model while the user starts speaking.
      fetch('/voice/prepare', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'}).catch(() => {});
      stream.getTracks().forEach(t => t.onended = () => { if (current === s) end(); });
      s.node = new AudioWorkletNode(s.context, 'spidey-capture');
      s.node.port.onmessage = capture(s);
      s.context.createMediaStreamSource(stream).connect(s.node).connect(s.context.destination);
      listen(s);
    } catch {
      if (current === s) { end(); ui.state('ERROR', 'Could not start voice. Check microphone access.'); }
    }
  }
  start.onclick = begin;
  el('live-end').onclick = end;
  el('live-interrupt').onclick = interrupt;
  window.addEventListener('keydown', e => { if (e.key === 'Escape') end(); });
  window.addEventListener('pagehide', end);
  document.addEventListener('visibilitychange', () => { if (document.hidden) end(); });
  return {end, interrupt, get active() { return Boolean(current); }};
};
