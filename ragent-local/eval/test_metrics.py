# -*- coding: utf-8 -*-
"""run_eval.py 中确定性指标函数的离线单测（不依赖后端/LLM，可在任意环境跑）。

用法（在 ragent-local/eval 目录下）：
    python -m unittest test_metrics -v
"""
import json
import unittest
from pathlib import Path

import compare_reports
import run_eval


class InlineCitationTest(unittest.TestCase):
    def test_canonical_link(self):
        mode, det = run_eval.parse_inline_citations("星云计划试用期为 30 天。[1](#cite-1)")
        self.assertEqual(mode, "canonical")
        self.assertEqual(det["canonical"], 1)
        self.assertEqual(det["plain"], 0)

    def test_plain_only(self):
        mode, det = run_eval.parse_inline_citations("星云计划试用期为 30 天。[1][2]")
        self.assertEqual(mode, "plain")
        self.assertEqual(det["plain"], 2)

    def test_placeholder_copy(self):
        mode, det = run_eval.parse_inline_citations("星云计划试用期为 30 天。[N](#cite-1)")
        self.assertEqual(mode, "placeholder")
        self.assertEqual(det["placeholder"], 1)

    def test_backtick_wrapped(self):
        mode, det = run_eval.parse_inline_citations("试用期为 30 天。`[1](#cite-1)`")
        self.assertEqual(mode, "backtick")
        self.assertEqual(det["backtick"], 1)

    def test_mismatch_index(self):
        mode, det = run_eval.parse_inline_citations("试用期为 30 天。[1](#cite-2)")
        self.assertEqual(mode, "mismatch")
        self.assertEqual(det["mismatch"], 1)

    def test_no_marker(self):
        mode, det = run_eval.parse_inline_citations("星云计划试用期为 30 天。")
        self.assertEqual(mode, "none")
        self.assertEqual(det["canonical"], 0)


class SentenceStatsTest(unittest.TestCase):
    def test_one_cited_sentence(self):
        self.assertEqual(run_eval.sentence_stats("星云计划的标准版每月报价是 1999 元。[1](#cite-1)"), (1, 1))

    def test_two_sentences_same_line(self):
        ans = "星云计划的标准版每月报价是 1999 元。[1](#cite-1) 企业版每月报价是 8999 元。[2](#cite-2)"
        self.assertEqual(run_eval.sentence_stats(ans), (2, 2))

    def test_citation_on_own_line_merged_back(self):
        ans = "同一主体累计采购 10 个及以上知识库授权可以享受 85 折的折扣。\n\n[1](#cite-1)"
        self.assertEqual(run_eval.sentence_stats(ans), (1, 1))

    def test_uncited_sentence(self):
        self.assertEqual(run_eval.sentence_stats("这是一句没有角标而且足够长的正文内容。"), (1, 0))


class DocNameLeakTest(unittest.TestCase):
    NAMES = ["星云计划运维手册.md", "星云计划产品FAQ.md"]

    def test_full_filename_in_answer(self):
        ans = "根据《星云计划运维手册.md》中的备份策略，备份保留 14 天。[1](#cite-1)"
        self.assertEqual(run_eval.detect_docname_leaks(ans, self.NAMES), ["星云计划运维手册.md"])

    def test_title_without_suffix(self):
        ans = "星云计划产品FAQ中说明，支持上传 Markdown 文档。[1](#cite-1)"
        self.assertEqual(run_eval.detect_docname_leaks(ans, self.NAMES), ["星云计划产品FAQ.md"])

    def test_clean_answer(self):
        ans = "数据库每天凌晨 2:00 做一次全量备份，备份保留 14 天。[1](#cite-1)"
        self.assertEqual(run_eval.detect_docname_leaks(ans, self.NAMES), [])


class RefusalTest(unittest.TestCase):
    def test_refusal_markers(self):
        self.assertTrue(run_eval.refused("资料中未提及星云计划文档分块是否支持自定义分块规则。"))
        self.assertFalse(run_eval.refused("星云计划的标准版每月报价是 1999 元。[1](#cite-1)"))


