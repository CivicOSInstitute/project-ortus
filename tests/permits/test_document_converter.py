"""
Tests for document converter — PDF/HTML/Text → Legal IR JSON.
"""

import json
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from src.permits.document_converter import (
    convert_document, convert_document_to_file, extract_text,
    extract_text_from_html, _find_sections, _split_into_provisions,
    _extract_elements,
)


# ---------------------------------------------------------------------------
# Fixtures — sample municipal code documents
# ---------------------------------------------------------------------------

FENCE_ORDINANCE_TEXT = """
Section 4.1 Fence Regulations

Section 4.1.1 Height Restrictions
No fence in a residential district shall exceed six (6) feet in height.
Fences in front yards shall not exceed four (4) feet in height.

Section 4.1.2 Material Restrictions
Barbed wire fences are prohibited in residential districts.
Electric fences are prohibited in all districts.
Approved materials include wood, vinyl, aluminum, chain link, and wrought iron.

Section 4.1.3 Corner Lot Provisions
Fences on corner lots shall not exceed three (3) feet in height within
twenty-five (25) feet of the street intersection.

Section 4.1.4 Historic District Requirements
Fences in historic districts must match the architectural character of the
neighborhood and require design review board approval prior to installation.

Section 4.1.5 Setback Requirements
Fences must be set back at least two (2) feet from the property line unless
the fence is a boundary fence mutually agreed upon by both property owners.
"""

SHED_ORDINANCE_TEXT = """
Section 5.1 Accessory Structure Regulations

Section 5.1.1 Size Limitations
Accessory structures including sheds shall not exceed two hundred (200) square
feet in area without an additional building permit.

Section 5.1.2 Setback Requirements
Sheds and accessory structures must be at least five (5) feet from all
property lines and shall not be located in front yards.

Section 5.1.3 Height Restrictions
Sheds shall not exceed twelve (12) feet in height as measured from grade
to the peak of the roof.

Section 5.1.4 Exemptions
Storage structures of one hundred (100) square feet or less shall be exempt
from permit requirements provided they meet all setback requirements.
"""

WINDOW_ORDINANCE_TEXT = """
Section 6.1 Window Replacement Regulations

Section 6.1.1 General Requirements
Window replacements that do not change the size, shape, or location of the
opening are exempt from permit requirements.

Section 6.1.2 Historic District Requirements
Window replacements in historic districts shall match the original window
style, material, and configuration. Modern materials that replicate the
historic appearance may be approved by the design review board.

Section 6.1.3 Front Facade
Window replacements on the front facade of a dwelling require design review
if the property is in a designated historic district.
"""


@pytest.fixture
def fence_text_file(tmp_path):
    p = tmp_path / "fence_ordinance.txt"
    p.write_text(FENCE_ORDINANCE_TEXT)
    return p


@pytest.fixture
def shed_text_file(tmp_path):
    p = tmp_path / "shed_ordinance.txt"
    p.write_text(SHED_ORDINANCE_TEXT)
    return p


@pytest.fixture
def window_text_file(tmp_path):
    p = tmp_path / "window_ordinance.txt"
    p.write_text(WINDOW_ORDINANCE_TEXT)
    return p


@pytest.fixture
def html_file(tmp_path):
    p = tmp_path / "ordinance.html"
    p.write_text("""<html><body>
<h1>Section 4.1 Fence Regulations</h1>
<p>No fence shall exceed six (6) feet in height.</p>
<p>Barbed wire fences are prohibited in residential districts.</p>
</body></html>""")
    return p


# ===========================================================================
# Text Extraction
# ===========================================================================

class TestTextExtraction:
    def test_extract_text_file(self, fence_text_file):
        text = extract_text(fence_text_file)
        assert "Section 4.1" in text
        assert "shall exceed six" in text

    def test_extract_html_file(self, html_file):
        text = extract_text(html_file)
        assert "Section 4.1" in text
        assert "shall exceed six" in text
        assert "<html>" not in text  # tags stripped

    def test_unsupported_format(self, tmp_path):
        p = tmp_path / "file.xyz"
        p.write_text("content")
        with pytest.raises(ValueError, match="Unsupported format"):
            extract_text(p)


