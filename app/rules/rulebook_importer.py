"""Production-quality importer for user-supplied PDF / Markdown / text rulebooks.

Security posture:
* uploaded bytes are parsed strictly in memory and never written to disk;
* extracted text is never evaluated or executed;
* filenames are reduced to a sanitized basename before storage/display;
* only ``coc7e`` / ``dnd5e`` rulesets are accepted;
* uploads larger than :data:`MAX_RULEBOOK_BYTES` are rejected.

The importer turns a document into deterministic retrieval chunks suitable for
the unified Referee RAG index (``srd_data.register_custom_chunks``).
"""

from __future__ import annotations

import io
import re
import uuid
from collections import Counter
from pathlib import PurePosixPath
from typing import Any

MAX_RULEBOOK_BYTES = 25 * 1024 * 1024
SUPPORTED_RULESETS = ("coc7e", "dnd5e")

_CHUNK_SIZE = 700
_CHUNK_OVERLAP = 100
_CHAPTER_LIMIT = 200

_MD_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*$")
_CN_HEADING_RE = re.compile(
    r"^\s*(第[一二三四五六七八九十百零两\d]+[章节篇卷部]"
    r"|[一二三四五六七八九十]+[、.．]"
    r"|\d+(?:\.\d+)*[、.．\s])\s*(\S.{0,60})$"
)
_EN_HEADING_RE = re.compile(
    r"^\s*(chapter|part|section)\s+[\divxlc]+\b.*$", re.IGNORECASE
)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SPACE_RE = re.compile(r"[ \t　]+")
_UNSAFE_NAME_RE = re.compile(r"[^\w.\- ()\[\]㐀-鿿]+")
_CJK_RE = re.compile(r"[㐀-䶿一-鿿]+")
_EN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{2,}")


