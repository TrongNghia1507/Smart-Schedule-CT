"""Turn HCMUS registration screenshots into editable fixed-task drafts."""

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Lock
from urllib.request import urlopen

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from .mapper import hh
from .parsers import DateTimeParser
from ..domain.models import Weekday

MAX_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_000_000
WEEKDAYS = {f"T{i + 2}": day.value for i, day in enumerate(Weekday) if i < 6}
WEEKDAYS["CN"] = Weekday.SUN.value
SCHEDULE = re.compile(
    r"(?<!\w)(T\s*[2-7]|CN)\s+(\d{1,2}\s*:\s*\d{2})\s*[-–—−]\s*"
    r"(\d{1,2}\s*:\s*\d{2})(?!\d)",
    re.IGNORECASE,
)
HEADERS = {
    "ten mh": "name",
    "lich lt": "lt",
    "lich th": "th",
    # On small headers the OCR model can miss the accented i in Lịch.
    "lch lt": "lt",
    "lch th": "th",
}
_VI_TESSDATA_URL = (
    "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/"
    "923915d4ced2a7235221788285785a29c4a42d4a/vie.traineddata"
)
_VI_TESSDATA_SHA256 = "79df64caf7bcfb2a27df5042ecb6121e196eada34da774956995747636d5bfa1"
_ocr_lock = Lock()


class HcmusOcrError(ValueError):
    """An upload or OCR problem that can be displayed on the input page."""


@dataclass(frozen=True)
class TextBlock:
    text: str
    box: tuple[int, int, int, int]

    @property
    def center(self):
        left, top, right, bottom = self.box
        return (left + right) / 2, (top + bottom) / 2


def load_timetable_image(content: bytes) -> Image.Image:
    if not content or len(content) > MAX_UPLOAD_BYTES:
        raise HcmusOcrError("Hãy chọn ảnh có dung lượng tối đa 8 MB.")
    try:
        with Image.open(BytesIO(content)) as source:
            if source.format not in {"PNG", "JPEG"}:
                raise HcmusOcrError("Chỉ hỗ trợ ảnh PNG hoặc JPEG.")
            if source.width * source.height > MAX_IMAGE_PIXELS:
                raise HcmusOcrError("Ảnh quá lớn. Hãy cắt quanh bảng lịch học.")
            return ImageOps.exif_transpose(source).convert("RGB")
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as exc:
        raise HcmusOcrError("Không mở được ảnh. Hãy chọn tệp PNG hoặc JPEG hợp lệ.") from exc


@lru_cache(maxsize=1)
def _ocr_engine():
    try:
        from paddleocr import PaddleOCR
    except ImportError as exc:
        raise HcmusOcrError('Chưa cài OCR. Chạy python -m pip install -e ".[ocr]" trong môi trường của app.') from exc

    return PaddleOCR(
        text_detection_model_name="PP-OCRv5_mobile_det",
        text_recognition_model_name="latin_PP-OCRv5_mobile_rec",
        device="cpu",
        cpu_threads=2,
        enable_mkldnn=False,
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
    )


def recognize_blocks(image: Image.Image) -> list[TextBlock]:
    image_bgr = np.asarray(image)[:, :, ::-1].copy()
    try:
        with _ocr_lock:
            results = _ocr_engine().predict(image_bgr)
        blocks = []
        for result in results:
            data = result.json["res"]
            for text, box in zip(data["rec_texts"], data["rec_boxes"], strict=True):
                if text.strip():
                    blocks.append(TextBlock(text.strip(), tuple(map(int, box))))
        return blocks
    except HcmusOcrError:
        raise
    except Exception as exc:
        raise HcmusOcrError(f"Không chạy được OCR ({exc}).") from exc


def _longest_run(line):
    changes = np.flatnonzero(np.diff(np.r_[False, line, False]))
    return (changes[1::2] - changes[::2]).max(initial=0)


