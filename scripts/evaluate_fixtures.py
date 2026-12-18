"""Offline regression evaluation on the small bundled provenance fixtures.

This is a sanity check, not a benchmark of real-world accuracy: only ten
pre-existing fixtures are included. Run from the project root:

    python scripts/evaluate_fixtures.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aidetector.config import load_settings  # noqa: E402
from aidetector.orchestrator import scan_image  # noqa: E402


def main() -> int:
    settings = load_settings()
    fixture_root = ROOT / "tests" / "fixtures"
    rows = []
    started_all = time.perf_counter()
    for truth in ("generated", "real"):
        for image in sorted((fixture_root / truth).glob("*.jpg")):
            started = time.perf_counter()
            report = scan_image(str(image), settings, mode="offline")
            elapsed = time.perf_counter() - started
            a = report["assessment"]
            rows.append(
                {
                    "file": str(image.relative_to(fixture_root)).replace("\\", "/"),
                    "reference_class": truth,
                    "weighted_percent": a["percent"],
                    "verdict_id": a["verdict_id"],
                    "confidence_id": a["confidence_id"],
                    "elapsed_s": round(elapsed, 3),
                    "scores": {
                        e["id"]: round(float(e["ai_probability"]), 6)
                        for e in report["engines"]
                        if e["status"] == "ok" and e["ai_probability"] is not None
                    },
                }
            )
            print(f"{truth:9} {image.name:18} {a['percent']:>3}%  {a['verdict_label']:<14} {elapsed:.2f}s")

    def direction_ok(row):
        return (row["reference_class"] == "generated" and row["weighted_percent"] >= 50) or (
            row["reference_class"] == "real" and row["weighted_percent"] < 50
        )

    result = {
        "note": "Smoke/regression fixture summary only — not a representative accuracy estimate. Labels are source-dataset provenance, not independent forensic ground truth.",
        "date": time.strftime("%Y-%m-%d %H:%M:%S %z"),
        "mode": "offline",
        "fixture_count": len(rows),
        "direction_accuracy_on_fixtures": sum(1 for row in rows if direction_ok(row)) / len(rows),
        "high_confidence_count": sum(1 for row in rows if row["confidence_id"] == "high"),
        "elapsed_total_s": round(time.perf_counter() - started_all, 3),
        "rows": rows,
    }
    target = ROOT / "reports" / "fixture-local-eval.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nFixtures: {len(rows)}, directional correctness: {result['direction_accuracy_on_fixtures']:.0%}, high-confidence results: {result['high_confidence_count']}")
    print("Report:", target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

