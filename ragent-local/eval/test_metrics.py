# -*- coding: utf-8 -*-
"""run_eval.py 中确定性指标函数的离线单测（不依赖后端/LLM，可在任意环境跑）。

用法（在 ragent-local/eval 目录下）：
    python -m unittest test_metrics -v
"""
import unittest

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


if __name__ == "__main__":
    unittest.main()