def _line_centers(lines, min_length):
    indices = [i for i, line in enumerate(lines) if _longest_run(line) >= min_length]
    groups = []
    for index in indices:
        if not groups or index > groups[-1][-1] + 1:
            groups.append([])
        groups[-1].append(index)
    return [(group[0] + group[-1]) // 2 for group in groups]


def read_cell(blocks, box):
    left, top, right, bottom = box
    inside = []
    for block in blocks:
        x, y = block.center
        if left <= x < right and top <= y < bottom:
            inside.append((x, y, block))
    if not inside:
        return ""

    # Combine parts of one line left-to-right before joining wrapped lines.
    tolerance = max(2, median(block.box[3] - block.box[1] for _, _, block in inside) * .35)
    lines = []
    for x, y, block in sorted(inside, key=lambda item: item[1]):
        if not lines or y - lines[-1][0] > tolerance:
            lines.append((y, []))
        lines[-1][1].append((x, block.text))
    return " ".join(text for _, parts in lines for _, text in sorted(parts))


def _header_key(text):
    unaccented = unicodedata.normalize("NFKD", text.casefold())
    return " ".join("".join(c for c in unaccented if not unicodedata.combining(c)).split())


def _find_header(grid_pixels, blocks, y_edges):
    for top, bottom in zip(y_edges, y_edges[1:]):
        header_height = bottom - top - 1
        if header_height < 4:
            continue
        x_edges = _line_centers(grid_pixels[top + 1:bottom].T, header_height * .7)
        columns = {}
        for left, right in zip(x_edges, x_edges[1:]):
            field = HEADERS.get(_header_key(read_cell(blocks, (left, top, right, bottom))))
            if field:
                columns[field] = (left, right)
        if "name" in columns and ("lt" in columns or "th" in columns):
            return bottom, columns
    raise HcmusOcrError("Không tìm thấy cột Tên MH và Lịch LT/TH. Hãy dùng ảnh chụp bảng HCMUS có đủ tiêu đề.")


def _make_draft(name, source, **schedule):
    return {
        "include": bool(schedule),
        "name": name,
        "repeat": schedule.get("repeat", ""),
        "one_off_date": None,
        "start": schedule.get("start", ""),
        "end": schedule.get("end", ""),
        "prep_min": 0,
        "after_min": 0,
        "removable_when_busy": False,
        "source": source,
    }


def _parse_schedule(text):
    matches = list(SCHEDULE.finditer(text))
    schedules = []
    for match in matches:
        day, start, end = ("".join(value.upper().split()) for value in match.groups())
        start = DateTimeParser.time(start)
        end = DateTimeParser.time(end, end=True)
        if end <= start:
            raise ValueError("Giờ kết thúc phải sau giờ bắt đầu.")
        schedules.append(dict(repeat=WEEKDAYS[day], start=hh(start), end=hh(end)))

    # Room numbers are optional. Other text may contain a date or a week-specific restriction.
    remaining = SCHEDULE.sub("", text)
    remaining = re.sub(r"\(\s*[\w.]+\s*\)", "", remaining).strip(" ,;/")
    if not schedules or remaining:
        raise ValueError("Thiếu thứ, giờ hoặc có ghi chú cần kiểm tra.")
    return schedules


def _read_course(name, schedules):
    if not name:
        return [_make_draft("", " / ".join(text for _, text in schedules))], ["Có hàng chưa đọc được tên môn."]
    if not schedules:
        return [_make_draft(name, "")], [f"{name}: chưa có lịch LT hoặc TH trong ảnh."]
    drafts, issues = [], []
    for kind, text in schedules:
        title = f"{name} ({kind.upper()})"
        try:
            drafts.extend(_make_draft(title, text, **values) for values in _parse_schedule(text))
        except ValueError:
            drafts.append(_make_draft(title, text))
            issues.append(f"{title}: kiểm tra lại thứ và giờ trong ô lịch.")
    return drafts, issues


def _vietnamese_tessdata() -> Path:
    cache = Path.home() / ".cache" / "smart-schedule-ct" / "tessdata"
    target = cache / "vie.traineddata"
    with _ocr_lock:
        if target.is_file():
            return cache
        cache.mkdir(parents=True, exist_ok=True)
        with urlopen(_VI_TESSDATA_URL, timeout=15) as response:
            data = response.read(1_000_000)
        if sha256(data).hexdigest() != _VI_TESSDATA_SHA256:
            raise HcmusOcrError("Tệp OCR tiếng Việt tải về không hợp lệ.")
        with TemporaryDirectory(dir=cache) as staging:
            model = Path(staging) / target.name
            model.write_bytes(data)
            model.replace(target)
    return cache


def _recognize_vietnamese_names(image, column, row_edges):
    try:
        from tesserocr import PSM, PyTessBaseAPI
    except ImportError as exc:
        raise HcmusOcrError('Để đọc đủ tên môn tiếng Việt, cập nhật bằng python -m pip install -e ".[ocr]".') from exc

    left, right = column
    names = []
    try:
        with PyTessBaseAPI(path=str(_vietnamese_tessdata()), lang="vie", psm=PSM.SINGLE_BLOCK) as reader:
            for top, bottom in zip(row_edges, row_edges[1:]):
                if right - left <= 4 or bottom - top <= 4:
                    names.append("")
                    continue
                crop = image.crop((left + 2, top + 2, right - 2, bottom - 2)).convert("L")
                scale = min(3, max(1, 1200 // crop.width))
                crop = ImageOps.autocontrast(crop).resize(
                    (crop.width * scale, crop.height * scale), Image.Resampling.LANCZOS,
                )
                reader.SetImage(crop)
                names.append(" ".join(reader.GetUTF8Text().split()))
    except (OSError, RuntimeError) as exc:
        raise HcmusOcrError("Chưa đọc lại được tên môn bằng OCR tiếng Việt. Hãy kiểm tra tên trong bảng.") from exc
    return names


def _restore_missing_vietnamese_chars(original, candidate):
    if not original:
        return candidate
    candidate = unicodedata.normalize("NFC", candidate)
    original_key = " ".join(unicodedata.normalize("NFC", original).casefold().split())
    candidate_key = " ".join(candidate.casefold().split())
    if len(candidate_key) <= len(original_key):
        return original

    # Match every recognized character in order. Permit only omitted accented letters.
    recognized = iter(original_key)
    current = next(recognized, None)
    for char in candidate_key:
        if char == current:
            current = next(recognized, None)
        elif not any(unicodedata.combining(part) for part in unicodedata.normalize("NFD", char)):
            return original
    return candidate if current is None else original

def extract_hcmus_drafts(image: Image.Image, blocks: list[TextBlock]):
    """Group OCR blocks into cells, then read complete HCMUS course rows."""
    if not blocks:
        raise HcmusOcrError("OCR chưa đọc được chữ nào. Hãy thử ảnh rõ hơn.")
    gray = np.asarray(image.convert("L"))
    # The HCMUS web table uses light gray borders. Require long continuous
    # strokes so text and controls do not become cell boundaries.
    grid_pixels = (gray >= 145) & (gray <= 235)
    y_edges = _line_centers(grid_pixels, max(24, image.width * .4))
    header_end, columns = _find_header(grid_pixels, blocks, y_edges)
    table_left = min(left for left, right in columns.values())
    table_right = max(right for left, right in columns.values())
    body_edges = _line_centers(
        grid_pixels[header_end:, table_left:table_right],
        (table_right - table_left) * .9,
    )
    row_edges = [header_end, *(header_end + y for y in body_edges if y > 0)]
    drafts, issues = [], []
    try:
        vietnamese_names = _recognize_vietnamese_names(image, columns["name"], row_edges)
    except HcmusOcrError as exc:
        issues.append(str(exc))
        vietnamese_names = [""] * (len(row_edges) - 1)
    for top, bottom, corrected_name in zip(row_edges[:-1], row_edges[1:], vietnamese_names, strict=True):
        cells = {
            field: read_cell(blocks, (left, top, right, bottom))
            for field, (left, right) in columns.items()
        }
        name = _restore_missing_vietnamese_chars(cells["name"], corrected_name)
        schedules = [(kind, text) for kind, text in cells.items() if kind != "name" and text]
        if name or schedules:
            row_drafts, row_issues = _read_course(name, schedules)
            drafts.extend(row_drafts)
            issues.extend(row_issues)
    if any(table_left <= x < table_right and y >= row_edges[-1] for x, y in (b.center for b in blocks)):
        issues.append("Có chữ bên dưới đường kẻ cuối. Hãy kiểm tra xem ảnh có bị cắt mất hàng cuối không.")
    if len(columns) < 3:
        issues.append("Chỉ đọc được một trong hai cột Lịch LT và Lịch TH. Hãy kiểm tra phần còn lại của bảng.")
    if not drafts:
        raise HcmusOcrError("Không đọc được hàng môn học đầy đủ. Hãy thử ảnh có đủ các hàng lịch.")
    return drafts, issues