class TestHtmlExtraction:
    def test_strips_tags(self, html_file):
        text = extract_text_from_html(html_file)
        assert "<p>" not in text
        assert "<h1>" not in text

    def test_preserves_content(self, html_file):
        text = extract_text_from_html(html_file)
        assert "fence" in text.lower()


# ===========================================================================
# Section Detection
# ===========================================================================

class TestSectionDetection:
    def test_finds_sections(self):
        sections = _find_sections(FENCE_ORDINANCE_TEXT)
        assert len(sections) >= 4
        ids = [s["section_id"] for s in sections]
        assert "4.1" in ids
        assert "4.1.1" in ids

    def test_section_positions_ordered(self):
        sections = _find_sections(FENCE_ORDINANCE_TEXT)
        positions = [s["start"] for s in sections]
        assert positions == sorted(positions)

    def test_shed_sections(self):
        sections = _find_sections(SHED_ORDINANCE_TEXT)
        ids = [s["section_id"] for s in sections]
        assert "5.1" in ids
        assert "5.1.1" in ids


class TestProvisionSplitting:
    def test_splits_into_provisions(self):
        provisions = _split_into_provisions(FENCE_ORDINANCE_TEXT)
        assert len(provisions) >= 4
        assert any("4_1_1" in p["provision_id"] for p in provisions)

    def test_no_sections_single_provision(self):
        text = "This is a simple ordinance with no sections. It just has text."
        provisions = _split_into_provisions(text)
        assert len(provisions) == 1
        assert provisions[0]["provision_id"] == "prov_1"

    def test_provisions_have_source_text(self):
        provisions = _split_into_provisions(FENCE_ORDINANCE_TEXT)
        for p in provisions:
            assert len(p["source_text"]) > 0


# ===========================================================================
# Element Extraction
# ===========================================================================

class TestElementExtraction:
    def test_extracts_threshold(self):
        elements = _extract_elements("No fence shall not exceed 6 feet in height.")
        thresholds = [e for e in elements if e["element_type"] == "threshold"]
        assert len(thresholds) >= 1
        cond = thresholds[0]["conditions"][0]
        assert cond["expression"]["value"] == 6.0
        assert cond["expression"]["operator"] == "less_than_or_equal"

    def test_extracts_prohibition(self):
        elements = _extract_elements("Barbed wire fences are prohibited in residential districts and shall not be installed.")
        prohibitions = [e for e in elements if e["element_type"] == "prohibition"]
        assert len(prohibitions) >= 1

    def test_extracts_minimum(self):
        elements = _extract_elements("Sheds must be at least 5 feet from all property lines and shall comply with setback requirements.")
        thresholds = [e for e in elements if e["element_type"] == "threshold"]
        assert len(thresholds) >= 1
        cond = thresholds[0]["conditions"][0]
        assert cond["expression"]["value"] == 5.0
        assert cond["expression"]["operator"] == "greater_than_or_equal"

    def test_extracts_exemption(self):
        elements = _extract_elements("Storage structures of 100 square feet or less shall be exempt from permit requirements provided they meet all setback requirements.")
        # Exemption text gets captured as obligation (shall be exempt) or threshold (100 sq ft)
        assert len(elements) >= 1

    def test_empty_lines_ignored(self):
        elements = _extract_elements("")
        assert len(elements) == 0

    def test_short_lines_ignored(self):
        elements = _extract_elements("OK")
        assert len(elements) == 0


# ===========================================================================
# Full Conversion
# ===========================================================================

