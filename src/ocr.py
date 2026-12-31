"""本机 CPU 识别。模型随 rapidocr_onnxruntime 安装，运行时不访问网络。"""
from __future__ import annotations

import sys
from functools import lru_cache
from importlib.util import find_spec
from threading import Lock

from .models import ROOT
from .vision import image_png

_PRIVATE_LIBS = ROOT / ".local" / "ocr"
_LOCK = Lock()
_PUNCTUATION = str.maketrans("０１２３４５６７８９．，％－", "0123456789.,%-")


def available() -> bool:
    return find_spec("rapidocr_onnxruntime") is not None or (
        _PRIVATE_LIBS / "rapidocr_onnxruntime" / "__init__.py"
    ).is_file()


@lru_cache(maxsize=1)
def _engine():
    if find_spec("rapidocr_onnxruntime") is None and _PRIVATE_LIBS.is_dir():
        # 也支持将离线依赖单独安装到本机目录，保持原有虚拟环境不变。
        if str(_PRIVATE_LIBS) not in sys.path:
            sys.path.append(str(_PRIVATE_LIBS))
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR(intra_op_num_threads=3, inter_op_num_threads=1)


def layout_text(boxes) -> str:
    """用文字框的纵向中心合并同一行，保留左右栏和同一行内的两笔金额。"""
    parts = []
    for points, text, _score in boxes:
        xs, ys = zip(*points)
        if text.strip():
            parts.append(((max(ys) + min(ys)) / 2, min(xs), max(ys) - min(ys),
                          text.strip().translate(_PUNCTUATION)))
    rows = []
    for y, x, height, text in sorted(parts):
        if not rows or y - baseline > min(height, line_height) * 0.55:
            baseline, line_height = y, height
            rows.append([])
        rows[-1].append((x, text))
    return "\n".join("  ".join(v for _, v in sorted(row)) for row in rows)


def recognize(data: bytes) -> str:
    normalized = image_png(data, limit=2000)
    with _LOCK:
        boxes, _ = _engine()(normalized)
    return layout_text(boxes or [])
