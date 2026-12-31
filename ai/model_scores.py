"""Local benchmark results. Store model IDs and aggregate measurements only."""
import json
import math
import statistics
from pathlib import Path


def summarize(rows):
    # Rows are (case label, total seconds, usable). A failed call earns no point.
    scores = {}
    for group, labels in [('everyday', {'math', 'Tamil', 'Tanglish'}),
                          ('complex', {'plan', 'logic'})]:
        samples = [(seconds, ok) for label, seconds, ok in rows if label in labels]
        if len(samples) != len(labels):
            raise ValueError('Incomplete benchmark')
        scores[group] = dict(correct=sum(int(ok) for _, ok in samples),
                             seconds=round(statistics.median(s for s, _ in samples), 4))
    return scores


def read_scores(path):
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_scores(path, pid, model, rows):
    data = read_scores(path)
    data[pid] = dict(model=model, **summarize(rows))
    temp = path.with_suffix('.json.tmp')
    temp.write_text(json.dumps(data, indent=2), encoding='utf-8')
    temp.replace(path)


def rank(order, models, data, complex_task):
    group = 'complex' if complex_task else 'everyday'

    def key(pid):
        try:
            entry = data[pid]
            score = entry[group]
            correct, seconds = score['correct'], score['seconds']
            if (entry['model'] == models[pid] and type(correct) is int
                    and 0 <= correct <= (2 if complex_task else 3)
                    and math.isfinite(seconds) and seconds >= 0):
                # Untested models precede models with no usable answers.
                return (-correct, seconds)
        except (TypeError, KeyError, OverflowError):
            pass
        return (0, -1)

    return sorted(order, key=key)
