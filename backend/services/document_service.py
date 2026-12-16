"""Document text extraction and passage retrieval.

Documents are extracted on upload with the standard library only: plain text is
decoded, DOCX/XLSX/PPTX are read from their OOXML zip entries, ODF (ODT/ODS/ODP)
from content.xml, RTF control words are stripped, EPUB/XHTML is stripped, HTML is
stripped, archives are recursed, and PDF text is recovered from the content
streams (FlateDecode + text operators, including ToUnicode CMaps). PDFs that
store text as images or use exotic encodings simply yield no text; nothing is
invented. Unsupported binary formats (legacy .doc/.xls, images, media) report
that no text could be extracted instead of crashing.

``passages`` is a small keyword/BM25-style retriever: it scores overlapping
terms, so the chat pipeline can send only the relevant parts of a long document
instead of the whole file.
"""

from __future__ import annotations

import gzip
import html
import io
import logging
import re
import tarfile
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

from core.config import settings

logger = logging.getLogger("sara.documents")

TEXT_SUFFIXES = {
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".log", ".yaml", ".yml",
    ".rst", ".toml", ".ini", ".cfg", ".conf", ".properties", ".env", ".sql",
    ".py", ".js", ".ts", ".tsx", ".jsx", ".mjs", ".cjs", ".java", ".kt", ".go",
    ".rs", ".rb", ".php", ".sh", ".bash", ".zsh", ".css", ".scss", ".less",
    ".html", ".htm", ".xml", ".svg", ".tex", ".bib", ".ipynb", ".mdx", ".vue",
    ".svelte", ".lua", ".r", ".pl", ".swift", ".dart", ".scala", ".clj",
}
HTML_SUFFIXES = {".html", ".htm", ".xhtml", ".xml", ".svg"}
DOCX_SUFFIXES = {".docx", ".docm"}
XLSX_SUFFIXES = {".xlsx", ".xlsm"}
PPTX_SUFFIXES = {".pptx", ".pptm"}
ODF_SUFFIXES = {".odt", ".ods", ".odp", ".ott", ".ots", ".otp"}
RTF_SUFFIXES = {".rtf"}
EPUB_SUFFIXES = {".epub"}
PDF_SUFFIXES = {".pdf"}
ARCHIVE_SUFFIXES = {".zip", ".tar", ".tgz", ".gz", ".bz2", ".tbz2", ".txz", ".xz"}

MAX_EXTRACTED_CHARS = 200_000
CHUNK_SIZE = 1_200
CHUNK_OVERLAP = 150


def _suffix_set() -> set:
    return (
        TEXT_SUFFIXES | HTML_SUFFIXES | DOCX_SUFFIXES | XLSX_SUFFIXES
        | PPTX_SUFFIXES | ODF_SUFFIXES | RTF_SUFFIXES | EPUB_SUFFIXES
        | PDF_SUFFIXES | ARCHIVE_SUFFIXES
    )


def supports(filename: str, content_type: Optional[str] = None) -> bool:
    suffix = Path(filename or "").suffix.lower()
    if suffix in _suffix_set():
        return True
    kind = (content_type or "").lower().split(";")[0].strip()
    if kind.startswith("text/"):
        return True
    if kind in {
        "application/json", "application/xml", "application/pdf",
        "application/rtf", "application/epub+zip",
        "application/zip", "application/x-zip-compressed",
        "application/x-tar", "application/gzip", "application/x-gzip",
        "application/x-bzip2", "application/x-xz",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "application/vnd.oasis.opendocument.text",
        "application/vnd.oasis.opendocument.spreadsheet",
        "application/vnd.oasis.opendocument.presentation",
    }:
        return True
    if kind.startswith("application/vnd.openxmlformats-officedocument."):
        return True
    if kind.startswith("application/vnd.oasis.opendocument."):
        return True
    return False


def _decode(data: bytes) -> str:
    for encoding in ("utf-8", "utf-16", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "ignore")


def _strip_html(text: str) -> str:
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    return html.unescape(text)


def _docx_text(data: bytes) -> str:
    return _ooxml_word_text(data, "word/document.xml")


