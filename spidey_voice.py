"""Standalone Windows Desktop Voice Agent launcher for SPIDEY AI.

Runs independently of the browser UI, listens locally for 'Hey Spidey',
routes spoken commands through SpideyBrain using the saved provider or Auto,
and speaks responses back through Windows speakers.
"""

import argparse
import os
import signal
import sys
import threading
import time

from ai.brain import SpideyBrain
from ai.env_loader import load_dotenv_file
from ai.gemini_provider import GeminiProvider
from ai.openai_provider import OpenAIProvider
from ai.provider_manager import ProviderManager
from voice.agent import VoiceAgentStateMachine
from voice.config import VoiceConfigStore
from voice.floating_orb import FloatingOrbUI
from voice.startup import SingleInstanceLock

load_dotenv_file()


def build_shared_brain() -> SpideyBrain:
    return SpideyBrain(
        ProviderManager(
            openai=OpenAIProvider(api_key=os.getenv('OPENAI_API_KEY', ''), default_model=os.getenv('OPENAI_MODEL', 'gpt-6.1-terra')),
            gemini=GeminiProvider(api_key=os.getenv('GEMINI_API_KEY', ''), default_model=os.getenv('GEMINI_MODEL', 'gemini-3.5-flash-lite')),
        )
    )


def main() -> int:
    parser = argparse.ArgumentParser(description='SPIDEY Desktop Voice Agent')
    parser.add_argument('--headless', action='store_true', help='Run without floating orb UI')
    args = parser.parse_args()

    lock = SingleInstanceLock()
    if not lock.acquire():
        print('Spidey Voice Agent is already running.')
        return 0

    cfg_store = VoiceConfigStore()
    brain = build_shared_brain()
    orb = None

    def on_state(state: str, _detail: str) -> None:
        if orb is not None:
            orb.set_state(state)

    agent = VoiceAgentStateMachine(brain=brain, config_store=cfg_store, on_state_change=on_state)

    def handle_sig(_sig, _frame):
        agent.stop_background()
        if orb is not None:
            orb.quit()
        lock.release()
        sys.exit(0)

    signal.signal(signal.SIGINT, handle_sig)
    signal.signal(signal.SIGTERM, handle_sig)

    agent.start_background()
    cfg = cfg_store.get()

    if args.headless or not cfg.get('floating_orb_enabled', True):
        print('SPIDEY Desktop Voice Agent running in background (headless). Press Ctrl+C to stop.')
        try:
            while True:
                time.sleep(1.0)
        except KeyboardInterrupt:
            agent.stop_background()
            lock.release()
            return 0

    orb = FloatingOrbUI(
        audio_sources=(agent.mic, agent.tts),
        on_listen=lambda: threading.Thread(target=agent.run_single_turn, daemon=True).start(),
        on_interrupt=agent.interrupt,
        on_toggle_mute=lambda: bool(agent.apply_config({'muted': not agent.mic.is_muted()}).get('muted')),
        on_quit=lambda: (agent.stop_background(), lock.release()),
    )
    try:
        orb.run()
    finally:
        agent.stop_background()
        lock.release()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
