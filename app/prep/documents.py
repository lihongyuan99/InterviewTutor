"""Read supported files locally and retain references to pages or sections."""

from io import BytesIO
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile
import re
import unicodedata

from app.resume.extract import ExtractionError, detect_source_type, extract_text_from_bytes

MAX_UPLOAD = 4 * 1024 * 1024
MAX_TEXT = 64_000
MAX_PASTE = 12_000


def clean_name(value: str) -> str:
    name = PurePosixPath(value.replace("\\", "/")).name
    return "".join(c for c in name if not unicodedata.category(c).startswith("C"))[:140].strip()


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))
    if "\x00" in text:
        raise ExtractionError("文件包含二进制数据")
    return "".join(c for c in text if c in "\n\t" or not unicodedata.category(c).startswith("C")).strip()


def sectionize(text: str, *, markdown: bool) -> list[dict[str, str]]:
    text = _normalize(text)
    if not text:
        raise ExtractionError("没有可读取的文本")
    if len(text) > MAX_TEXT:
        raise ExtractionError("提取出的文本超过 64,000 字，请先拆分文档")
    sections = []
    label = "正文"
    current = []
    for line in text.splitlines():
        heading = re.fullmatch(r"\s{0,3}#{1,6}\s+(.{1,100})", line) if markdown else None
        if heading and current:
            sections.append((label, "\n".join(current)))
            current = []
        if heading:
            label = heading[1].strip()
        current.append(line)
    if current:
        sections.append((label, "\n".join(current)))
    # Keep a bounded source locator. References also include the exact excerpt.
    return [{"location": f"{label} · {i}", "text": value}
            for i, (label, value) in enumerate(sections, 1)]


def extract_material(content: bytes, name: str) -> tuple[str, list[dict[str, str]]]:
    if not content or len(content) > MAX_UPLOAD:
        raise ExtractionError("文件为空或超过 4 MiB")
    source = detect_source_type(name)
    if source == "pdf":
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError

        try:
            with BytesIO(content) as stream:
                pdf = PdfReader(stream)
                if pdf.is_encrypted or len(pdf.pages) > 40:
                    raise ExtractionError("暂不支持加密 PDF 或超过 40 页的 PDF")
                sections = []
                total = 0
                for i, page in enumerate(pdf.pages, 1):
                    text = _normalize(page.extract_text() or "")
                    total += len(text)
                    if total > MAX_TEXT:
                        raise ExtractionError("提取出的文本超过 64,000 字，请先拆分 PDF")
                    if text:
                        sections.append({"location": f"第 {i} 页", "text": text})
        except (PdfReadError, ValueError, TypeError, OSError, NotImplementedError) as exc:
            raise ExtractionError("PDF 无法读取或已损坏") from exc
        if not sections:
            raise ExtractionError("PDF 未提取到文本，扫描件需要先做 OCR")
        return source, sections
    if source == "docx":
        try:
            with ZipFile(BytesIO(content)) as docx:
                entries = docx.infolist()
                if (len(entries) > 2000 or sum(e.file_size for e in entries) > 24 * 1024 * 1024
                        or any(e.flag_bits & 1 for e in entries)
                        or "word/document.xml" not in docx.namelist()):
                    raise ExtractionError("Word 文档已加密、内容过大，或格式不正确")
        except BadZipFile as exc:
            raise ExtractionError("Word 文档无法读取或已损坏") from exc
    return source, sectionize(extract_text_from_bytes(content, source), markdown=source == "md")