def _ooxml_word_text(data: bytes, entry: str = "word/document.xml") -> str:
    import io

    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        try:
            xml = archive.read(entry).decode("utf-8", "ignore")
        except KeyError:
            # Fall back to first document-like part.
            candidates = [n for n in archive.namelist() if n.endswith(".xml") and "document" in n.lower()]
            if not candidates:
                return ""
            xml = archive.read(candidates[0]).decode("utf-8", "ignore")
    xml = xml.replace("</w:p>", "\n")
    xml = re.sub(r"<w:tab[^>]*/>", "\t", xml)
    xml = re.sub(r"<w:br[^>]*/>", "\n", xml)
    xml = re.sub(r"<[^>]+>", "", xml)
    return html.unescape(xml)


def _xlsx_text(data: bytes) -> str:
    import io

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            shared: List[str] = []
            if "xl/sharedStrings.xml" in archive.namelist():
                try:
                    ss_xml = archive.read("xl/sharedStrings.xml").decode("utf-8", "ignore")
                    for match in re.finditer(r"<t[^>]*>(.*?)</t>", ss_xml, re.S):
                        shared.append(html.unescape(re.sub(r"<[^>]+>", "", match.group(1))))
                except Exception:
                    shared = []
            sheets = sorted(
                n for n in archive.namelist()
                if n.startswith("xl/worksheets/") and n.endswith(".xml")
            )
            out: List[str] = []
            for sheet in sheets:
                try:
                    xml = archive.read(sheet).decode("utf-8", "ignore")
                except Exception:
                    continue
                out.append(f"--- {Path(sheet).name} ---")
                for row in re.finditer(r"<row[^>]*>(.*?)</row>", xml, re.S):
                    cells: List[str] = []
                    for cell in re.finditer(r"<c\b([^>]*)>(.*?)</c>", row.group(1), re.S):
                        attrs, inner = cell.group(1), cell.group(2)
                        tm = re.search(r'\bt="([^"]+)"', attrs)
                        cell_type = tm.group(1) if tm else None
                        value = ""
                        vm = re.search(r"<v>(.*?)</v>", inner, re.S)
                        if vm:
                            raw = vm.group(1)
                            if cell_type == "s":
                                try:
                                    value = shared[int(raw)]
                                except (ValueError, IndexError):
                                    value = raw
                            elif cell_type == "b":
                                value = "TRUE" if raw == "1" else "FALSE"
                            else:
                                value = raw
                        im = re.search(r"<is>(.*?)</is>", inner, re.S)
                        if im and not value:
                            value = html.unescape(re.sub(r"<[^>]+>", "", im.group(1)))
                        cells.append(value)
                    if cells:
                        out.append("\t".join(cells))
            return "\n".join(out)
    except Exception:
        return ""


def _pptx_text(data: bytes) -> str:
    import io

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            slides = sorted(
                n for n in archive.namelist()
                if re.match(r"ppt/slides/slide\d+\.xml", n)
            )
            out: List[str] = []
            for slide in slides:
                try:
                    xml = archive.read(slide).decode("utf-8", "ignore")
                except Exception:
                    continue
                texts = re.findall(r"<a:t[^>]*>(.*?)</a:t>", xml, re.S)
                line = " ".join(html.unescape(t) for t in texts)
                if line.strip():
                    out.append(line)
            return "\n".join(out)
    except Exception:
        return ""


def _odf_text(data: bytes) -> str:
    import io

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            try:
                xml = archive.read("content.xml").decode("utf-8", "ignore")
            except KeyError:
                candidates = [n for n in archive.namelist() if n.endswith(".xml") and "content" in n.lower()]
                if not candidates:
                    return ""
                xml = archive.read(candidates[0]).decode("utf-8", "ignore")
    except Exception:
        return ""
    xml = xml.replace("</text:p>", "\n")
    xml = xml.replace("</text:h>", "\n")
    xml = re.sub(r"<text:tab[^>]*/>", "\t", xml)
    xml = re.sub(r"<text:line-break[^>]*/>", "\n", xml)
    xml = re.sub(r"<text:s[^>]*/>", " ", xml)
    xml = re.sub(r"<[^>]+>", "", xml)
    return html.unescape(xml)


