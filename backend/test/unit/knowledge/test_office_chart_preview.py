from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import yuxi.infrastructure.document_parsing.parser as parser_unified


def test_docling_chart_without_bitmap_skips_placeholder_and_keeps_later_images(tmp_path: Path, monkeypatch):
    """只有数据表的图表不产生位图，也不打乱后续图片占位。"""
    from PIL import Image

    doc = SimpleNamespace(
        export_to_markdown=lambda: "Before\n\n<!-- image -->\n\nAfter\n\n<!-- image -->\n\nEnd",
        pictures=[
            SimpleNamespace(image=None, meta=SimpleNamespace(tabular_chart=object())),
            SimpleNamespace(image=SimpleNamespace(pil_image=Image.new("RGB", (2, 2))), meta=None),
        ],
    )
    monkeypatch.setattr(parser_unified, "_convert_office_document", lambda path: doc)

    markdown = parser_unified._convert_with_docling(Path("demo.docx"), tmp_path)

    assert "<!-- image -->" not in markdown
    assert "![image](images/figure-002.png)" in markdown
    assert (tmp_path / "images" / "figure-002.png").is_file()
