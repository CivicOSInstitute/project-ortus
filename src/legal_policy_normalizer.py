"""
Legal / Policy Source Normalizer.

Parses raw legal and policy text documents into the legal_policy_source.schema.json
contract. Performs section extraction, citation normalization, jurisdiction tagging,
and SHA-256 digest computation.

Run:  python -m src.legal_policy_normalizer [--raw <path>] [--schema <path>]
Verify: python -m pytest tests/test_legal_policy_normalizer.py -v
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import jsonschema
    _HAS_JSONSCHEMA = True
except ImportError:
    _HAS_JSONSCHEMA = False

# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class NormalizationError(ValueError):
    """Raised when a source document cannot be normalized."""

    def __init__(self, msg: str, field: str | None = None):
        self.field = field
        super().__init__(msg)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_SECTION_ID_PATTERNS = [
    re.compile(r'^\u00a7\s*(\S+)', re.UNICODE),        # § paragraph symbol
    re.compile(r'^Article\s+(\d+(?:\.\d+)?)', re.IGNORECASE),
    re.compile(r'^Section\s+(\d+(?:\.\d+)?)', re.IGNORECASE),
    re.compile(r'^(\d+(?:\.\d+)?)\s+[A-Z]', re.UNICODE),
    re.compile(r'^[A-Z][a-z]+(?:\s+[A-Z][a-z]+)*,\s+(\d+(?:\.\d+)?)', re.UNICODE),  # e.g., "Title 42, 1983"
]

_CITATION_TYPE_KEYWORDS = {
    'statute':      ['u.s.c.', 'usc', 'stat.', 'public law', 'p.l.'],
    'regulation':   ['c.f.r.', 'reg.', 'regulation'],
    'case':         ['f.2d', 'f.3d', 'f.4th', 's.ct.', 'u.s.', 'supp.'],
    'standard':    ['iso', 'iec', 'ieee', 'nist', 'ansi', 'astm'],
    'contract':    ['contract', 'agreement', 'sla'],
}

_COUNTRY_CODE_PATTERNS = [
    re.compile(r'^([A-Z]{2}):(.+)', re.UNICODE),          # "US:42 U.S.C."
    re.compile(r'^([A-Z]{2})\s+\d', re.UNICODE),           # "US 42..."
    re.compile(r'^GDPR\b', re.IGNORECASE),                 # EU-wide
    re.compile(r'^CCPA\b', re.IGNORECASE),                # US-CA
]

_NORMALIZER_VERSION = "1.0.0"

# ---------------------------------------------------------------------------
# Jurisdiction helpers
# ---------------------------------------------------------------------------


def extract_country_code(citation_ref: str) -> str | None:
    """Attempt to extract a country code from a citation reference string."""
    # Known EU
    if 'GDPR' in citation_ref or 'EU' in citation_ref:
        return 'EU'
    if 'UK' in citation_ref:
        return 'GB'
    # US federal common
    if re.search(r'U\.?S\.?C\.?|U\.?S\.?\s', citation_ref):
        return 'US'
    # Canada
    if re.search(r'R\.S\.?C\.?|S\.C\.', citation_ref):
        return 'CA'
    # Australia
    if re.search(r'Act\s+No\.|Cth', citation_ref):
        return 'AU'
    return None


def normalize_region(region_str: str | None) -> str:
    """Normalize region strings to a canonical form."""
    if not region_str:
        return "federal"
    region_str = region_str.strip().lower()
    if region_str in ("us", "usa", "united states", "federal"):
        return "federal"
    # State codes
    if re.match(r'^[a-z]{2}$', region_str):
        return region_str.upper()
    return region_str


# ---------------------------------------------------------------------------
# Citation normalization
# ---------------------------------------------------------------------------


def detect_citation_type(ref: str) -> str:
    """Detect citation type from reference string."""
    ref_lower = ref.lower()
    for ctype, keywords in _CITATION_TYPE_KEYWORDS.items():
        if any(kw in ref_lower for kw in keywords):
            return ctype
    return "other"


def normalize_citation_ref(ref: str) -> str:
    """Normalize whitespace and common abbreviations in a citation reference."""
    # Collapse excessive whitespace
    ref = re.sub(r'\s+', ' ', ref).strip()
    # Canonicalize section symbol
    ref = re.sub(r'\u00a7\s*', '\u00a7 ', ref)
    # Normalize "U.S.C." variations — only replace once, handle already-canonical
    ref = re.sub(r'\bU\.?S\.?C\.?\b', 'U.S.C.', ref)
    # Collapse any double periods
    ref = re.sub(r'\.\.+', '.', ref)
    return ref


# ---------------------------------------------------------------------------
# Section parsing
# ---------------------------------------------------------------------------


def split_into_sections(raw_text: str) -> list[dict[str, Any]]:
    """
    Split a raw legal/policy document text into sections.

    Attempts multiple heading patterns and extracts section IDs, headings,
    and body text. Falls back to paragraph-based splitting if fewer than
    two headings are detected.

    Handles paragraph symbols, Article headings, and Section headings.
    Leading newlines before headings are skipped so blank-line-separated
    heading blocks (common in legal documents) are parsed correctly.

    Returns a list of section dicts with keys: section_id, heading, text.
    """
    # Single alternation pattern so the regex engine picks the longest
    # match at each position (important when overlapping patterns like
    # "§ 1981" and "§ 1" both match the same text prefix).
    # (?m) at the start applies to all ^ anchors.
    _PAT_HEADING = re.compile(
        r"(?m)(?:^|\n)("                              # leading newline or start
        r"  \u00a7\s+\d+(?:\.\d+)?(?:(?<!\.)\.(?=\s))?(?:[^\S\r\n]*[^\n]+)?"  # § paragraph
        r"| Article\s+\d+(?:\.\d+)?(?:[^\S\r\n]*[^\n]+)?"               # Article heading
        r"| Section\s+\d+(?:\.\d+)?(?:[^\S\r\n]*[^\n]+)?"                # Section heading
        r")\s*\n",
        re.UNICODE | re.VERBOSE,
    )

    matches = list(_PAT_HEADING.finditer(raw_text))
    if len(matches) < 2:
        return _split_by_paragraphs(raw_text)

    sections: list[dict[str, Any]] = []
    for i, m in enumerate(matches):
        heading = m.group(1).strip()
        body_start = m.end()
        body_end = matches[i + 1].start() if i + 1 < len(matches) else len(raw_text)
        body = raw_text[body_start:body_end].strip()
        if not body:
            continue
        section_id = _extract_section_id(heading)
        sections.append({
            "section_id": section_id or f"s{i+1}",
            "heading": heading,
            "text": body,
        })

    # If all heading-parsed sections were empty, fall back to paragraphs
    if not sections:
        return _split_by_paragraphs(raw_text)

    return sections




def _split_by_paragraphs(raw_text: str) -> list[dict[str, Any]]:
    """Fallback: split by paragraph boundaries."""
    paras = [p.strip() for p in re.split(r'\n\s*\n', raw_text) if p.strip()]
    return [
        {
            "section_id": f"s{i+1}",
            "heading": f"Paragraph {i+1}",
            "text": p,
        }
        for i, p in enumerate(paras)
    ]


def _extract_section_id(heading: str) -> str | None:
    """Extract a canonical section ID from a heading string."""
    for pat in _SECTION_ID_PATTERNS:
        m = pat.match(heading.strip())
        if m:
            return m.group(0)
    return None


# ---------------------------------------------------------------------------
# Inline citation extraction
# ---------------------------------------------------------------------------


def extract_inline_citations(text: str, section_id: str) -> list[dict[str, Any]]:
    """
    Extract inline legal citations from section text.

    Returns a list of citation dicts suitable for the schema's `citations` field.
    """
    citations: list[dict[str, Any]] = []
    seen: set[str] = set()

    # Patterns for inline legal citations
    patterns = [
        re.compile(r'\b(\d+\s+U\.?S\.?C\.?\s+[\w\d]+)', re.UNICODE),           # 42 U.S.C. 1981
        re.compile(r'\b([A-Z][a-z]*(?:\s+[A-Z][a-z]+)*\s+\d+,\s+\d{4})'),   # Name 123, 2020
        re.compile(r'(\d+\s+C\.?F\.?R\.?\s+[\w.\d]+)', re.UNICODE),         # 45 C.F.R. 164
        re.compile(r'\b(GDPR\s+Art\.\s+\d+(?:\(\w+\))?)', re.IGNORECASE),   # GDPR Art. 17
        re.compile(r'(\u00a7\s*[\d.]+)', re.UNICODE),                        # § 1234
    ]

    for pat in patterns:
        for m in pat.finditer(text):
            ref = normalize_citation_ref(m.group(0))
            if ref in seen:
                continue
            seen.add(ref)
            ctype = detect_citation_type(ref)
            country_hint = extract_country_code(ref)
            citations.append({
                "type": ctype,
                "reference": ref,
                **({"jurisdiction_hint": country_hint} if country_hint else {}),
                "cited_in": [section_id],
            })

    return citations


# ---------------------------------------------------------------------------
# Top-level document citation extraction
# ---------------------------------------------------------------------------


def extract_document_citations(raw_text: str) -> list[dict[str, Any]]:
    """
    Extract top-level citations that appear at document scope (preamble, TOC, recitals).
    """
    citations: list[dict[str, Any]] = []
    seen: set[str] = set()

    # Extract all citation-like strings
    all_refs = re.findall(
        r'\b([A-Z][A-Za-z\s\d,]+?(?:\d{4}|U\.?S\.?C\.?|C\.?F\.?R\.?))\b(?:\s+\([^)]+\))?',
        raw_text
    )
    for ref in all_refs:
        ref = normalize_citation_ref(ref.strip())
        if len(ref) < 4 or ref in seen:
            continue
        seen.add(ref)
        ctype = detect_citation_type(ref)
        country_hint = extract_country_code(ref)
        cit = {
            "type": ctype,
            "reference": ref,
            "cited_in": [],
        }
        if country_hint:
            cit["jurisdiction_hint"] = country_hint
        citations.append(cit)

    return citations


# ---------------------------------------------------------------------------
# Main normalizer
# ---------------------------------------------------------------------------


def normalize_source(
    raw_text: str,
    source_id: str,
    source_title: str,
    source_type: str,
    jurisdiction_country: str,
    jurisdiction_region: str = "federal",
    jurisdiction_cross_border: bool = False,
    effective_date: str | None = None,
    schema_validate: bool = True,
    schema_path: str | Path | None = None,
) -> dict[str, Any]:
    """
    Normalize a raw legal/policy document into the legal_policy_source contract.

    Parameters
    ----------
    raw_text : str
        Raw text of the legal/policy document.
    source_id : str
        Unique identifier for this source.
    source_title : str
        Human-readable title.
    source_type : str
        One of the allowed source_type enum values.
    jurisdiction_country : str
        ISO 3166-1 alpha-2 country code.
    jurisdiction_region : str
        Sub-national region or 'federal'.
    jurisdiction_cross_border : bool
        Whether the source applies across multiple jurisdictions.
    effective_date : str, optional
        Effective date string (YYYY-MM-DD).
    schema_validate : bool
        Whether to validate the output against the schema (requires jsonschema).
    schema_path : Path, optional
        Path to the schema file (defaults to bundled schema).

    Returns
    -------
    dict
        Normalized source dict conforming to legal_policy_source.schema.json.

    Raises
    ------
    NormalizationError
        When required fields are missing or normalization fails.
    ImportError
        When schema_validate=True but jsonschema is not installed.
    jsonschema.ValidationError
        When schema validation fails.
    """
    if not raw_text or not raw_text.strip():
        raise NormalizationError("raw_text cannot be empty", field="raw_text")
    if not source_id:
        raise NormalizationError("source_id cannot be empty", field="source_id")
    if not source_title:
        raise NormalizationError("source_title cannot be empty", field="source_title")

    # Compute raw digest
    raw_digest = hashlib.sha256(raw_text.encode('utf-8')).hexdigest()

    # Parse sections
    sections = split_into_sections(raw_text)

    # Extract citations per section, then deduplicate
    section_citations: dict[str, list[dict[str, Any]]] = {}
    for sec in sections:
        cits = extract_inline_citations(sec['text'], sec['section_id'])
        if cits:
            section_citations[sec['section_id']] = cits

    # Merge section citations into sections
    for sec in sections:
        sec['citations'] = section_citations.get(sec['section_id'], [])
        sec['tags'] = _infer_section_tags(sec)

    # Extract document-level citations
    doc_citations = extract_document_citations(raw_text)

    # Merge doc-level and section-level; section-level refs take precedence
    all_refs: dict[str, dict[str, Any]] = {}
    for cit in doc_citations:
        all_refs[cit['reference']] = cit
    for sec in sections:
        for cit in sec.get('citations', []):
            ref = cit['reference']
            if ref in all_refs:
                # Merge cited_in
                for sid in cit.get('cited_in', []):
                    if sid not in all_refs[ref].get('cited_in', []):
                        all_refs[ref]['cited_in'].append(sid)
            else:
                all_refs[ref] = cit

    # Build the normalized structure
    normalized: dict[str, Any] = {
        "source_id": source_id,
        "source_title": source_title,
        "source_type": source_type,
        "jurisdiction": {
            "country": jurisdiction_country.upper(),
            "region": normalize_region(jurisdiction_region),
            "cross_border": jurisdiction_cross_border,
        },
        "sections": sections,
        "ingested_at": datetime.now(timezone.utc).isoformat(),
        "normalizer_version": _NORMALIZER_VERSION,
        "raw_digest": raw_digest,
    }

    if effective_date:
        normalized["effective_date"] = effective_date

    if all_refs:
        normalized["citations"] = list(all_refs.values())

    # Schema validation
    if schema_validate:
        if not _HAS_JSONSCHEMA:
            raise ImportError(
                "jsonschema is required for schema validation. "
                "Install with: pip install jsonschema"
            )
        if schema_path:
            with open(schema_path) as f:
                schema = json.load(f)
        else:
            schema_path_local = (
                Path(__file__).parent.parent / "schemas" / "legal_policy_source.schema.json"
            )
            if not schema_path_local.exists():
                raise FileNotFoundError(f"Schema not found at {schema_path_local}")
            with open(schema_path_local) as f:
                schema = json.load(f)

        validator = jsonschema.Draft202012Validator(schema)
        errors = list(validator.iter_errors(normalized))
        if errors:
            raise jsonschema.ValidationError(
                f"Schema validation failed: " + "; ".join(f"{e.json_path}: {e.message}" for e in errors)
            )

    return normalized


# ---------------------------------------------------------------------------
# Tag inference
# ---------------------------------------------------------------------------


def _infer_section_tags(section: dict[str, Any]) -> list[str]:
    """Infer domain tags from section heading and text."""
    tags: set[str] = set()
    combined = (section.get('heading', '') + ' ' + section.get('text', '')).lower()

    tag_keywords = {
        'pii':            ['personally identifiable', 'pii', 'personal data', 'personal information'],
        'data_retention': ['retention', 'retain', 'delete', 'archive', 'ttl', 'dispose'],
        'security':       ['security', 'encryption', 'access control', 'authentication', 'authorization'],
        'reporting':      ['report', 'disclose', 'disclosure', 'notify', 'notification'],
        'breach':         ['breach', 'incident', 'violation', 'non-compliance'],
        'consent':        ['consent', 'opt-in', 'opt-out', 'agreement'],
        'jurisdiction':   ['jurisdiction', 'applicable law', 'governing law', 'venue'],
        'definitions':    ['definition', 'defined', 'means'],
    }

    for tag, keywords in tag_keywords.items():
        if any(kw in combined for kw in keywords):
            tags.add(tag)

    return sorted(tags)


# ---------------------------------------------------------------------------
# CLI entrypoint
# ---------------------------------------------------------------------------

def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Normalize a legal/policy text source")
    parser.add_argument("--raw", required=True, help="Path to raw text file")
    parser.add_argument("--source-id", required=True, help="Source document ID")
    parser.add_argument("--title", required=True, help="Source document title")
    parser.add_argument("--type", dest="source_type", required=True,
                        choices=["statute", "regulation", "policy", "contract",
                                 "case_law", "standard", "guidance", "other"],
                        help="Source document type")
    parser.add_argument("--country", required=True, help="ISO 3166-1 alpha-2 country code")
    parser.add_argument("--region", default="federal", help="Region or 'federal'")
    parser.add_argument("--effective", dest="effective_date",
                        help="Effective date (YYYY-MM-DD)")
    parser.add_argument("--no-validate", dest="no_validate", action="store_true",
                        help="Skip schema validation")
    parser.add_argument("--schema", dest="schema_path",
                        help="Path to legal_policy_source.schema.json")
    parser.add_argument("--out", dest="output_path",
                        help="Output path (default: stdout)")
    args = parser.parse_args()

    raw_text = Path(args.raw).read_text(encoding='utf-8')
    result = normalize_source(
        raw_text=raw_text,
        source_id=args.source_id,
        source_title=args.title,
        source_type=args.source_type,
        jurisdiction_country=args.country,
        jurisdiction_region=args.region,
        effective_date=args.effective_date,
        schema_validate=not args.no_validate,
        schema_path=args.schema_path or None,
    )

    output = json.dumps(result, indent=2, ensure_ascii=False)
    if args.output_path:
        Path(args.output_path).write_text(output, encoding='utf-8')
        print(f"[normalizer] Wrote: {args.output_path}")
    else:
        print(output)

    return 0


if __name__ == "__main__":
    sys.exit(main())