def _rtf_text(data: bytes) -> str:
    text = data.decode("latin-1", "ignore")
    # Drop heavyweight destination groups.
    for dest in ("fonttbl", "colortbl", "stylesheet", "info", "pict", "object"):
        text = re.sub(r"\{\\" + dest + r"\b.*?\}", " ", text, flags=re.S)
    text = re.sub(r"\{\\\*\w+.*?\}", " ", text, flags=re.S)
    # Control words.
    text = re.sub(r"\\par\b", "\n", text)
    text = re.sub(r"\\tab\b", "\t", text)
    text = re.sub(r"\\line\b", "\n", text)
    text = re.sub(r"\\page\b", "\n", text)
    # Unicode escapes \uN followed by a fallback char.
    def _unicode_repl(match):
        try:
            code = int(match.group(1))
            if code < 0:
                code += 65536
            return chr(code)
        except (ValueError, OverflowError):
            return ""
    text = re.sub(r"\\u(-?\d+)\s?.", _unicode_repl, text)
    # Remove remaining control words and symbols.
    text = re.sub(r"\\[a-zA-Z]+-?\d*\s?", " ", text)
    text = re.sub(r"\\[^a-zA-Z]", " ", text)
    text = text.replace("{", " ").replace("}", " ")
    return text


def _epub_text(data: bytes) -> str:
    import io

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            html_names = [
                n for n in archive.namelist()
                if n.lower().endswith((".html", ".xhtml", ".htm"))
            ]
            # Prefer spine order if content.opf present.
            ordered: List[str] = []
            for opf_name in ("OEBPS/content.opf", "content.opf", "OPS/content.opf"):
                if opf_name in archive.namelist():
                    try:
                        opf = archive.read(opf_name).decode("utf-8", "ignore")
                    except Exception:
                        break
                    manifest: dict = {}
                    for m in re.finditer(r'<item\b[^>]*\bid="([^"]+)"[^>]*\bhref="([^"]+)"', opf):
                        manifest[m.group(1)] = m.group(2)
                    # also handle reversed attribute order
                    for m in re.finditer(r'<item\b[^>]*\bhref="([^"]+)"[^>]*\bid="([^"]+)"', opf):
                        manifest[m.group(2)] = m.group(1)
                    for m in re.finditer(r'<itemref\b[^>]*\bidref="([^"]+)"', opf):
                        href = manifest.get(m.group(1))
                        if href:
                            base = opf_name.rsplit("/", 1)[0]
                            ordered.append((base + "/" + href).lstrip("./"))
                    break
            if ordered:
                names = [n for n in ordered if n in archive.namelist()]
            else:
                names = html_names
            out: List[str] = []
            for name in names:
                try:
                    raw = archive.read(name)
                except Exception:
                    continue
                out.append(_strip_html(_decode(raw)))
            return "\n".join(out)
    except Exception:
        return ""


_PDF_TEXT_OPERATOR = re.compile(rb"\((?:\\.|[^\\()])*\)\s*(?:Tj|TJ|')|\[(?:.|\n)*?\]\s*TJ")
_PDF_LITERAL = re.compile(rb"\((?:\\.|[^\\()])*\)")
_PDF_ESCAPES = {
    b"\\n": b"\n",
    b"\\r": b"\r",
    b"\\t": b"\t",
    b"\\(": b"(",
    b"\\)": b")",
    b"\\\\": b"\\",
}


def _unescape_pdf(value: bytes) -> bytes:
    for source, target in _PDF_ESCAPES.items():
        value = value.replace(source, target)
    return value


def _pdf_text_with_library(data: bytes) -> str:
    """Extract PDF text with pypdf (handles ASCII85, CMaps and object streams)."""

    try:
        from pypdf import PdfReader
    except Exception:  # noqa: BLE001 - optional at runtime for old installs
        return ""
    try:
        reader = PdfReader(io.BytesIO(data))
        if getattr(reader, "is_encrypted", False):
            try:
                reader.decrypt("")
            except Exception:  # noqa: BLE001 - leave it to the fallback
                return ""
        parts: List[str] = []
        for page in reader.pages:
            try:
                text = page.extract_text() or ""
            except Exception:  # noqa: BLE001 - skip a damaged page
                continue
            if text.strip():
                parts.append(text)
        return "\n\n".join(parts)
    except Exception as exc:  # noqa: BLE001 - fall back to the simple parser
        logger.info("pypdf extraction failed: %s", exc.__class__.__name__)
        return ""


