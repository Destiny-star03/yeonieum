"""Bounded plain-text extraction of library files for AI templates. Never runs document content."""

import re
import struct
import zlib
from pathlib import Path
from struct import error as StructError
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from olefile import DEFECT_INCORRECT, OleFileIO
from pypdfium2 import PdfDocument, PdfiumError

from yeonieum.modules.documents.preview import PDF_LOCK

SUPPORTED = {".txt", ".csv", ".pdf", ".docx", ".hwpx", ".hwp", ".pptx"}
MAX_TEXT = 200_000
MAX_ENTRY = 20 * 1024 * 1024
MAX_PDF_PAGES = 200
CHUNK_SIZE = 1200
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
HP = "{http://www.hancom.co.kr/hwpml/2011/paragraph}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
HWP_PARA_TEXT = 67
# HWP control characters that take one code unit; every other code below 32 takes eight.
HWP_CHAR_CONTROLS = {0, 10, 13, *range(24, 32)}
HEADING = re.compile(
    r"^(?:#{1,3}\s|제\s*\d+\s*[장절조항]|[IVX]+\.\s|\d{1,2}\.\s|[가-하]\.\s|[□■◆◇▶●]\s?|\[[^\]]{1,30}\]$|【[^】]{1,30}】$)"
)
PERSONAL = {
    "전화번호": re.compile(r"(?<!\d)01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)"),
    "이메일 주소": re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),
    "주민등록번호": re.compile(r"(?<!\d)\d{6}[-\s]?[1-4]\d{6}(?!\d)"),
    "8자리 학번": re.compile(r"(?<![\d.-])20\d{6}(?![\d.-])"),
}
EXTRACTION_ERRORS = (
    OSError,
    ValueError,
    KeyError,
    IndexError,
    BadZipFile,
    StructError,
    zlib.error,
    ET.ParseError,
    PdfiumError,
    UnicodeError,
)


class Unreadable(ValueError):
    """The file has no extractable text for drafting."""


def _entry(archive, name):
    info = archive.getinfo(name)
    if info.file_size > MAX_ENTRY:
        raise Unreadable("문서 내부 항목이 너무 큽니다.")
    return archive.read(info)


def _plain(path):
    raw = path.read_bytes()[: MAX_TEXT * 4]
    for encoding in ("utf-8-sig", "cp949"):
        try:
            return [("para", line) for line in raw.decode(encoding).splitlines()]
        except UnicodeDecodeError:
            continue
    raise Unreadable("텍스트 인코딩을 확인하지 못했습니다.")


def _pdf(path):
    lines = []
    with PDF_LOCK, PdfDocument(path) as document:
        for index in range(min(len(document), MAX_PDF_PAGES)):
            page = document[index]
            try:
                text = page.get_textpage()
                try:
                    lines.extend(("para", line) for line in text.get_text_range().splitlines())
                finally:
                    text.close()
            finally:
                page.close()
    return lines


def _word_paragraph(node):
    text = "".join(t.text or "" for t in node.iter(W + "t"))
    style = node.find(f"{W}pPr/{W}pStyle")
    name = style.get(W + "val", "") if style is not None else ""
    return ("heading" if re.search(r"(?i)heading|title|제목", name) else "para", text)


def _docx(path):
    with ZipFile(path) as archive:
        root = ET.fromstring(_entry(archive, "word/document.xml"))
    body = root.find(W + "body")
    lines = []
    for node in body if body is not None else []:
        if node.tag == W + "p":
            lines.append(_word_paragraph(node))
        elif node.tag == W + "tbl":
            for row in node.iter(W + "tr"):
                cells = [
                    " ".join(_word_paragraph(p)[1] for p in cell.iter(W + "p"))
                    for cell in row.findall(W + "tc")
                ]
                lines.append(("row", " | ".join(cell.strip() for cell in cells)))
    return lines


def _hwpx(path):
    lines = []
    with ZipFile(path) as archive:
        sections = sorted(
            (n for n in archive.namelist() if re.fullmatch(r"Contents/section\d+\.xml", n)),
            key=lambda n: int(re.search(r"\d+", n).group()),
        )
        for name in sections:
            root = ET.fromstring(_entry(archive, name))
            for paragraph in root.iter(HP + "p"):
                text = "".join(
                    "".join(t.itertext())
                    for run in paragraph.findall(HP + "run")
                    for t in run.findall(HP + "t")
                )
                lines.append(("para", text))
    return lines