class RulebookImportError(ValueError):
    """User-facing import failure carrying a stable machine-readable code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)


def _fail(code: str, message: str) -> RulebookImportError:
    return RulebookImportError(code, message)


# ---------------------------------------------------------------------------
# Validation / normalisation helpers
# ---------------------------------------------------------------------------
def _new_rulebook_id() -> str:
    """Generate a <=64 char rulebook id, without hard coupling to the ORM."""

    try:
        from app.memory.models import new_id

        return str(new_id("rb_"))[:64]
    except Exception:  # pragma: no cover - defensive fallback
        return ("rb_" + uuid.uuid4().hex)[:64]


def normalize_ruleset(ruleset: str | None) -> str:
    """Normalise aliases (coc/dnd/5e...) and reject unknown rulesets."""

    raw = str(ruleset or "").strip().lower()
    normalized = raw
    if raw:
        try:
            from app.rules.srd_data import normalize_ruleset as shared_normalize

            normalized = str(shared_normalize(raw) or raw).strip().lower()
        except Exception:
            normalized = {
                "coc": "coc7e",
                "coc7": "coc7e",
                "coc7e": "coc7e",
                "call of cthulhu": "coc7e",
                "dnd": "dnd5e",
                "d&d": "dnd5e",
                "dnd5": "dnd5e",
                "dnd5e": "dnd5e",
                "5e": "dnd5e",
            }.get(raw, raw)
    if normalized not in SUPPORTED_RULESETS:
        raise _fail("invalid_ruleset", "规则系统必须是 coc7e 或 dnd5e。")
    return normalized


def sanitize_filename(filename: str | None) -> str:
    """Reduce an untrusted upload name to a safe basename (display + storage)."""

    raw = str(filename or "").replace("\\", "/")
    name = PurePosixPath(raw).name if raw else ""
    name = _CONTROL_RE.sub("", name).strip()
    name = _UNSAFE_NAME_RE.sub("_", name)
    name = re.sub(r"_{2,}", "_", name).strip(" ._")
    if name in {"", ".", ".."}:
        name = "rulebook.txt"
    return name[-255:]


def _detect_source_type(filename: str) -> str:
    lowered = filename.lower()
    if lowered.endswith(".pdf"):
        return "pdf"
    if lowered.endswith(".md") or lowered.endswith(".markdown"):
        return "md"
    if lowered.endswith(".txt"):
        return "txt"
    raise _fail("unsupported_file_type", "仅支持 .pdf / .md / .markdown / .txt 规则书文件。")


def _filename_stem(filename: str) -> str:
    stem = PurePosixPath(filename).stem.strip()
    return stem or "未命名规则书"


def _decode(content: bytes) -> str:
    """Decode uploaded text bytes, auto-detecting UTF-8 / UTF-8-SIG / GB18030 / GBK."""

    for encoding in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", errors="replace")


def _normalize_text(text: str) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\xa0", " ").replace("\x0c", "\n")
    lines = [_SPACE_RE.sub(" ", line).rstrip() for line in text.split("\n")]
    return "\n".join(lines).strip()


def _detect_heading(line: str) -> str:
    """Return a cleaned heading for a single line, or ``""`` when not one."""

    candidate = (line or "").strip()
    if not candidate:
        return ""
    markdown = _MD_HEADING_RE.match(candidate)
    if markdown:
        return markdown.group(2).strip()[:200]
    if _CN_HEADING_RE.match(candidate) or _EN_HEADING_RE.match(candidate):
        return re.sub(r"\s+", " ", candidate).strip()[:200]
    return ""


def _first_line(text: str, limit: int = 120) -> str:
    for line in (text or "").split("\n"):
        line = _CONTROL_RE.sub("", line).strip()
        if len(line) >= 2:
            return line[:limit]
    return ""


# ---------------------------------------------------------------------------
# Deterministic chunking (~700 chars, 100 char overlap, paragraph preferred)
# ---------------------------------------------------------------------------
def _split_chunks(
    text: str, size: int = _CHUNK_SIZE, overlap: int = _CHUNK_OVERLAP
) -> list[str]:
    """Split text into overlapping chunks, preferring paragraph boundaries."""

    text = _normalize_text(text)
    if not text:
        return []
    if len(text) <= size:
        return [text]

    chunks: list[str] = []
    start = 0
    length = len(text)
    while start < length:
        end = min(length, start + size)
        if end < length:
            floor = start + max(size // 2, 1)
            window = text[floor:end]
            boundary = -1
            # Prefer paragraph, then sentence, then line, then space breaks.
            for marker in ("\n\n", "。", "！", "？", ". ", "! ", "? ", "；", "; ", "\n", " "):
                position = window.rfind(marker)
                if position >= 0:
                    boundary = floor + position + len(marker)
                    break
            if boundary > start:
                end = boundary
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= length:
            break
        start = end - overlap if end - overlap > start else start + 1
    return chunks


# ---------------------------------------------------------------------------
# Lightweight keyword extraction (no external dependencies)
# ---------------------------------------------------------------------------
_STOP_TERMS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "have", "will",
        "your", "you", "are", "was", "were", "not", "but", "can", "has", "had",
        "一个", "这个", "那个", "我们", "你们", "他们", "它们", "自己", "可以",
        "如果", "因为", "所以", "但是", "并且", "以及", "没有", "不是", "就是",
        "什么", "怎么", "为了", "已经", "还是", "或者", "然后", "进行", "通过",
        "对于", "关于", "其中", "这些", "那些", "他的", "她的", "它的",
        "需要", "必须", "可能", "应该", "将会", "能够", "表示", "使用", "成为",
    }
)


def _keywords(title: str, content: str, limit: int = 12) -> str:
    """Derive simple salient keywords from the chunk title + leading content."""

    title = str(title or "")
    counts: Counter[str] = Counter()

    def harvest(text: str, weight: int) -> None:
        for match in _EN_WORD_RE.finditer(text):
            word = match.group(0).lower()
            if word not in _STOP_TERMS:
                counts[word] += weight
        for run in _CJK_RE.findall(text):
            if len(run) < 2:
                continue
            for size in (2, 3, 4):
                for index in range(len(run) - size + 1):
                    gram = run[index : index + size]
                    if gram in _STOP_TERMS:
                        continue
                    counts[gram] += weight

    harvest(title, 4)
    harvest(str(content or "")[:1200], 1)
    ranked = sorted(counts.items(), key=lambda item: (-item[1], -len(item[0]), item[0]))
    picked: list[str] = []
    for term, _count in ranked:
        if term in picked:
            continue
        picked.append(term)
        if len(picked) >= limit:
            break
    return ", ".join(picked)[:400]


def _make_chunk(
    rulebook_id: str,
    ruleset: str,
    chapter: str,
    page_num: int | None,
    title: str,
    content: str,
) -> dict[str, Any]:
    title = _CONTROL_RE.sub("", str(title or ""))[:200]
    content = str(content or "")
    return {
        "rulebook_id": rulebook_id,
        "ruleset": ruleset,
        "chapter": _CONTROL_RE.sub("", str(chapter or ""))[:200],
        "page_num": page_num,
        "chunk_index": 0,
        "title": title,
        "content": content,
        "keywords": _keywords(title, content),
        "source_book": "",
    }


# ---------------------------------------------------------------------------
# Markdown / plain-text sectioning
# ---------------------------------------------------------------------------
def _markdown_sections(text: str) -> tuple[list[tuple[str, str]], str]:
    """Split markdown on ``^#{1,3}\\s+`` headings (preamble kept as '')."""

    sections: list[tuple[str, str]] = []
    current_heading = ""
    first_heading = ""
    buffer: list[str] = []
    for line in text.split("\n"):
        match = _MD_HEADING_RE.match(line.strip())
        if match:
            body = "\n".join(buffer).strip()
            if current_heading or body:
                sections.append((current_heading, body))
            current_heading = match.group(2).strip()[:200]
            if not first_heading:
                first_heading = current_heading
            buffer = []
        else:
            buffer.append(line)
    body = "\n".join(buffer).strip()
    if current_heading or body:
        sections.append((current_heading, body))
    return sections, first_heading