def _pdf_text(data: bytes) -> str:
    lines: List[str] = []
    raw_streams: List[bytes] = [
        match.group(1) for match in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.S)
    ]
    decompressed: List[bytes] = []
    for raw in raw_streams:
        try:
            decompressed.append(zlib.decompress(raw))
        except zlib.error:
            decompressed.append(raw)
    cmap = _collect_pdf_cmaps(decompressed)

    for content in decompressed:
        if b"Tj" not in content and b"TJ" not in content and b"Td" not in content:
            continue
        for operator in re.finditer(rb"\((?:\\.|[^\\()])*\)\s*(?:Tj|'|\" )", content):
            literal = operator.group(0)
            inner = re.match(rb"\((.*)\)\s*", literal, re.S)
            if inner is None:
                continue
            lines.append(_unescape_pdf(inner.group(1)).decode("latin-1", "ignore"))
        for operator in re.finditer(rb"<([0-9A-Fa-f\s]+)>\s*(?:Tj|'|\" )", content):
            text = _pdf_hex_to_text(operator.group(1), cmap)
            if text:
                lines.append(text)
        for operator in re.finditer(rb"\[(.*?)\]\s*TJ", content, re.S):
            array = operator.group(1)
            for literal in re.finditer(rb"\((?:\\.|[^\\()])*\)", array):
                lines.append(
                    _unescape_pdf(literal.group(0)[1:-1]).decode("latin-1", "ignore")
                )
            for hex_match in re.finditer(rb"<([0-9A-Fa-f\s]+)>", array):
                text = _pdf_hex_to_text(hex_match.group(1), cmap)
                if text:
                    lines.append(text)
            lines.append("\n")
        lines.append("\n")
    return re.sub(r"\s+", " ", "".join(lines)).strip()