def _pptx(path):
    lines = []
    with ZipFile(path) as archive:
        slides = sorted(
            (n for n in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
            key=lambda n: int(re.search(r"\d+", n).group()),
        )
        for number, name in enumerate(slides, 1):
            lines.append(("heading", f"슬라이드 {number}"))
            root = ET.fromstring(_entry(archive, name))
            for paragraph in root.iter(A + "p"):
                lines.append(("para", "".join(t.text or "" for t in paragraph.iter(A + "t"))))
    return lines


def _hwp_text(body):
    count = len(body) // 2
    units = struct.unpack(f"<{count}H", body[: count * 2])
    text, index = [], 0
    while index < count:
        code = units[index]
        if code >= 32:
            text.append(code)
            index += 1
            continue
        if code == 9:
            text.append(9)
        elif code == 10:
            text.append(10)
        index += 1 if code in HWP_CHAR_CONTROLS else 8
    return struct.pack(f"<{len(text)}H", *text).decode("utf-16-le", errors="replace")


def _hwp_records(data):
    position = 0
    while position + 4 <= len(data):
        header = int.from_bytes(data[position : position + 4], "little")
        position += 4
        tag, size = header & 0x3FF, (header >> 20) & 0xFFF
        if size == 0xFFF:
            size = int.from_bytes(data[position : position + 4], "little")
            position += 4
        if tag == HWP_PARA_TEXT:
            for line in _hwp_text(data[position : position + size]).split("\n"):
                yield ("para", line)
        position += size


def _hwp(path):
    lines = []
    with OleFileIO(str(path), raise_defects=DEFECT_INCORRECT) as document:
        if not 40 <= document.get_size("FileHeader") <= 4096:
            raise Unreadable("한글 문서 머리글을 읽지 못했습니다.")
        with document.openstream("FileHeader") as stream:
            header = stream.read(40)
        flags = int.from_bytes(header[36:40], "little")
        if not header.startswith(b"HWP Document File") or flags & 0b110:
            raise Unreadable("암호가 걸렸거나 배포용으로 저장된 한글 문서는 학습할 수 없습니다.")
        sections = sorted(
            (
                e
                for e in document.listdir()
                if len(e) == 2 and e[0] == "BodyText" and e[1].startswith("Section")
            ),
            key=lambda e: int(e[1][7:] or 0),
        )
        for entry in sections:
            if document.get_size(entry) > MAX_ENTRY:
                raise Unreadable("문서 본문이 너무 큽니다.")
            with document.openstream(entry) as stream:
                data = stream.read()
            if flags & 1:
                inflater = zlib.decompressobj(-15)
                data = inflater.decompress(data, MAX_ENTRY * 4)
                if inflater.unconsumed_tail:
                    raise Unreadable("문서 본문이 너무 큽니다.")
            lines.extend(_hwp_records(data))
    return lines


READERS = {
    ".txt": _plain,
    ".csv": _plain,
    ".pdf": _pdf,
    ".docx": _docx,
    ".hwpx": _hwpx,
    ".hwp": _hwp,
    ".pptx": _pptx,
}


def extract_lines(path, filename):
    """[(kind, text)] where kind is heading, para or row. Raises Unreadable."""
    suffix = Path(filename).suffix.lower()
    if suffix not in READERS:
        raise Unreadable("PDF·한글(HWP/HWPX)·Word·PowerPoint·텍스트 파일만 양식으로 학습할 수 있습니다.")
    try:
        raw = READERS[suffix](Path(path))
    except Unreadable:
        raise
    except EXTRACTION_ERRORS as error:
        raise Unreadable("문서에서 글자를 읽지 못했습니다. 다른 형식으로 저장해 다시 올려 주세요.") from error
    lines, total = [], 0
    for kind, text in raw:
        text = re.sub(r"[ \t 　]+", " ", text).strip()
        if not text or (lines and lines[-1][1] == text and kind != "row"):
            continue
        if kind == "para" and len(text) <= 60 and HEADING.match(text):
            kind = "heading"
        lines.append((kind, text))
        total += len(text)
        if total > MAX_TEXT:
            break
    if sum(len(text) for _, text in lines) < 20:
        raise Unreadable("문서에서 읽을 수 있는 글자가 거의 없습니다. 스캔 이미지 문서는 학습할 수 없습니다.")
    return lines


def personal_findings(lines):
    text = "\n".join(text for _, text in lines)
    return [label for label, pattern in PERSONAL.items() if pattern.search(text)]


MASKS = {
    "전화번호": "[연락처]",
    "이메일 주소": "[이메일]",
    "주민등록번호": "[주민등록번호]",
    "8자리 학번": "[학번]",
}


def mask_personal(lines):
    """Replace detected contact and identity numbers before anything is stored."""
    masked = []
    for kind, text in lines:
        for label, pattern in PERSONAL.items():
            text = pattern.sub(MASKS[label], text)
        masked.append((kind, text))
    return masked


def outline(lines, limit=60):
    return [text.lstrip("# ").strip() for kind, text in lines if kind == "heading"][:limit]


def chunks(lines, size=CHUNK_SIZE):
    """Section-aware chunks: [(heading, body)] kept in document order."""
    result, heading, buffer = [], "", []

    def flush():
        if buffer:
            result.append((heading, "\n".join(buffer)))
            buffer.clear()

    for kind, text in lines:
        if kind == "heading":
            flush()
            heading = text.lstrip("# ").strip()
            buffer.append(text)
            continue
        if buffer and sum(len(line) + 1 for line in buffer) + len(text) > size:
            flush()
        buffer.append(text[: size * 2])
    flush()
    return result
