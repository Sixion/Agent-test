#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""评测回归门禁：对比两份 run_eval 报告（基线 vs 候选），报告指标变化与逐题回归。

用法（在 ragent-local/eval 目录下）：
    python compare_reports.py final150-v5-cite-audit final150-v6
    python compare_reports.py eval/reports/eval-final150-v2-judge-20261230-105855.json eval/reports/eval-final150-v6-20261230-140602.json
    python compare_reports.py final150-v5-cite-audit final150-v6 --ignore L08,cal02

参数可以是报告文件路径，也可以是 reports/ 下报告名的唯一片段（自动取最新一份）。
退出码：无回归 0；存在非忽略项的 PASS→FAIL 回归，或总正确率下降超过 --max-accuracy-drop，返回 1。
已知小模型波动题（`L08`/`cal02`）默认不自动忽略，需用 --ignore 显式声明，避免把真实回归一起放掉。
"""
import argparse
import glob
import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
REPORT_DIR = BASE_DIR / "reports"

# (summary key, 展示名, 是否越大越好)
METRICS = [
    ("accuracy", "总正确率", True),
    ("answer_accuracy", "答案准确率（非拒答）", True),
    ("retrieval_hit_rate", "检索命中率", True),
    ("top1_doc_accuracy", "Top1 文档准确率", True),
    ("doc_mrr", "Doc-level MRR", True),
    ("refusal_accuracy", "拒答正确率", True),
    ("numeric_support_rate", "数字可溯源率", True),
    ("judge_supported_rate", "LLM 裁判支持率", True),
    ("inline_citation_rate", "行内角标规范率", True),
    ("docname_clean_rate", "正文不报文档名", True),
    ("sentence_citation_rate", "句子级角标覆盖率", True),
    ("cite_audit_support_rate", "逐句引用归因支持率", True),
    ("avg_latency_s", "平均耗时(s)", False),
    ("p95_latency_s", "P95 耗时(s)", False),
    ("avg_first_token_s", "首字耗时(s)", False),
]


def resolve_report(arg: str) -> Path:
    path = Path(arg)
    if path.is_file():
        return path
    matches = sorted(REPORT_DIR.glob(f"*{arg}*.json"))
    if not matches:
        matches = sorted((BASE_DIR / arg).glob("*.json")) if (BASE_DIR / arg).is_dir() else []
    if not matches:
        raise SystemExit(f"找不到报告：{arg}")
    return matches[-1]


def load_report(path: Path):
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["summary"], data.get("details") or []


def diff_reports(baseline, candidate, ignore=frozenset()):
    """对比两份报告（dict：summary + details），返回指标变化与逐题回归/修复清单。"""
    base_sum, base_items = baseline["summary"], baseline["details"]
    cand_sum, cand_items = candidate["summary"], candidate["details"]
    metric_rows = []
    for key, label, higher_better in METRICS:
        b, c = base_sum.get(key), cand_sum.get(key)
        if b is None or c is None:
            continue
        delta = round(c - b, 2) if isinstance(b, (int, float)) and isinstance(c, (int, float)) else None
        worse = None
        if delta is not None and higher_better:
            worse = c < b
        elif delta is not None and not higher_better:
            worse = c > b
        metric_rows.append({"key": key, "label": label, "baseline": b, "candidate": c,
                            "delta": delta, "worse": bool(worse)})
    base_ok = {r["id"]: bool(r.get("ok")) for r in base_items}
    cand_ok = {r["id"]: bool(r.get("ok")) for r in cand_items}
    common = sorted(set(base_ok) & set(cand_ok))
    regressed = [i for i in common if base_ok[i] and not cand_ok[i] and i not in ignore]
    ignored_regressions = [i for i in common if base_ok[i] and not cand_ok[i] and i in ignore]
    fixed = [i for i in common if not base_ok[i] and cand_ok[i]]
    # 检索层面的退化单独列出（不进退出码）：基线 Top1 命中、候选未命中
    base_top1 = {r["id"]: r.get("top1_hit") for r in base_items}
    cand_top1 = {r["id"]: r.get("top1_hit") for r in cand_items}
    top1_regressed = [i for i in common if base_top1.get(i) is True and cand_top1.get(i) is False]
    # 剔除 --ignore 题后的可比正确率：忽略的题不参与门禁判定，避免「已声明波动」仍被正确率卡住
    kept = [i for i in common if i not in ignore]
    comparable = {
        "baseline": round(100.0 * sum(1 for i in kept if base_ok[i]) / len(kept), 2) if kept else None,
        "candidate": round(100.0 * sum(1 for i in kept if cand_ok[i]) / len(kept), 2) if kept else None,
        "total": len(kept),
    }
    return {
        "metrics": metric_rows,
        "regressed": regressed,
        "ignored_regressions": ignored_regressions,
        "fixed": fixed,
        "top1_regressed": top1_regressed,
        "comparable": comparable,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="对比两份评测报告，做回归门禁")
    ap.add_argument("baseline")
    ap.add_argument("candidate")
    ap.add_argument("--ignore", default="", help="忽略回归的题号，逗号分隔（如 L08,cal02）")
    ap.add_argument("--max-accuracy-drop", type=float, default=0.0, help="允许的总正确率下降百分点，默认 0")
    args = ap.parse_args(argv)
    ignore = {x.strip() for x in args.ignore.split(",") if x.strip()}

    bp, cp = resolve_report(args.baseline), resolve_report(args.candidate)
    base = {"summary": None, "details": None}
    bs, bd = load_report(bp)
    cs, cd = load_report(cp)
    diff = diff_reports({"summary": bs, "details": bd}, {"summary": cs, "details": cd}, ignore)

    print(f"基线：{bp.name}")
    print(f"候选：{cp.name}\n")
    print("| 指标 | 基线 | 候选 | 变化 |")
    print("|---|---|---|---|")
    for row in diff["metrics"]:
        flag = " ↓" if row["worse"] else ""
        delta = "-" if row["delta"] is None else f"{row['delta']:+}"
        print(f"| {row['label']} | {row['baseline']} | {row['candidate']} | {delta}{flag} |")
    print()
    if diff["regressed"]:
        print(f"新增回归（基线 PASS → 候选 FAIL）：{', '.join(diff['regressed'])}")
    else:
        print("新增回归（基线 PASS → 候选 FAIL）：无")
    if diff["ignored_regressions"]:
        print(f"已忽略的回归（--ignore）：{', '.join(diff['ignored_regressions'])}")
    if diff["fixed"]:
        print(f"修复（基线 FAIL → 候选 PASS）：{', '.join(diff['fixed'])}")
    if diff["top1_regressed"]:
        print(f"Top1 文档命中退化（仅提示，不阻断）：{', '.join(diff['top1_regressed'])}")

    comp = diff["comparable"]
    if ignore and comp["baseline"] is not None:
        acc_b, acc_c = comp["baseline"], comp["candidate"]
        acc_label = f"剔除 --ignore 后 {comp['total']} 题正确率"
    else:
        acc_b, acc_c = bs.get("accuracy"), cs.get("accuracy")
        acc_label = "总正确率"
    accuracy_drop = (acc_b - acc_c) if isinstance(acc_b, (int, float)) and isinstance(acc_c, (int, float)) else 0
    failed = bool(diff["regressed"]) or accuracy_drop > args.max_accuracy_drop + 1e-9
    print()
    if failed:
        print(f"门禁结果：FAIL（新增回归 {len(diff['regressed'])} 题，{acc_label}变化 {acc_c - acc_b:+.1f}pp）")
        return 1
    print(f"门禁结果：PASS（{acc_label}变化 {acc_c - acc_b:+.1f}pp）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
