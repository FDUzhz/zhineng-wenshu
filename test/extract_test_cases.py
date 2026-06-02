#!/usr/bin/env python3
"""Extract Q&A test cases from question_answer_for_test.md."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_MD = ROOT / "question_answer_for_test.md"

QUESTION_HEADER = re.compile(r"^###\s+(Q-[A-Za-z0-9]+)\s*·\s*(.+?)\s*$", re.MULTILINE)
INDICATOR_PATTERN = re.compile(r"\*\*对应指标\*\*:\s*(.+)")
SQL_BLOCK_PATTERN = re.compile(r"```sql\s*([\s\S]*?)```")

PARAM_HINTS = {
    "某活动": "activity_id",
    "某门店": "store_id",
    "某经销商": "dealer_id",
    "某产品": "product_code",
    "某个会员": "member_id",
}

SERIES_BY_CHAPTER = [
    (r"## 一、会员类", "M"),
    (r"## 二、门店动销", "C"),
    (r"## 三、会员活动", "K"),
    (r"## 四、活动复盘", "A"),
    (r"## 五、渠道分布", "D"),
    (r"## 六、防窜货", "F"),
    (r"## 八、仓库出入", "W"),
    (r"## 九、产品库存", "P"),
    (r"## 十、防伪码", "S"),
]


def _detect_series(content: str, question_id: str, indicator: str | None) -> str:
    pos = content.find(f"### {question_id}")
    prefix = content[:pos] if pos >= 0 else content
    series = "?"
    for pattern, code in SERIES_BY_CHAPTER:
        if re.search(pattern, prefix):
            series = code
    if indicator and re.match(r"[A-Z]-", indicator):
        series = indicator.split("-", 1)[0]
    return series


def _get_question_block(content: str, index: int, headers: list[re.Match]) -> str:
    start = headers[index].end()
    if index + 1 < len(headers):
        end = headers[index + 1].start()
    else:
        end = len(content)

    block = content[start:end]
    appendix = re.search(r"^##\s", block, re.MULTILINE)
    if appendix:
        block = block[: appendix.start()]
    return block


def _count_extra_placeholders(sql: str) -> int:
    stripped = re.sub(r"CustomerId\s*=\s*\?", "", sql, flags=re.IGNORECASE)
    return stripped.count("?")


def _classify_case(question: str, sql_blocks: list[str], block: str) -> tuple[str, list[str]]:
    tags: list[str] = []
    primary_sql = sql_blocks[0] if sql_blocks else ""

    if not sql_blocks:
        tags.append("missing_sql")
        return "skip", tags

    if primary_sql.startswith("-- 待补充"):
        tags.append("sql_stub")
        return "skip", tags

    for hint, param_name in PARAM_HINTS.items():
        if hint in question:
            tags.append(f"needs_{param_name}")

    extra_placeholders = _count_extra_placeholders(primary_sql)
    if extra_placeholders:
        tags.append(f"extra_params:{extra_placeholders}")

    if len(sql_blocks) > 1:
        tags.append(f"multi_sql:{len(sql_blocks)}")

    if "应用层" in block:
        tags.append("app_layer_calc")

    if "待确认口径" in block or ("⚠️" in block and "待补充" in block):
        tags.append("caliber_pending")

    if any(tag.startswith("needs_") for tag in tags):
        return "parametric", tags

    if any(tag.startswith("extra_params:") for tag in tags):
        return "parametric", tags

    if "sql_stub" in tags or "missing_sql" in tags:
        return "skip", tags

    return "ready", tags


def extract_cases(md_path: Path) -> list[dict]:
    content = md_path.read_text(encoding="utf-8")
    headers = list(QUESTION_HEADER.finditer(content))
    cases: list[dict] = []

    for index, match in enumerate(headers):
        case_id = match.group(1)
        question = match.group(2).strip()
        block = _get_question_block(content, index, headers)

        indicator_match = INDICATOR_PATTERN.search(block)
        indicator = indicator_match.group(1).strip() if indicator_match else None

        sql_blocks = [item.strip() for item in SQL_BLOCK_PATTERN.findall(block) if item.strip()]
        status, tags = _classify_case(question, sql_blocks, block)
        primary_sql = sql_blocks[0] if sql_blocks else ""

        cases.append(
            {
                "id": case_id,
                "question": question,
                "sql": primary_sql,
                "indicator": indicator,
                "series": _detect_series(content, case_id, indicator),
                "status": status,
                "tags": tags,
                "extra_sqls": sql_blocks[1:] if len(sql_blocks) > 1 else [],
            }
        )

    return cases


def split_train_test(ready_cases: list[dict], train_ratio: float = 0.6) -> tuple[list[dict], list[dict]]:
    ordered = sorted(ready_cases, key=lambda item: item["id"])
    split_idx = max(1, int(len(ordered) * train_ratio))
    if split_idx >= len(ordered):
        split_idx = len(ordered) - 1
    return ordered[:split_idx], ordered[split_idx:]


def write_outputs(cases: list[dict], output_dir: Path, train_ratio: float) -> None:
    ready_cases = [case for case in cases if case["status"] == "ready"]
    parametric_cases = [case for case in cases if case["status"] == "parametric"]
    skipped_cases = [case for case in cases if case["status"] == "skip"]

    train_cases, test_cases = split_train_test(ready_cases, train_ratio=train_ratio)

    def slim(items: list[dict]) -> list[dict]:
        return [
            {
                "id": item["id"],
                "question": item["question"],
                "sql": item["sql"],
                "indicator": item["indicator"],
                "series": item["series"],
                "tags": item["tags"],
            }
            for item in items
        ]

    output_dir.mkdir(parents=True, exist_ok=True)

    payloads = {
        "evaluation_all_cases.json": cases,
        "evaluation_test_cases.json": slim(test_cases),
        "evaluation_train_cases.json": slim(train_cases),
        "evaluation_parametric_cases.json": slim(parametric_cases),
        "evaluation_skipped_cases.json": slim(skipped_cases),
    }

    for filename, payload in payloads.items():
        path = output_dir / filename
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  - {path.name}: {len(payload)} 条")

    example_params = {
        "_comment": "按 case id 填写参数；extra_params 按 SQL 中剩余 ? 的顺序绑定（CustomerId 会自动替换）",
        "Q-041": {
            "question_override": "春节抽奖活动的参与次数、参与人次、参与人数分别是多少？",
            "extra_params": [12345],
        },
        "Q-018": {
            "question_override": "查询会员 10001 的基本信息和当前可用积分？",
            "extra_params": [10001],
        },
        "Q-P04": {
            "question_override": "哪些产品库存低于 100 的安全库存预警线？",
            "extra_params": [100, 100, 100],
        },
    }
    example_path = output_dir / "test_params.example.json"
    example_path.write_text(json.dumps(example_params, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  - {example_path.name}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract TEXT2SQL evaluation cases from markdown.")
    parser.add_argument("--md", type=Path, default=DEFAULT_MD, help="Source markdown path")
    parser.add_argument("--out", type=Path, default=ROOT, help="Output directory")
    parser.add_argument("--train-ratio", type=float, default=0.6, help="Train split ratio for ready cases")
    args = parser.parse_args()

    if not args.md.exists():
        raise SystemExit(f"找不到源文件: {args.md}")

    cases = extract_cases(args.md)
    ready = sum(1 for case in cases if case["status"] == "ready")
    parametric = sum(1 for case in cases if case["status"] == "parametric")
    skipped = sum(1 for case in cases if case["status"] == "skip")

    print(f"解析完成: 总计 {len(cases)} 题 | ready={ready} | parametric={parametric} | skip={skipped}")
    print("输出文件:")
    write_outputs(cases, args.out, train_ratio=args.train_ratio)


if __name__ == "__main__":
    main()
