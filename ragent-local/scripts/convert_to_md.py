#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把 .docx 转成 Markdown，绕过未配置 MinerU 时 docx 无法解析的问题（上传转换后的 .md 即可）。

用法：
    python scripts/convert_to_md.py 输入.docx [输出.md]

只依赖 python-docx（pip install python-docx）。支持标题、正文、列表、表格（转为 Markdown 表格）。
注意：这是演示/兜底用的轻量转换，不还原图片、复杂版式、公式；高保真仍走 MinerU（需 MINERU_API_KEY）。
"""
import sys
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph


def iter_block_items(parent):
    body = parent.element.body
    for child in body.iterchildren():
        if child.tag == qn("w:p"):
            yield Paragraph(child, parent)
        elif child.tag == qn("w:tbl"):
            yield Table(child, parent)


def table_to_md(table: Table) -> str:
    rows = []
    for row in table.rows:
        cells = [c.text.strip().replace("\n", " ").replace("|", "\\|") for c in row.cells]
        rows.append("| " + " | ".join(cells) + " |")
    if not rows:
        return ""
    header = rows[0]
    sep = "| " + " | ".join(["---"] * len(table.rows[0].cells)) + " |"
    return "\n".join([header, sep] + rows[1:])


def convert(src: Path) -> str:
    doc = Document(str(src))
    lines = []
    for block in iter_block_items(doc):
        if isinstance(block, Paragraph):
            text = block.text.strip()
            if not text:
                continue
            style = (block.style.name or "").lower() if block.style else ""
            if style.startswith("heading") or style.startswith("标题"):
                digits = "".join(ch for ch in style if ch.isdigit())
                level = int(digits) if digits else 1
                lines.append("#" * min(max(level, 1), 6) + " " + text)
            elif "list" in style or "列表" in style:
                lines.append("- " + text)
            else:
                lines.append(text)
            lines.append("")
        else:
            md = table_to_md(block)
            if md:
                lines.append(md)
                lines.append("")
    return "\n".join(lines).strip() + "\n"


def main():
    if len(sys.argv) < 2:
        print("usage: python convert_to_md.py input.docx [output.md]")
        raise SystemExit(2)
    src = Path(sys.argv[1])
    dst = Path(sys.argv[2]) if len(sys.argv) > 2 else src.with_suffix(".md")
    md = convert(src)
    dst.write_text(md, encoding="utf-8")
    print(f"converted: {src} -> {dst} ({len(md)} chars)")


if __name__ == "__main__":
    main()
