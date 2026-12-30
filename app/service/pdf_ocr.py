"""CPU OCR fallback for scanned PDF pages."""
from dataclasses import dataclass
import logging
import math
from threading import Lock
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

_engine = None
_engine_init_lock = Lock()
_engine_call_lock = Lock()


@dataclass(frozen=True)
class OCRPageResult:
    text: str
    confidence: Optional[float]


class PDFOCRError(RuntimeError):
    """Raised when a page that needs OCR cannot be processed safely."""


def _get_engine():
    global _engine

    with _engine_init_lock:
        if _engine is None:
            try:
                from rapidocr import RapidOCR
                _engine = RapidOCR()
            except Exception as error:
                raise PDFOCRError(
                    "OCR 引擎初始化失败，请确认 rapidocr 和 onnxruntime 已正确安装"
                ) from error

    return _engine


def ocr_pdf_pages(
    file_path: str,
    page_numbers: List[int],
    render_scale: float = 2.5,
) -> Dict[int, OCRPageResult]:
    """Render selected one-based PDF pages and recognize their text."""
    if not math.isfinite(render_scale) or render_scale <= 0:
        raise ValueError("PDF OCR 渲染比例必须大于 0")

    try:
        import pypdfium2 as pdfium
    except ImportError as error:
        raise PDFOCRError(
            "PDF 渲染依赖未安装，请安装 pypdfium2"
        ) from error

    try:
        document = pdfium.PdfDocument(file_path)
    except Exception as error:
        raise PDFOCRError(f"PDFium 无法打开文件：{error}") from error

    results: Dict[int, OCRPageResult] = {}

    try:
        engine = _get_engine()

        for page_number in page_numbers:
            page = None
            bitmap = None
            image = None

            try:
                page = document[page_number - 1]
                page_width, page_height = page.get_size()
                longest_side = max(page_width, page_height)
                if longest_side <= 0:
                    raise ValueError("PDF 页面尺寸无效")

                # Cap rendered dimensions so an unusual PDF page cannot allocate
                # an unexpectedly large image buffer.
                effective_scale = min(render_scale, 6000 / longest_side)

                # RapidOCR's shared model instance is protected because uploads
                # may be parsed concurrently by FastAPI worker threads.
                with _engine_call_lock:
                    bitmap = page.render(scale=effective_scale, rotation=0)
                    image = bitmap.to_pil()
                    result = engine(image)

                text_lines = getattr(result, "txts", None) or ()
                score_lines = getattr(result, "scores", None) or ()
                recognized_lines = [
                    line.strip()
                    for line in text_lines
                    if isinstance(line, str) and line.strip()
                ]
                confidence_values = []
                for score in score_lines:
                    try:
                        confidence_values.append(float(score))
                    except (TypeError, ValueError):
                        continue

                results[page_number] = OCRPageResult(
                    text="\n".join(recognized_lines),
                    confidence=(
                        sum(confidence_values) / len(confidence_values)
                        if confidence_values
                        else None
                    ),
                )
            except Exception as error:
                raise PDFOCRError(
                    f"第 {page_number} 页 OCR 失败：{type(error).__name__}: {error}"
                ) from error
            finally:
                for resource in (image, bitmap, page):
                    if resource is None:
                        continue
                    try:
                        resource.close()
                    except Exception:
                        logger.warning(
                            "释放 PDF OCR 资源失败 page=%s resource=%s",
                            page_number,
                            type(resource).__name__,
                            exc_info=True,
                        )
    finally:
        document.close()

    return results