class TestFullConversion:
    def test_fence_ordinance(self, fence_text_file):
        result = convert_document(fence_text_file, tenant_id="springfield-il")
        assert result["ir_type"] == "legal_ir"
        assert result["tenant_id"] == "springfield-il"
        assert len(result["provisions"]) >= 4
        # Should have extracted elements
        total_elements = sum(len(p["elements"]) for p in result["provisions"])
        assert total_elements >= 5  # height, materials, corner lot, historic, setback

    def test_shed_ordinance(self, shed_text_file):
        result = convert_document(shed_text_file, tenant_id="springfield-il")
        assert result["ir_type"] == "legal_ir"
        assert len(result["provisions"]) >= 3
        total_elements = sum(len(p["elements"]) for p in result["provisions"])
        assert total_elements >= 3  # size, setback, height, exemption

    def test_window_ordinance(self, window_text_file):
        result = convert_document(window_text_file, tenant_id="springfield-il")
        assert result["ir_type"] == "legal_ir"
        assert len(result["provisions"]) >= 2

    def test_metadata_populated(self, fence_text_file):
        result = convert_document(
            fence_text_file,
            tenant_id="springfield-il",
            source_title="Fence Ordinance 2024",
            source_jurisdiction="Springfield, IL",
        )
        assert result["source"]["source_title"] == "Fence Ordinance 2024"
        assert result["source"]["source_jurisdiction"] == "Springfield, IL"
        assert result["compilation_metadata"]["total_provisions"] > 0

    def test_deterministic_output(self, fence_text_file):
        r1 = convert_document(fence_text_file, tenant_id="sp")
        r2 = convert_document(fence_text_file, tenant_id="sp")
        assert r1["source"]["source_hash"] == r2["source"]["source_hash"]
        assert len(r1["provisions"]) == len(r2["provisions"])

    def test_different_tenants_different_hashes(self, fence_text_file):
        r1 = convert_document(fence_text_file, tenant_id="town-a")
        r2 = convert_document(fence_text_file, tenant_id="town-b")
        assert r1["source"]["source_hash"] != r2["source"]["source_hash"]

    def test_html_conversion(self, html_file):
        result = convert_document(html_file, tenant_id="test")
        assert result["ir_type"] == "legal_ir"
        assert len(result["provisions"]) >= 1


class TestConversionToFile:
    def test_writes_json_file(self, fence_text_file, tmp_path):
        output = tmp_path / "output.legal_ir.json"
        result_path = convert_document_to_file(fence_text_file, output)
        assert result_path.exists()
        data = json.loads(result_path.read_text())
        assert data["ir_type"] == "legal_ir"

    def test_default_output_path(self, fence_text_file):
        result_path = convert_document_to_file(fence_text_file)
        assert result_path.suffix == ".json"
        assert result_path.exists()
        data = json.loads(result_path.read_text())
        assert data["ir_type"] == "legal_ir"
        result_path.unlink()  # cleanup


class TestPDFConversion:
    """PDF tests — creates a simple PDF from text."""

    def test_pdf_extraction(self, tmp_path):
        """Test PDF extraction with a generated PDF."""
        # pdfplumber can read any valid PDF
        # We'll test the text extraction path is correct
        # Real PDFs would be uploaded by municipalities
        try:
            from reportlab.pdfgen import canvas as pdf_canvas
            pdf_path = tmp_path / "test.pdf"
            c = pdf_canvas.Canvas(str(pdf_path))
            c.drawString(72, 750, "Section 4.1 Fence Regulations")
            c.drawString(72, 720, "No fence shall exceed six (6) feet in height.")
            c.save()
            result = convert_document(pdf_path, tenant_id="test")
            assert result["ir_type"] == "legal_ir"
        except ImportError:
            pytest.skip("reportlab not installed — PDF write test skipped")

    def test_pdf_not_available_without_pdfplumber(self):
        """Verify graceful handling when pdfplumber is missing."""
        import src.permits.document_converter as dc
        original = dc.PDF_AVAILABLE
        try:
            dc.PDF_AVAILABLE = False
            with pytest.raises(ImportError):
                dc.extract_text_from_pdf("/nonexistent.pdf")
        finally:
            dc.PDF_AVAILABLE = original


def test_converter_output_accepted_by_legal_ir():
    """Converter output must validate against LegalIRDocument schema."""
    from src.permits.document_converter import convert_document
    from src.ir.schemas.legal_ir_schema import LegalIRDocument

    result = convert_document("No fence shall exceed six (6) feet in height.", tenant_id="test")
    legal_ir = LegalIRDocument.from_dict(result)  # must NOT raise
    assert legal_ir.ir_type == "legal_ir"
    assert len(legal_ir.provisions) > 0
    for prov in legal_ir.provisions:
        for elem in prov.elements:
            assert isinstance(elem.confidence, float)
            assert 0.0 <= elem.confidence <= 1.0
