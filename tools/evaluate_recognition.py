"""Replay human-labeled JSONL using the same analyzer as live training."""
import argparse
import json
from collections import Counter

from app.exercise_rules import COUNTER_RULES
from app.services.exercise_recognition import Features
from app.services.motion import MotionAnalyzer


def evaluate(path):
    analyzer = MotionAnalyzer()
    confusion, actual, expected_reps, actual_errors, expected_errors = (Counter() for _ in range(5))
    hits, missed, extra = Counter(), Counter(), Counter()
    skipped = annotated_reps = annotated_errors = 0
    with open(path, encoding="utf-8") as source:
        for line in source:
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("reset"):
                analyzer.reset()
            features = Features(**row["features"]) if row.get("features") else None
            result, count, form = analyzer.feed(features, float(row["timestamp"]),
                                                 row.get("state", "tracking"))
            if count.completed:
                actual[result.exercise] += 1
            predicted = set()
            if form:
                predicted = {d.code for d in form.dimensions if d.code}
                if count.incomplete:
                    predicted.add(form.failure)
                actual_errors.update(predicted)
            if "expected_rep" in row:
                annotated_reps += 1
                if row["expected_rep"]:
                    expected_reps[row["expected_rep"]] += 1
            if "expected_errors" in row:
                annotated_errors += 1
                # Each labeled attempt is anchored to its completion frame.
                expected = set(row["expected_errors"])
                expected_errors.update(expected)
                hits.update(expected & predicted)
                missed.update(expected - predicted)
                extra.update(predicted - expected)
            expected = row.get("label")
            if not expected:
                skipped += 1
                continue
            if expected not in (*COUNTER_RULES, "waiting"):
                raise ValueError(f"Unknown label {expected}")
            confusion[expected, result.exercise or "waiting"] += 1
    total = sum(confusion.values())
    correct = sum(n for (a, b), n in confusion.items() if a == b)
    classes = {}
    for name in (*COUNTER_RULES, "waiting"):
        n = sum(k for (a, b), k in confusion.items() if a == name)
        classes[name] = dict(labeled=n, recall=confusion[name, name] / n if n else None,
                             reps=actual[name], expected=expected_reps[name] if annotated_reps else None)
    expected_count = sum(hits.values()) + sum(missed.values())
    assessed = dict(hits=dict(hits), missed=dict(missed), extra=dict(extra),
                    attempts=annotated_errors,
                    recall=sum(hits.values()) / expected_count if expected_count else None)
    return dict(error_assessment=assessed, frames=total, unlabeled=skipped, accuracy=correct / total if total else None,
                classes=classes, errors=dict(actual_errors),
                expected_errors=dict(expected_errors) if annotated_errors else None,
                confusion=[{"label": a, "prediction": b, "count": n}
                           for (a, b), n in sorted(confusion.items())])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Evaluate labeled feature sequences")
    parser.add_argument("jsonl")
    args = parser.parse_args()
    print(json.dumps(evaluate(args.jsonl), ensure_ascii=False, indent=2))