def _text_sections(text: str) -> tuple[list[tuple[str, str]], str]:
    """Split plain text on Chinese/English/Markdown chapter headings."""

    sections: list[tuple[str, str]] = []
    current_heading = ""
    first_heading = ""
    buffer: list[str] = []
    for line in text.split("\n"):
        heading = _detect_heading(line)
        if heading:
            body = "\n".join(buffer).strip()
            if current_heading or body:
                sections.append((current_heading, body))
            current_heading = heading
            if not first_heading:
                first_heading = heading
            buffer = []
        else:
            buffer.append(line)
    body = "\n".join(buffer).strip()
    if current_heading or body:
        sections.append((current_heading, body))
    return sections, first_heading


def _chunks_from_sections(
    sections: list[tuple[str, str]],
    rulebook_id: str,
    ruleset: str,
    filename: str,
) -> tuple[list[dict[str, Any]], str]:
    chunks: list[dict[str, Any]] = []
    first_heading = ""
    for heading, body in sections:
        body = (body or "").strip()
        if heading and not first_heading:
            first_heading = heading
        if not body and not heading:
            continue
        section_text = f"{heading}\n{body}".strip() if heading else body
        if not section_text:
            continue
        parts = _split_chunks(section_text)
        if not parts:
            continue
        chapter = heading or "正文"
        for part in parts:
            title = heading or _first_line(part) or filename
            chunks.append(
                _make_chunk(rulebook_id, ruleset, chapter, None, title, part)
            )
    return chunks, first_heading


# ---------------------------------------------------------------------------
# PDF extraction (pypdf, in-memory)
# ---------------------------------------------------------------------------
def _extract_pdf_pages(content: bytes) -> tuple[int, list[tuple[int, str]]]:
    try:
        from pypdf import PdfReader
    except Exception:
        raise _fail(
            "pdf_support_missing", "服务器缺少 PDF 解析组件，请改用 .md 或 .txt 导入。"
        ) from None
    try:
        reader = PdfReader(io.BytesIO(content))
    except Exception:
        raise _fail("invalid_pdf", "PDF 文件无法解析，可能已损坏或格式不受支持。") from None

    if getattr(reader, "is_encrypted", False):
        decrypted = False
        try:
            decrypted = bool(reader.decrypt(""))
        except Exception:
            decrypted = False
        if not decrypted:
            raise _fail("encrypted_pdf", "此 PDF 已加密，无法提取文字。请先移除密码后再导入。")

    try:
        pages = list(reader.pages)
    except Exception:
        raise _fail("invalid_pdf", "PDF 文件无法解析，可能已损坏或格式不受支持。") from None

    page_texts: list[tuple[int, str]] = []
    for page_number, page in enumerate(pages, 1):
        try:
            raw = page.extract_text() or ""
        except Exception:
            if getattr(reader, "is_encrypted", False):
                raise _fail(
                    "encrypted_pdf", "此 PDF 已加密，无法提取文字。请先移除密码后再导入。"
                ) from None
            raw = ""
        page_texts.append((page_number, _normalize_text(str(raw))))

    total_chars = sum(len(text) for _, text in page_texts)
    if total_chars < 200 or not any(len(text) >= 50 for _, text in page_texts):
        raise _fail(
            "scanned_pdf",
            "此 PDF 似乎是扫描版图片，未检测到可提取文字。请先用 OCR 转换为可搜索文字后再导入。",
        )
    return len(pages), page_texts


