#!/usr/bin/env python3
"""Evaluate table retrieval from JSON/JSONL or an existing evaluation CSV."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.retrieval_evaluation import evaluate_table_retrieval


def load_cases(path: Path) -> list[dict]:
    if path.suffix.lower() == ".jsonl":
        return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    if path.suffix.lower() == ".json":
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value["cases"] if isinstance(value, dict) else value
    if path.suffix.lower() == ".csv":
        cases = []
        with path.open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                if row.get("Prompt诊断"):
                    diagnostic = json.loads(row["Prompt诊断"])
                    cases.append({
                        "id": row.get("题号"),
                        "question": row.get("提问"),
                        "expected_tables": diagnostic.get("standard_tables") or [],
                        "retrieved_tables": (
                            diagnostic.get("prompt_ddl_tables_ranked")
                            or diagnostic.get("prompt_ddl_tables") or []
                        ),
                        # Historical Prompt诊断 stores prompt_ddl_tables as a
                        # sorted set, not retrieval order. Treating its first K
                        # values as Top-K produced a misleading metric.
                        "retrieval_is_ranked": bool(diagnostic.get("prompt_ddl_tables_ranked")),
                    })
                else:
                    cases.append({
                        "id": row.get("id") or row.get("题号"),
                        "question": row.get("question") or row.get("提问") or "",
                        "expected_tables": json.loads(row.get("expected_tables") or "[]"),
                        "retrieved_tables": json.loads(row.get("retrieved_tables") or "[]"),
                        "retrieval_is_ranked": str(row.get("retrieval_is_ranked") or "true").lower()
                            not in {"false", "0", "no"},
                    })
        return cases
    raise ValueError("仅支持 .json、.jsonl 或 .csv 评测集")


def main() -> int:
    parser = argparse.ArgumentParser(description="计算表召回 Recall@K、Precision@K 和整题完整召回率")
    parser.add_argument("input", type=Path)
    parser.add_argument("--ks", default="1,3,5,8", help="逗号分隔的 K 值")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    ks = tuple(int(item.strip()) for item in args.ks.split(",") if item.strip())
    result = evaluate_table_retrieval(load_cases(args.input), ks)
    output = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(output + "\n", encoding="utf-8")
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
