"""
Document Converter — PDF/HTML/Text → Legal IR JSON.

Takes a municipal code document (PDF, HTML, or plain text) and converts
it into the Legal IR JSON format that the ORTUS IR pipeline expects.

Designed for real municipal code documents:
  - Handles 200+ page PDFs
  - Preserves page boundaries in provenance
  - Merges sections spanning page breaks
  - Progress callbacks for large documents
  - Memory-efficient streaming for PDFs

Pipeline:
  1. Extract text from document (PDF via pdfplumber, HTML via regex, text as-is)
  2. Parse structure: identify sections, provisions, paragraphs
  3. Extract provisions with element-level detail
  4. Output Legal IR JSON (Dialect 1 format)

Supported input formats:
  - PDF (.pdf)
  - HTML (.html, .htm)
  - Plain text (.txt, .md)

Usage:
  from src.permits.document_converter import convert_document

  legal_ir = convert_document("path/to/ordinance.pdf", tenant_id="springfield-il")
  # legal_ir is a dict in Legal IR format ready for the IR pipeline
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Callable, Optional

try:
    import pdfplumber
    PDF_AVAILABLE = True
except ImportError:
    PDF_AVAILABLE = False

from src.ir.parser.canonical_json import compute_hash
from src.permits.fact_vocabulary import GENERIC_FIELDS as _VOCABULARY_GENERIC_FIELDS, infer_field as _vocabulary_infer_field


# ---------------------------------------------------------------------------
# Large document limits
# ---------------------------------------------------------------------------

MAX_PAGES = 2000          # Municipal codes can be 500-1500 pages
MAX_CHARS_PER_PAGE = 8000  # Typical full page
MAX_TOTAL_CHARS = MAX_PAGES * MAX_CHARS_PER_PAGE
PAGE_BATCH_SIZE = 50       # Process PDFs in batches for memory efficiency

# Deterministic timestamp used for provenance so converter output is
# reproducible (stable hashes across runs for the same input).
_DETERMINISTIC_EPOCH = "2024-01-01T00:00:00.000000Z"


# ---------------------------------------------------------------------------
# Text extraction
# ---------------------------------------------------------------------------

def extract_text_from_pdf(
    path: str | Path,
    max_pages: int = MAX_PAGES,
    progress_callback: Callable[[int, int], None] | None = None,
) -> str:
    """Extract all text from a PDF, handling multi-page documents.

    Args:
        path: Path to PDF file
        max_pages: Maximum pages to process (safety limit)
        progress_callback: Called with (current_page, total_pages) periodically

    Returns:
        All text concatenated with page markers.
    """
    if not PDF_AVAILABLE:
        raise ImportError("pdfplumber required for PDF extraction. Install with: pip install pdfplumber")

    pages = []
    with pdfplumber.open(str(path)) as pdf:
        total = min(len(pdf.pages), max_pages)

        for i, page in enumerate(pdf.pages[:total]):
            text = page.extract_text()
            if text and text.strip():
                # Add page marker for provenance
                pages.append(f"[PAGE {i + 1}]\n{text}")

            if progress_callback and (i + 1) % PAGE_BATCH_SIZE == 0:
                progress_callback(i + 1, total)

        if progress_callback and total % PAGE_BATCH_SIZE != 0:
            progress_callback(total, total)

    return "\n\n".join(pages)


def extract_text_from_pdf_with_page_map(
    path: str | Path,
    max_pages: int = MAX_PAGES,
) -> list[dict]:
    """Extract text from PDF with per-page metadata.

    Returns list of dicts:
      - page_number: 1-based
      - text: extracted text for that page
      - char_count: character count
    """
    if not PDF_AVAILABLE:
        raise ImportError("pdfplumber required for PDF extraction.")

    pages = []
    with pdfplumber.open(str(path)) as pdf:
        total = min(len(pdf.pages), max_pages)
        for i, page in enumerate(pdf.pages[:total]):
            text = page.extract_text() or ""
            pages.append({
                "page_number": i + 1,
                "text": text,
                "char_count": len(text),
            })
    return pages


def extract_text_from_html(path: str | Path) -> str:
    """Extract text from HTML, stripping tags."""
    content = Path(path).read_text(encoding="utf-8", errors="replace")
    # Remove scripts and styles
    content = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", content, flags=re.DOTALL | re.IGNORECASE)
    # Replace block elements with newlines
    content = re.sub(r"<(p|div|br|h[1-6]|li|tr)[^>]*>", "\n", content, flags=re.IGNORECASE)
    # Remove remaining tags
    content = re.sub(r"<[^>]+>", "", content)
    # Clean up whitespace
    content = re.sub(r"\n{3,}", "\n\n", content)
    content = re.sub(r"[ \t]+", " ", content)
    return content.strip()


def extract_text(
    path: str | Path,
    max_pages: int = MAX_PAGES,
    progress_callback: Callable[[int, int], None] | None = None,
) -> str:
    """Extract text from any supported document format."""
    path = Path(path)
    suffix = path.suffix.lower()

    if suffix == ".pdf":
        return extract_text_from_pdf(path, max_pages=max_pages, progress_callback=progress_callback)
    elif suffix in (".html", ".htm"):
        return extract_text_from_html(path)
    elif suffix in (".txt", ".md"):
        return path.read_text(encoding="utf-8", errors="replace")
    else:
        raise ValueError(f"Unsupported format: {suffix}. Supported: .pdf, .html, .htm, .txt, .md")


# ---------------------------------------------------------------------------
# Structure parsing — extract provisions from raw text
# ---------------------------------------------------------------------------

# Common municipal code section patterns
_SECTION_PATTERNS = [
    # "Section 4.1", "Sec. 4.1", "SECTION 4.1.2"
    re.compile(r"^(?:section|sec\.?)\s+(\d+(?:\.\d+)*)", re.IGNORECASE | re.MULTILINE),
    # "§ 4.1", "§4.1"
    re.compile(r"^§\s*(\d+(?:\.\d+)*)", re.MULTILINE),
    # "4.1.2 Title" — numbered at start of line
    re.compile(r"^(\d+(?:\.\d+){1,3})\s+", re.MULTILINE),
    # "Article IV", "ARTICLE 4"
    re.compile(r"^(?:article|art\.?)\s+([IVXLCDM]+|\d+)", re.IGNORECASE | re.MULTILINE),
    # "Chapter 4"
    re.compile(r"^(?:chapter|ch\.?)\s+(\d+)", re.IGNORECASE | re.MULTILINE),
]


def _find_sections(text: str) -> list[dict]:
    """Find section breaks in municipal code text.

    Returns list of dicts with:
      - section_id: the section number (e.g. "4.1.2")
      - start: character offset in text
      - line: the full line where section starts
    """
    sections = []
    for pattern in _SECTION_PATTERNS:
        for match in pattern.finditer(text):
            section_id = match.group(1)
            start = match.start()
            # Get the full line
            line_end = text.find("\n", start)
            line = text[start:line_end].strip() if line_end != -1 else text[start:start+200].strip()
            sections.append({
                "section_id": section_id,
                "start": start,
                "line": line,
            })

    # Sort by position and deduplicate
    sections.sort(key=lambda s: s["start"])
    seen = set()
    unique = []
    for s in sections:
        key = (s["section_id"], s["start"])
        if key not in seen:
            seen.add(key)
            unique.append(s)

    return unique


def _find_page_number(text: str, char_offset: int) -> int | None:
    """Find the page number for a character offset in PDF-extracted text.

    Looks backwards from char_offset for the nearest [PAGE N] marker.
    """
    # Search backwards for last page marker before this offset
    preceding = text[:char_offset]
    page_markers = list(re.finditer(r"\[PAGE (\d+)\]", preceding))
    if page_markers:
        return int(page_markers[-1].group(1))
    return None


def _split_into_provisions(text: str) -> list[dict]:
    """Split municipal code text into provisions.

    Returns list of dicts with:
      - provision_id: section identifier
      - source_text: the full text of the provision
      - title: first line (usually the section title)
      - page_number: page number in source PDF (if available)
    """
    sections = _find_sections(text)

    if not sections:
        # No sections found — treat entire document as one provision
        return [{
            "provision_id": "prov_1",
            "source_text": text.strip(),
            "title": text.strip()[:200],
            "page_number": _find_page_number(text, 0),
        }]

    provisions = []
    for i, section in enumerate(sections):
        start = section["start"]
        end = sections[i + 1]["start"] if i + 1 < len(sections) else len(text)
        source_text = text[start:end].strip()
        page_num = _find_page_number(text, start)

        provisions.append({
            "provision_id": f"prov_{section['section_id'].replace('.', '_')}",
            "source_text": source_text,
            "title": section["line"],
            "page_number": page_num,
        })

    return provisions


# Field names that indicate _infer_field fell back to a generic default
# rather than identifying a domain-specific field. Used to downgrade
# extraction confidence so downstream consumers can flag for review.
# Sourced from the shared fact vocabulary so converter and rule layers agree.
_GENERIC_FIELDS = _VOCABULARY_GENERIC_FIELDS

# Semantic-vagueness keywords that indicate a provision relies on a standard
# that needs human resolution (not an extractable threshold).
_VAGUENESS_PATTERN = re.compile(
    r"\b(?:reasonable|appropriate|sufficient|adequate)\b", re.IGNORECASE
)


def _extract_elements(provision_text: str) -> list[dict]:
    """Extract elements (conditions, obligations, thresholds) from a provision.

    Uses pattern matching for common legal language:
      - "shall not exceed X feet"
      - "must be at least X feet"
      - "no more than X"
      - "is prohibited"
      - "is required"

    Every returned element dict includes a ``confidence`` float in [0.0, 1.0],
    as required by the Legal IR schema:
      - 1.0: threshold matched with clear number, clear unit, and specific field
      - 0.8: threshold matched but unit was defaulted/inferred
      - 0.7: obligation/prohibition/exemption (no numeric conditions)
      - 0.4: threshold fell back to a generic field name
    """
    elements = []
    lines = provision_text.split("\n")
    elem_idx = 0
    threshold_found = False

    # Threshold patterns — handles "six (6) feet", "200 square feet", "$5,000"
    threshold_patterns = [
        (re.compile(r"(?:shall not exceed|not exceed|no more than|maximum|up to)\s+(?:\w+\s+)?\(?(\d+(?:,\d{3})*(?:\.\d+)?)\)?\s*(feet|ft|foot|inches|in|sq\s*ft|square\s*feet|square\s*foot|feet\s*squared?)", re.IGNORECASE), "threshold", "less_than_or_equal"),
        (re.compile(r"(?:shall not exceed|not exceed|no more than|maximum|up to)\s+\$?(\d+(?:,\d{3})*(?:\.\d+)?)", re.IGNORECASE), "threshold", "less_than_or_equal"),
        (re.compile(r"(?:must be at least|shall be at least|minimum of|no less than)\s+(?:\w+\s+)?\(?(\d+(?:,\d{3})*(?:\.\d+)?)\)?\s*(feet|ft|foot|inches|in|sq\s*ft|square\s*feet|square\s*foot)?", re.IGNORECASE), "threshold", "greater_than_or_equal"),
        (re.compile(r"(?:shall not be less than|must not be less than)\s+(?:\w+\s+)?\(?(\d+(?:,\d{3})*(?:\.\d+)?)\)?", re.IGNORECASE), "threshold", "greater_than_or_equal"),
        (re.compile(r"(?:of|exceeding)\s+(?:\w+\s+)?\(?(\d+(?:,\d{3})*(?:\.\d+)?)\)?\s*(sq\s*ft|square\s*feet|square\s*foot)", re.IGNORECASE), "threshold", "less_than_or_equal"),
        # "No [subject] shall/may exceed X [unit]" — negation at sentence start
        (re.compile(r"\bno\s+[\w-]+(?:\s+[\w-]+){0,4}?\s+(?:shall|may)\s+exceed\s+(?:[\w-]+\s+){0,3}\(?(\d+(?:,\d{3})*(?:\.\d+)?)\)?\s*(feet|ft|foot|inches|in|sq\s*ft|square\s*feet|square\s*foot|feet\s*squared?)", re.IGNORECASE), "threshold", "less_than_or_equal"),
        # "No [subject] shall/may exceed X" (currency or bare number)
        (re.compile(r"\bno\s+[\w-]+(?:\s+[\w-]+){0,4}?\s+(?:shall|may)\s+exceed\s+(?:[\w-]+\s+){0,3}\$?(\d+(?:,\d{3})*(?:\.\d+)?)", re.IGNORECASE), "threshold", "less_than_or_equal"),
        # "No [subject] shall be less than X [unit]"
        (re.compile(r"\bno\s+[\w-]+(?:\s+[\w-]+){0,4}?\s+shall\s+be\s+less\s+than\s+(?:[\w-]+\s+){0,3}\(?(\d+(?:,\d{3})*(?:\.\d+)?)\)?\s*(feet|ft|foot|inches|in|sq\s*ft|square\s*feet|square\s*foot)?", re.IGNORECASE), "threshold", "greater_than_or_equal"),
        # "No [subject] shall be erected/placed/located within X [unit] of" / "closer than X [unit]"
        (re.compile(r"\bno\s+[\w-]+(?:\s+[\w-]+){0,4}?\s+shall\s+be\s+(?:erected|placed|located|built|constructed|installed)\s+(?:within|closer\s+than)\s+(?:[\w-]+\s+){0,3}\(?(\d+(?:,\d{3})*(?:\.\d+)?)\)?\s*(feet|ft|foot|inches|in)", re.IGNORECASE), "threshold", "greater_than_or_equal"),
    ]

    # Obligation patterns
    obligation_patterns = [
        re.compile(r"(?:shall|must|is required to)\s+(.+?)(?:\.|;|$)", re.IGNORECASE),
    ]

    # Prohibition patterns
    prohibition_patterns = [
        re.compile(r"(?:shall not|must not|is prohibited|no .+ shall|is not permitted)", re.IGNORECASE),
    ]

    # Exemption patterns
    exemption_patterns = [
        re.compile(r"(?:is exempt|shall be exempt|exempt from|exception:|provided that)", re.IGNORECASE),
    ]

    seen_texts = set()

    for line in lines:
        line = line.strip()
        if not line or len(line) < 10:
            continue

        # Check for thresholds
        for pattern, elem_type, operator in threshold_patterns:
            match = pattern.search(line)
            if match:
                value = float(match.group(1).replace(",", ""))
                raw_unit = (
                    match.group(2).strip().lower()
                    if match.lastindex and match.lastindex >= 2 and match.group(2)
                    else ""
                )
                unit_was_captured = bool(raw_unit)

                # Normalize units
                unit_map = {"feet": "feet", "ft": "feet", "foot": "feet", "inches": "inches", "in": "inches"}
                unit = unit_map.get(raw_unit, raw_unit)

                field = _infer_field(line, value, unit)

                if field in _GENERIC_FIELDS:
                    confidence = 0.4
                elif not unit_was_captured:
                    confidence = 0.8
                else:
                    confidence = 1.0

                key = line[:300]
                if key not in seen_texts:
                    elements.append({
                        "element_id": f"elem_{elem_idx}",
                        "element_type": elem_type,
                        "source_text": key,
                        "confidence": confidence,
                        "conditions": [{
                            "condition_id": f"cond_{elem_idx}_0",
                            "condition_type": "boundary",
                            "expression": {
                                "field": field,
                                "operator": operator,
                                "value": value,
                                "unit": unit,
                            },
                        }],
                    })
                    elem_idx += 1
                    seen_texts.add(key)
                    threshold_found = True
                break

        else:
            # Check for prohibitions
            for pattern in prohibition_patterns:
                if pattern.search(line) and line[:300] not in seen_texts:
                    elements.append({
                        "element_id": f"elem_{elem_idx}",
                        "element_type": "prohibition",
                        "source_text": line[:300],
                        "confidence": 0.7,
                        "conditions": [],
                    })
                    elem_idx += 1
                    seen_texts.add(line[:300])
                    break
            else:
                # Check for obligations
                for pattern in obligation_patterns:
                    match = pattern.search(line)
                    if match and line[:300] not in seen_texts:
                        elements.append({
                            "element_id": f"elem_{elem_idx}",
                            "element_type": "obligation",
                            "source_text": line[:300],
                            "confidence": 0.7,
                            "conditions": [],
                        })
                        elem_idx += 1
                        seen_texts.add(line[:300])
                        break
                else:
                    # Check for exemptions
                    for pattern in exemption_patterns:
                        if pattern.search(line) and line[:300] not in seen_texts:
                            elements.append({
                                "element_id": f"elem_{elem_idx}",
                                "element_type": "exemption",
                                "source_text": line[:300],
                                "confidence": 0.7,
                                "conditions": [],
                            })
                            elem_idx += 1
                            seen_texts.add(line[:300])
                            break

    # Ambiguity detection — augment with synthetic scope_declaration elements
    # when the provision contains hallmarks of an unresolved rule.
    vagueness_match = _VAGUENESS_PATTERN.search(provision_text)
    if vagueness_match and not threshold_found:
        elements.append({
            "element_id": f"elem_{elem_idx}",
            "element_type": "scope_declaration",
            "source_text": provision_text[:300],
            "confidence": 0.3,
            "conditions": [],
            "ambiguity": {
                "type": "semantic_vagueness",
                "requires_resolution": True,
            },
        })
        elem_idx += 1

    if len(provision_text) > 400 and len(elements) == 0:
        elements.append({
            "element_id": f"elem_{elem_idx}",
            "element_type": "scope_declaration",
            "source_text": provision_text[:300],
            "confidence": 0.2,
            "conditions": [],
            "ambiguity": {
                "type": "missing_threshold",
                "requires_resolution": True,
            },
        })
        elem_idx += 1

    return elements


def _infer_field(line: str, value: float, unit: str) -> str:
    """Infer the canonical field name for an ordinance line.

    Thin wrapper around :func:`src.permits.fact_vocabulary.infer_field` — the
    returned name is guaranteed to be a key in ``VOCABULARY``. The ``value``
    argument is retained for signature stability but is unused.
    """
    name, _ = _vocabulary_infer_field(line, unit)
    return name


# ---------------------------------------------------------------------------
# Main converter
# ---------------------------------------------------------------------------

def convert_document(
    path: str | Path,
    tenant_id: str = "default",
    source_type: str = "ordinance",
    source_title: str = "",
    source_jurisdiction: str = "",
    effective_date: str = "2024-01-01",
    document_id: str | None = None,
    max_pages: int = MAX_PAGES,
    progress_callback: Callable[[int, int], None] | None = None,
) -> dict:
    """Convert a document to Legal IR JSON format.

    Handles large multi-page documents (200+ pages) with progress reporting.

    Args:
        path: Path to the document (PDF, HTML, or text)
        tenant_id: Municipality/tenant identifier
        source_type: Type of document ("ordinance", "regulation", "code")
        source_title: Title of the source document
        source_jurisdiction: Jurisdiction (e.g. "Springfield, IL")
        effective_date: When the code takes effect (YYYY-MM-DD)
        document_id: Override document ID (auto-generated if not provided)
        max_pages: Maximum PDF pages to process
        progress_callback: Called with (current, total) during extraction

    Returns:
        dict in Legal IR format, ready for the IR pipeline
    """
    # Accept either a file path or a raw text string. A string is treated
    # as raw text when it does not name an existing file and does not carry
    # a recognized document extension — this keeps file-path callers working
    # while letting callers (and tests) pass inline ordinance snippets.
    raw_text: Optional[str] = None
    if isinstance(path, str):
        candidate = Path(path)
        recognized = candidate.suffix.lower() in {".pdf", ".html", ".htm", ".txt", ".md"}
        if not recognized and not candidate.is_file():
            raw_text = path

    if raw_text is not None:
        text = raw_text
        path = Path("inline_text")
        file_stem = "inline_text"
        file_name = ""
    else:
        path = Path(path)
        # Step 1: Extract text
        text = extract_text(path, max_pages=max_pages, progress_callback=progress_callback)
        file_stem = path.stem
        file_name = path.name

    if not text.strip():
        raise ValueError(f"No text extracted from {path}")

    # Step 2: Generate document ID
    source_hash = compute_hash({"text": text, "tenant": tenant_id})
    if not document_id:
        document_id = f"doc-{file_stem}"

    # Step 3: Split into provisions
    raw_provisions = _split_into_provisions(text)

    # Step 4: Extract elements from each provision
    provisions = []
    for raw_prov in raw_provisions:
        elements = _extract_elements(raw_prov["source_text"])

        provision = {
            "provision_id": raw_prov["provision_id"],
            "provision_type": "section",
            "provision_order": len(provisions),
            "source_location": {
                "section": raw_prov["provision_id"],
                "text_span_start": 0,
                "text_span_end": len(raw_prov["source_text"]),
                "source_text": raw_prov["source_text"][:500],
                "page_number": raw_prov.get("page_number"),
            },
            "elements": elements,
            "provenance": {
                "source_document_id": document_id,
                "source_hash": source_hash,
                "extraction_method": "automated_parsing",
                "extracted_at": _DETERMINISTIC_EPOCH,
            },
        }
        provisions.append(provision)

    # Step 5: Build Legal IR document
    total_elements = sum(len(p["elements"]) for p in provisions)
    total_conditions = sum(
        len(e["conditions"])
        for p in provisions
        for e in p["elements"]
    )
    ambiguity_count = sum(
        1
        for p in provisions
        for e in p["elements"]
        if e.get("ambiguity") is not None
    )

    # Count pages for PDF
    page_count = None
    if raw_text is None and path.suffix.lower() == ".pdf" and PDF_AVAILABLE:
        with pdfplumber.open(str(path)) as pdf:
            page_count = len(pdf.pages)

    legal_ir = {
        "ir_type": "legal_ir",
        "ir_version": "1.0.0",
        "document_id": document_id,
        "tenant_id": tenant_id,
        "source": {
            "source_type": source_type,
            "source_document_id": document_id,
            "source_title": source_title or file_stem,
            "source_jurisdiction": source_jurisdiction,
            "effective_date": effective_date,
            "source_hash": source_hash,
            "source_file": file_name,
            "page_count": page_count,
        },
        "provisions": provisions,
        "compilation_metadata": {
            "total_provisions": len(provisions),
            "total_elements": total_elements,
            "total_conditions": total_conditions,
            "ambiguity_count": ambiguity_count,
            "converter_version": "0.2.0",
            "page_count": page_count,
        },
    }

    return legal_ir


def convert_document_to_file(
    input_path: str | Path,
    output_path: str | Path | None = None,
    **kwargs,
) -> Path:
    """Convert a document and write the Legal IR JSON to a file.

    Returns the path to the output file.
    """
    legal_ir = convert_document(input_path, **kwargs)

    if output_path is None:
        output_path = Path(input_path).with_suffix(".legal_ir.json")
    else:
        output_path = Path(output_path)

    output_path.write_text(json.dumps(legal_ir, indent=2, ensure_ascii=False))
    return output_path


def convert_large_document(
    path: str | Path,
    tenant_id: str = "default",
    progress_callback: Callable[[str, int, int], None] | None = None,
    **kwargs,
) -> dict:
    """Convert a large document with detailed progress reporting.

    Progress callback receives (stage, current, total):
      - ("extracting", page, total_pages)
      - ("parsing", provision, total_provisions)
      - ("complete", total_provisions, total_elements)

    Designed for documents 50+ pages.
    """
    path = Path(path)

    def _extraction_progress(current, total):
        if progress_callback:
            progress_callback("extracting", current, total)

    result = convert_document(
        path,
        tenant_id=tenant_id,
        progress_callback=_extraction_progress,
        **kwargs,
    )

    if progress_callback:
        total_elements = sum(len(p["elements"]) for p in result["provisions"])
        progress_callback("complete", len(result["provisions"]), total_elements)

    return result