def _chunks_from_pdf(
    page_texts: list[tuple[int, str]],
    rulebook_id: str,
    ruleset: str,
    filename: str,
) -> tuple[list[dict[str, Any]], str]:
    chunks: list[dict[str, Any]] = []
    current_chapter = ""
    first_heading = ""
    for page_num, page_text in page_texts:
        if not page_text:
            continue
        page_heading = ""
        for line in page_text.split("\n"):
            heading = _detect_heading(line)
            if heading:
                page_heading = heading
                if not first_heading:
                    first_heading = heading
                break
        if page_heading:
            current_chapter = page_heading
        chapter = current_chapter or f"第{page_num}页"
        parts = _split_chunks(page_text)
        if not parts:
            continue
        title = page_heading or _first_line(page_text) or f"{filename} 第{page_num}页"
        for part in parts:
            chunks.append(
                _make_chunk(rulebook_id, ruleset, chapter, page_num, title, part)
            )
    return chunks, first_heading


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------
def parse_rulebook(
    filename: str,
    content: bytes,
    ruleset: str,
    title: str | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Parse an in-memory rulebook file into ``(meta, chunks)``.

    Raises :class:`RulebookImportError` with a stable ``code`` for every
    user-correctable failure. The parser is deterministic and performs no I/O
    beyond reading the supplied bytes.
    """

    if not isinstance(content, (bytes, bytearray)):
        raise _fail("invalid_content", "上传内容必须是二进制文件数据。")
    content = bytes(content)
    if len(content) > MAX_RULEBOOK_BYTES:
        raise _fail(
            "file_too_large", "规则书文件超过 25MB 上限，请拆分后再导入。"
        )

    safe_name = sanitize_filename(filename)
    source_type = _detect_source_type(safe_name)
    normalized = normalize_ruleset(ruleset)
    rulebook_id = _new_rulebook_id()

    page_count = 1
    if source_type == "pdf":
        page_count, page_texts = _extract_pdf_pages(content)
        chunks, first_heading = _chunks_from_pdf(
            page_texts, rulebook_id, normalized, safe_name
        )
    elif source_type == "md":
        sections = _markdown_sections(_decode(content))[0]
        chunks, first_heading = _chunks_from_sections(
            sections, rulebook_id, normalized, safe_name
        )
    else:
        sections = _text_sections(_decode(content))[0]
        chunks, first_heading = _chunks_from_sections(
            sections, rulebook_id, normalized, safe_name
        )

    if not chunks:
        raise _fail("empty_document", "未能从文件中提取到有效文本内容。")

    explicit_title = re.sub(
        r"\s+", " ", _CONTROL_RE.sub("", str(title or ""))
    ).strip()
    book_title = explicit_title or first_heading or _filename_stem(safe_name)
    book_title = re.sub(r"\s+", " ", book_title).strip()[:200] or "未命名规则书"

    chapters: list[str] = []
    seen_chapters: set[str] = set()
    char_count = 0
    for index, chunk in enumerate(chunks):
        chunk["chunk_index"] = index
        chunk["rulebook_id"] = rulebook_id
        chunk["ruleset"] = normalized
        chunk["source_book"] = book_title
        char_count += len(str(chunk.get("content") or ""))
        label = str(chunk.get("chapter") or chunk.get("title") or "").strip()[:200]
        if label and label not in seen_chapters:
            seen_chapters.add(label)
            if len(chapters) < _CHAPTER_LIMIT:
                chapters.append(label)

    meta: dict[str, Any] = {
        "rulebook_id": rulebook_id,
        "title": book_title,
        "ruleset": normalized,
        "source_type": source_type,
        "filename": safe_name,
        "page_count": int(page_count),
        "chunk_count": len(chunks),
        "char_count": char_count,
        "chapters": chapters,
    }
    return meta, chunks


def parse_rulebook_file(
    filename: str,
    content: bytes,
    ruleset: str,
    title: str | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Alias of :func:`parse_rulebook` for callers that prefer the suffix."""

    return parse_rulebook(filename, content, ruleset, title=title)


__all__ = [
    "MAX_RULEBOOK_BYTES",
    "SUPPORTED_RULESETS",
    "RulebookImportError",
    "normalize_ruleset",
    "parse_rulebook",
    "parse_rulebook_file",
    "sanitize_filename",
]


