"""Compare first visible answer, total response time and exact task results without fallback."""

import json
import re
import statistics
import sys
import time

CASES = [
    ("math", "Return only the integer result of 243 times 17.", "4131"),
    ("Tamil", "Translate the Tamil word நன்றி into English. Return only the translation.", "thank you"),
    (
        "Tanglish",
        'Extract just the title from "YouTube la Kurumugil Video Song search pannu". No other words.',
        "kurumugil video song",
    ),
    (
        "plan",
        'Return only JSON {"steps":[...]} using these tool names: open, battery, list_windows. User asks to check battery and then list windows.',
        {"steps": ["battery", "list_windows"]},
    ),
    (
        "logic",
        "Maya arrives before Ben. Ravi arrives after Ben. Return only the name of the last person.",
        "ravi",
    ),
]


def correct(raw, expected):
    if isinstance(expected, dict):
        try:
            return json.loads(raw) == expected
        except ValueError:
            return False
    return raw.strip().strip('."! ').casefold() == expected


def main():
    from ai.env_loader import load_dotenv_file

    load_dotenv_file()
    from ai.output_filter import SAFE_FALLBACK, ReasoningOutputFilter
    from ai.provider_manager import ProviderManager

    manager = ProviderManager()
    prompt = "Follow the output format exactly. Be concise."
    from ai.model_scores import save_scores
    from ai.nvidia_provider import NvidiaError

    providers = [p for p in sys.argv[1:] if p != "--apply"]
    for pid in providers or ("gemini", "nvidia", "ollama"):
        if pid not in ("gemini", "ollama", "nvidia"):
            raise SystemExit("Choose gemini, ollama or nvidia")
        engine = getattr(manager, pid, None)
        if engine is None or (pid != "ollama" and not engine.is_configured()):
            print(pid, "not configured")
            continue
        model = manager._active_model_for(pid)
        print(pid, model, "(first visible seconds, total seconds)")
        results = []
        rows = []
        for label, question, expected in CASES:
            start = time.perf_counter()
            first, raw = None, ""
            flt = ReasoningOutputFilter()
            try:
                if pid == "ollama":
                    stream = engine.stream_chat(
                        [{"role": "system", "content": prompt}, {"role": "user", "content": question}],
                        model=model,
                        num_ctx=2048,
                        num_predict=512,
                    )
                else:
                    stream = engine.stream_chat(
                        query=question, instructions=prompt, model=model, max_output_tokens=512
                    )
                for chunk in stream:
                    raw += flt.feed(chunk)
                    if first is None and raw.strip():
                        first = time.perf_counter() - start
                raw += flt.flush()
                total = time.perf_counter() - start
                ok = correct(raw, expected) and raw != SAFE_FALLBACK
                unfenced = re.sub(
                    r"^" + "\x60" * 3 + r"(?:json)?\s*|\s*" + "\x60" * 3 + "$", "", raw.strip()
                )
                usable = ok or (isinstance(expected, dict) and correct(unfenced, expected))
                print(
                    label,
                    round(first or total, 2),
                    round(total, 2),
                    "strict",
                    ok,
                    "usable",
                    usable,
                    ascii(raw[:100]),
                )
                results.append((first or total, total, ok, usable))
                rows.append((label, total, usable))
            except Exception as exc:
                print(
                    label,
                    type(exc).__name__,
                    str(exc) if isinstance(exc, NvidiaError) else getattr(exc, "status_code", "failed"),
                )
                rows.append((label, time.perf_counter() - start, False))
        if "--apply" in sys.argv and results:
            save_scores(manager.score_path, pid, model, rows)
            print("Updated Auto scores for", pid)
        if results:
            print(
                pid,
                "completed requests",
                len(results),
                "strict",
                sum(r[2] for r in results),
                "usable",
                sum(r[3] for r in results),
                "of",
                len(CASES),
                "median first/total",
                *[round(statistics.median(r[i] for r in results), 2) for i in (0, 1)],
            )


if __name__ == "__main__":
    main()