def _collect_pdf_cmaps(streams: List[bytes]) -> dict:
    cmap: dict = {}
    for content in streams:
        text = content.decode("latin-1", "ignore")
        for match in re.finditer(r"beginbfchar\s*(.*?)\s*endbfchar", text, re.S):
            for pair in re.finditer(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", match.group(1)):
                try:
                    code = int(pair.group(1), 16)
                    dest_hex = pair.group(2)
                    if len(dest_hex) % 2:
                        dest_hex += "0"
                    try:
                        char = bytes.fromhex(dest_hex).decode("utf-16-be")
                    except UnicodeDecodeError:
                        char = bytes.fromhex(dest_hex).decode("latin-1")
                    cmap[code] = char
                except ValueError:
                    continue
        for match in re.finditer(r"beginbfrange\s*(.*?)\s*endbfrange", text, re.S):
            body = match.group(1)
            for rng in re.finditer(
                r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*\[(.*?)\]", body, re.S
            ):
                try:
                    start = int(rng.group(1), 16)
                    end = int(rng.group(2), 16)
                except ValueError:
                    continue
                dests = re.findall(r"<([0-9A-Fa-f]+)>", rng.group(3))
                for offset, code in enumerate(range(start, end + 1)):
                    if offset >= len(dests):
                        break
                    dh = dests[offset]
                    if len(dh) % 2:
                        dh += "0"
                    try:
                        cmap[code] = bytes.fromhex(dh).decode("utf-16-be")
                    except Exception:
                        cmap[code] = bytes.fromhex(dh).decode("latin-1")
            for rng in re.finditer(
                r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", body, re.S
            ):
                try:
                    start = int(rng.group(1), 16)
                    end = int(rng.group(2), 16)
                except ValueError:
                    continue
                dest_hex = rng.group(3)
                if len(dest_hex) % 2:
                    dest_hex += "0"
                try:
                    base = bytes.fromhex(dest_hex).decode("utf-16-be")
                except Exception:
                    base = bytes.fromhex(dest_hex).decode("latin-1")
                base_cp = ord(base[0]) if base else 0
                for offset, code in enumerate(range(start, end + 1)):
                    if code not in cmap:
                        cmap[code] = chr(base_cp + offset)
    return cmap


def _pdf_hex_to_text(hex_raw: bytes, cmap: dict) -> str:
    hex_str = hex_raw.decode("ascii", "ignore").replace(" ", "").replace("\n", "").replace("\r", "")
    if not hex_str:
        return ""
    if len(hex_str) % 2:
        hex_str += "0"
    try:
        data = bytes.fromhex(hex_str)
    except ValueError:
        return ""
    if data[:2] == b"\xfe\xff":
        try:
            return data[2:].decode("utf-16-be", "ignore")
        except UnicodeDecodeError:
            pass
    if cmap:
        if all(byte in cmap for byte in data) and data:
            text = "".join(cmap[byte] for byte in data)
            if text:
                return text
        if len(data) >= 2 and len(data) % 2 == 0:
            out = []
            ok = True
            for i in range(0, len(data), 2):
                code = int.from_bytes(data[i : i + 2], "big")
                if code in cmap:
                    out.append(cmap[code])
                else:
                    ok = False
                    break
            if ok and out:
                text = "".join(out)
                if text:
                    return text
    return data.decode("latin-1", "ignore")


def _zip_text(data: bytes) -> str:
    import io

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            out: List[str] = []
            for info in archive.infolist():
                if info.is_dir():
                    continue
                name = info.filename
                # Avoid huge members.
                if info.file_size > 5 * 1024 * 1024:
                    continue
                try:
                    raw = archive.read(info)
                except Exception:
                    continue
                # Recurse through nested archives / office files.
                text, _ = _extract_legacy_bytes(raw, name)
                if text:
                    out.append(f"--- {name} ---\n{text}")
            return "\n\n".join(out)
    except Exception:
        return ""


def _tar_text(data: bytes) -> str:
    import io

    try:
        tf = tarfile.open(fileobj=io.BytesIO(data), mode="r:*")
    except Exception:
        return ""
    out: List[str] = []
    try:
        for member in tf.getmembers():
            if not member.isfile():
                continue
            if member.size > 5 * 1024 * 1024:
                continue
            f = tf.extractfile(member)
            if f is None:
                continue
            raw = f.read()
            text, _ = _extract_legacy_bytes(raw, member.name)
            if text:
                out.append(f"--- {member.name} ---\n{text}")
    finally:
        tf.close()
    return "\n\n".join(out)


def _extract_legacy_bytes(
    data: bytes, filename: str, content_type: Optional[str] = None
) -> Tuple[str, Optional[str]]:
    """Return ``(text, error)`` extracted from in-memory bytes."""
    if not supports(filename, content_type):
        return "", "This file type does not contain extractable text."
    suffix = Path(filename).suffix.lower()
    text = ""
    try:
        if suffix in PDF_SUFFIXES or (content_type or "").lower() == "application/pdf":
            text = _pdf_text_with_library(data)
            if not text.strip():
                text = _pdf_text(data)
        elif suffix in DOCX_SUFFIXES:
            text = _docx_text(data)
        elif suffix in XLSX_SUFFIXES:
            text = _xlsx_text(data)
        elif suffix in PPTX_SUFFIXES:
            text = _pptx_text(data)
        elif suffix in ODF_SUFFIXES:
            text = _odf_text(data)
        elif suffix in RTF_SUFFIXES:
            text = _rtf_text(data)
        elif suffix in EPUB_SUFFIXES:
            text = _epub_text(data)
        elif suffix in ARCHIVE_SUFFIXES:
            if suffix in {".zip"}:
                text = _zip_text(data)
            elif suffix in {".tar", ".tgz", ".tbz2", ".txz"}:
                text = _tar_text(data)
            elif suffix in {".gz", ".xz", ".bz2"}:
                try:
                    decompressed = gzip.decompress(data)
                except Exception:
                    try:
                        import bz2
                        decompressed = bz2.decompress(data)
                    except Exception:
                        try:
                            import lzma
                            decompressed = lzma.decompress(data)
                        except Exception:
                            decompressed = b""
                if decompressed:
                    inner_name = (Path(filename).stem or "document") + ".txt"
                    t, _ = _extract_legacy_bytes(decompressed, inner_name, None)
                    text = t
            else:
                text = _tar_text(data)
        elif suffix in HTML_SUFFIXES:
            text = _strip_html(_decode(data))
        else:
            text = _decode(data)
    except Exception as exc:  # noqa: BLE001 - extraction must never break a request
        logger.info("Extraction failed for %s: %s", filename, exc.__class__.__name__)
        return "", f"Text extraction failed ({exc.__class__.__name__})."

    cleaned = re.sub(r"[ \t]+", " ", text)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    if not cleaned:
        return "", "No text could be extracted from this file."
    return cleaned[:MAX_EXTRACTED_CHARS], None


# --- Page-aware extraction, OCR and chunks ------------------------------------------


@dataclass
class ExtractedDocument:
    pages: List[Tuple[int, str]]
    method: str = "text"
    error: Optional[str] = None
    warning: Optional[str] = None

    @property
    def page_count(self) -> int:
        return len(self.pages)

    @property
    def text(self) -> str:
        if not self.pages:
            return ""
        if len(self.pages) == 1:
            return self.pages[0][1]
        return "\n\n".join(
            f"[Page {number}]\n{content}" for number, content in self.pages
        )


_SUSPICIOUS_CHARS = set("\\`^~|")


def _alnum_count(text: str) -> int:
    return sum(1 for ch in (text or "") if ch.isalnum())


def _quality_ok(text: str) -> bool:
    """Reject empty, control-heavy or PDF-stream-garbage text."""

    if not text or _alnum_count(text) < 8 or "\ufffd" in text:
        return False
    sample = text[:4000]
    if any(marker in sample for marker in ("endstream", "FlateDecode", "beginbfchar")):
        return False
    characters = [ch for ch in sample if not ch.isspace()]
    if not characters:
        return False
    suspicious = sum(
        1
        for ch in characters
        if ch in _SUSPICIOUS_CHARS or (ord(ch) < 32 and ch not in "\n\r\t")
    )
    return suspicious / len(characters) <= 0.03


def _pdf_pages_pypdf(data: bytes) -> Tuple[dict, int]:
    pages: dict = {}
    total = 0
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        if getattr(reader, "is_encrypted", False):
            try:
                reader.decrypt("")
            except Exception:  # noqa: BLE001 - try reading without decryption
                pass
        total = len(reader.pages)
        for number, page in enumerate(reader.pages, 1):
            try:
                pages[number] = page.extract_text() or ""
            except Exception:  # noqa: BLE001 - skip one damaged page
                pages[number] = ""
    except Exception as exc:  # noqa: BLE001 - pymupdf/OCR can still work
        logger.info("pypdf failed: %s", exc.__class__.__name__)
        return {}, 0
    return pages, total


def _ocr_image(png: bytes, ocr) -> str:  # noqa: ANN001 - RapidOCR object
    try:
        result, _elapsed = ocr(png)
    except Exception:  # noqa: BLE001 - skip a failed page
        return ""
    lines: List[str] = []
    for item in result or []:
        if (
            isinstance(item, (list, tuple))
            and len(item) >= 2
            and isinstance(item[1], str)
            and item[1].strip()
        ):
            lines.append(item[1].strip())
    return "\n".join(lines)


def _extract_pdf(data: bytes) -> ExtractedDocument:
    """Extract PDF text per page: pypdf, then PyMuPDF, then OCR for empty pages."""

    raw_pages, total = _pdf_pages_pypdf(data)
    good: dict = {}
    method_parts: List[str] = []
    for number, text in raw_pages.items():
        if _quality_ok(text):
            good[number] = text
    if good:
        method_parts.append("pypdf")

    doc = None
    try:
        import pymupdf

        doc = pymupdf.open(stream=data, filetype="pdf")
        total = max(total, doc.page_count)
    except Exception as exc:  # noqa: BLE001 - OCR unavailable without renderer
        logger.info("PyMuPDF open failed: %s", exc.__class__.__name__)
        doc = None

    if doc is not None:
        for number in range(1, total + 1):
            current = good.get(number, "")
            if _quality_ok(current) and _alnum_count(current) >= 25:
                continue
            try:
                candidate = doc[number - 1].get_text() or ""
            except Exception:  # noqa: BLE001 - skip damaged page
                candidate = ""
            if _quality_ok(candidate) and _alnum_count(candidate) > _alnum_count(current):
                good[number] = candidate
                if "pymupdf" not in method_parts:
                    method_parts.append("pymupdf")

    warning: Optional[str] = None
    missing = [number for number in range(1, total + 1) if _alnum_count(good.get(number, "")) < 25]
    if missing and doc is not None:
        ocr = None
        try:
            from rapidocr_onnxruntime import RapidOCR

            ocr = RapidOCR()
        except Exception as exc:  # noqa: BLE001 - keep the text pages we have
            logger.warning("OCR engine unavailable: %s", exc.__class__.__name__)
        if ocr is not None:
            max_pages = max(1, int(settings.document_ocr_max_pages))
            processed = 0
            for number in missing:
                if processed >= max_pages:
                    break
                processed += 1
                try:
                    pixmap = doc[number - 1].get_pixmap(dpi=140)
                    ocr_text = _ocr_image(pixmap.tobytes("png"), ocr)
                except Exception:  # noqa: BLE001 - skip a page that cannot render
                    continue
                if _quality_ok(ocr_text) and _alnum_count(ocr_text) > _alnum_count(good.get(number, "")):
                    good[number] = ocr_text
                    if "ocr" not in method_parts:
                        method_parts.append("ocr")
            skipped = len(missing) - processed
            if skipped > 0:
                warning = (
                    f"OCR was limited to {processed} page(s); {skipped} scanned page(s) "
                    "were not read."
                )
        elif missing:
            warning = "Some pages have no text and OCR is not available on this server."

    if doc is not None:
        try:
            doc.close()
        except Exception:  # noqa: BLE001 - already closed
            pass

    ordered = []
    for number in sorted(good):
        cleaned = _clean_page_text(good.get(number, ""))
        if cleaned:
            ordered.append((number, cleaned))
    method = "+".join(method_parts) if method_parts else "none"
    if not ordered:
        return ExtractedDocument(
            [],
            method,
            "No readable text could be extracted from this PDF. It may be a scanned "
            "image, damaged, or password protected.",
            warning,
        )
    return ExtractedDocument(ordered, method, None, warning)


def extract_document_bytes(
    data: bytes, filename: str, content_type: Optional[str] = None
) -> ExtractedDocument:
    """Extract a document with page numbers and truthful method/error metadata."""

    suffix = Path(filename or "").suffix.lower()
    if suffix in PDF_SUFFIXES or (content_type or "").lower().split(";")[0].strip() == "application/pdf":
        return _extract_pdf(data)
    if not supports(filename, content_type):
        return ExtractedDocument([], "none", "This file type does not contain extractable text.")
    text, error = _extract_legacy_bytes(data, filename, content_type)
    if error or not (text or "").strip():
        return ExtractedDocument([], "none", error or "No text could be extracted from this file.")
    return ExtractedDocument([(1, text)], suffix.lstrip(".") or "text", None)


def extract_document(
    path: Path, filename: str, content_type: Optional[str] = None
) -> ExtractedDocument:
    if not supports(filename, content_type):
        return ExtractedDocument([], "none", "This file type does not contain extractable text.")
    try:
        data = path.read_bytes()
    except OSError as exc:
        logger.warning("Could not read %s for extraction: %s", filename, exc.__class__.__name__)
        return ExtractedDocument([], "none", "The stored file could not be read.")
    return extract_document_bytes(data, filename, content_type)


def extract_bytes(
    data: bytes, filename: str, content_type: Optional[str] = None
) -> Tuple[str, Optional[str]]:
    """Return ``(text, error)`` extracted from in-memory bytes."""

    document = extract_document_bytes(data, filename, content_type)
    if document.error and not document.pages:
        return "", document.error
    return document.text, document.error


def extract(path: Path, filename: str, content_type: Optional[str] = None) -> Tuple[str, Optional[str]]:
    """Return ``(text, error)``. ``text`` is empty when nothing could be extracted."""
    if not supports(filename, content_type):
        return "", "This file type does not contain extractable text."
    try:
        data = path.read_bytes()
    except OSError as exc:
        logger.warning("Could not read %s for extraction: %s", filename, exc.__class__.__name__)
        return "", "The stored file could not be read."
    return extract_bytes(data, filename, content_type)


def _clean_page_text(text: str) -> str:
    """Collapse dot leaders (tables of contents) and excess whitespace."""

    text = re.sub(r"(?:\s*\.\s*){4,}", " ... ", text or "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


_HEADING_NUMBERED = re.compile(r"^\d+(?:\.\d+)*[.)]?\s+[A-Za-z]")


def _looks_like_heading(line: str) -> bool:
    if len(line) < 3 or len(line) > 120:
        return False
    if line.startswith("#"):
        return True
    if re.match(r"^(chapter|section|part|appendix)\b", line, re.I):
        return True
    stripped = line.rstrip()
    if _HEADING_NUMBERED.match(stripped) and not stripped.endswith((".", "?", "!", ":")):
        return True
    words = stripped.split()
    if (
        1 < len(words) <= 8
        and not stripped.endswith((".", "?", "!", ",", ";", ":"))
        and sum(1 for word in words if word[:1].isupper()) >= max(1, int(len(words) * 0.6))
        and not re.search(r"\d{4}", stripped)
    ):
        return True
    return False


def chunk_pages(
    pages: Sequence[Tuple[int, str]],
    size: Optional[int] = None,
    overlap: Optional[int] = None,
) -> List[dict]:
    """Split pages into overlapping chunks that keep page and section metadata."""

    chunk_size = max(300, int(size or settings.document_chunk_chars))
    chunk_overlap = max(0, min(int(overlap if overlap is not None else settings.document_chunk_overlap), chunk_size // 2))
    chunks: List[dict] = []

    def add_chunk(page_number: int, section: Optional[str], content: str) -> None:
        clean = content.strip()
        if not clean:
            return
        chunks.append(
            {
                "chunk_index": len(chunks),
                "page_number": page_number,
                "section": section[:255] if section else None,
                "content": clean,
            }
        )

    for page_number, text in pages:
        section: Optional[str] = None
        buffer = ""

        def flush() -> None:
            nonlocal buffer
            if buffer.strip():
                add_chunk(page_number, section, buffer)
            buffer = ""

        for raw_line in (text or "").splitlines():
            line = raw_line.strip()
            if not line:
                if buffer and not buffer.endswith("\n\n"):
                    buffer += "\n"
                continue
            if _looks_like_heading(line):
                heading = line.lstrip("#").strip()[:200]
                # Start a new chunk only when the current one has real content.
                # Short title lines on the cover or table of contents must not
                # create dozens of tiny one-line chunks.
                if not buffer.strip():
                    section = heading
                elif len(buffer.strip()) >= min(400, chunk_size // 3):
                    flush()
                    section = heading
            if len(line) > chunk_size:
                flush()
                step = max(1, chunk_size - chunk_overlap)
                for start in range(0, len(line), step):
                    piece = line[start : start + chunk_size].strip()
                    if piece:
                        add_chunk(page_number, section, piece)
                    if start + chunk_size >= len(line):
                        break
                continue
            if buffer and len(buffer) + len(line) + 1 > chunk_size:
                previous = buffer
                flush()
                if chunk_overlap and len(previous) > chunk_overlap:
                    buffer = previous[-chunk_overlap:].strip() + "\n"
            buffer += line + "\n"
        flush()
    return chunks


def chunk(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> List[str]:
    if not text:
        return []
    if len(text) <= size:
        return [text]
    chunks: List[str] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + size)
        window = text[start:end]
        boundary = max(window.rfind("\n\n"), window.rfind(". "), window.rfind("? "), window.rfind("! "))
        if boundary > size * 0.5:
            end = start + boundary + 1
        chunks.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return [item for item in chunks if item]


_TOKENS = re.compile(r"[a-z0-9][a-z0-9'-]{1,}")


def _terms(value: str) -> List[str]:
    return _TOKENS.findall((value or "").lower())


OVERVIEW_HINTS = (
    "topic",
    "topics",
    "summary",
    "summarize",
    "summarise",
    "overview",
    "contents",
    "table of contents",
    "chapter",
    "chapters",
    "outline",
    "what is this",
    "what's this",
    "about this",
    "what does this",
)


def passages(
    documents: Sequence[Tuple[str, str]],
    query: str,
    *,
    limit: int = 4,
    max_chars: int = 6_000,
) -> List[Tuple[str, str]]:
    # Overview questions ("what topics are in this file?") need the start of
    # the document, where the title and table of contents are. Keyword ranking
    # alone would return random middle pages.
    lowered_query = (query or "").lower()
    if documents and any(hint in lowered_query for hint in OVERVIEW_HINTS):
        overview: List[Tuple[str, str]] = []
        used = 0
        budget = max(max_chars, 18_000)
        for filename, text in documents:
            for part in chunk(text):
                if overview and used + len(part) > budget:
                    break
                overview.append((filename, part))
                used += len(part)
                if used >= budget:
                    break
            if used >= budget:
                break
        if overview:
            return overview

    query_terms = [term for term in _terms(query) if len(term) > 2]
    wanted = set(query_terms)
    scored: List[Tuple[float, str, str]] = []

    for filename, text in documents:
        for index, part in enumerate(chunk(text)):
            tokens = _terms(part)
            if not tokens:
                continue
            hits = sum(1 for token in tokens if token in wanted)
            density = hits / (len(tokens) ** 0.5 or 1)
            position_bonus = 0.6 if index == 0 else 0.0
            scored.append((density + position_bonus, filename, part))

    scored.sort(key=lambda item: item[0], reverse=True)
    selected: List[Tuple[str, str]] = []
    used = 0
    seen: set[str] = set()
    for score, filename, part in scored:
        if part in seen:
            continue
        if used and used + len(part) > max_chars:
            continue
        selected.append((filename, part))
        seen.add(part)
        used += len(part)
        if len(selected) >= limit:
            break
    if not selected and documents:
        filename, text = documents[0]
        selected.append((filename, text[:max_chars]))
    return selected


def build_context(passages_list: Iterable[Tuple[str, str]]) -> str:
    blocks = []
    for filename, part in passages_list:
        blocks.append(f"--- {filename} ---\n{part.strip()}")
    return "\n\n".join(blocks)