class EvalSetIntegrityTest(unittest.TestCase):
    """评测集自身的一致性检查：题量/题型分布/必填字段/文档名都能在语料里找到。"""

    @classmethod
    def setUpClass(cls):
        here = Path(__file__).resolve().parent
        cls.rows = [json.loads(line) for line in (here / "eval_set.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        cls.corpus = {p.name for p in (here / "corpus").glob("*.md")}

    def test_count_and_distribution(self):
        self.assertEqual(len(self.rows), 150)
        counts = {}
        for r in self.rows:
            counts[r["type"]] = counts.get(r["type"], 0) + 1
        self.assertEqual(counts, {"single": 71, "multi": 42, "refuse": 19, "multi_turn": 18})

    def test_unique_ids(self):
        ids = [r["id"] for r in self.rows]
        self.assertEqual(len(ids), len(set(ids)))

    def test_required_fields(self):
        for r in self.rows:
            rid = r["id"]
            if r["type"] == "refuse":
                self.assertTrue(r.get("refuse"), rid)
                self.assertTrue(r.get("question"), rid)
                continue
            question = r.get("question") or " ".join(r.get("turns") or [])
            self.assertTrue(question.strip(), rid)
            self.assertTrue(r.get("answer_keywords"), rid)
            self.assertTrue(r.get("expected_doc") or r.get("expected_docs"), rid)
            for keyword_group in r["answer_keywords"]:
                self.assertTrue(keyword_group and all(str(k).strip() for k in keyword_group), rid)

    def test_expected_docs_exist_in_corpus(self):
        for r in self.rows:
            docs = list(r.get("expected_docs") or [])
            if r.get("expected_doc"):
                docs.append(r["expected_doc"])
            for doc in docs:
                self.assertIn(doc, self.corpus, f"{r['id']} 引用了不存在的文档 {doc}")


class CompareReportsTest(unittest.TestCase):
    @staticmethod
    def _report(ok_map, accuracy):
        return {
            "summary": {"accuracy": accuracy},
            "details": [{"id": i, "ok": ok} for i, ok in ok_map.items()],
        }

    def test_regression_detected(self):
        base = self._report({"a": True, "b": True}, 100.0)
        cand = self._report({"a": True, "b": False}, 50.0)
        diff = compare_reports.diff_reports(base, cand)
        self.assertEqual(diff["regressed"], ["b"])
        self.assertEqual(diff["fixed"], [])
        self.assertEqual(diff["comparable"]["candidate"], 50.0)

    def test_ignore_removes_regression_from_comparable_accuracy(self):
        base = self._report({"a": True, "b": True}, 100.0)
        cand = self._report({"a": True, "b": False}, 50.0)
        diff = compare_reports.diff_reports(base, cand, ignore={"b"})
        self.assertEqual(diff["regressed"], [])
        self.assertEqual(diff["ignored_regressions"], ["b"])
        self.assertEqual(diff["comparable"]["baseline"], 100.0)
        self.assertEqual(diff["comparable"]["candidate"], 100.0)

    def test_fixed_item(self):
        base = self._report({"a": True, "b": False}, 50.0)
        cand = self._report({"a": True, "b": True}, 100.0)
        diff = compare_reports.diff_reports(base, cand)
        self.assertEqual(diff["fixed"], ["b"])
        self.assertEqual(diff["regressed"], [])

    def test_latency_worse_flagged(self):
        base = self._report({"a": True}, 100.0)
        base["summary"].update({"avg_latency_s": 4.0, "inline_citation_rate": 80.0})
        cand = self._report({"a": True}, 100.0)
        cand["summary"].update({"avg_latency_s": 5.0, "inline_citation_rate": 70.0})
        rows = {r["key"]: r for r in compare_reports.diff_reports(base, cand)["metrics"]}
        self.assertTrue(rows["avg_latency_s"]["worse"])
        self.assertTrue(rows["inline_citation_rate"]["worse"])


if __name__ == "__main__":
    unittest.main()
