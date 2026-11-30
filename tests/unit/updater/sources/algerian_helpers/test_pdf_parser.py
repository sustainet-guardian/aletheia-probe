# SPDX-License-Identifier: MIT
"""Unit tests for PDF parser."""

from pathlib import Path
from unittest.mock import MagicMock, mock_open, patch

import pytest

from aletheia_probe.updater.sources.algerian_helpers.pdf_parser import PDFTextExtractor


class TestPDFTextExtractor:
    """Test suite for PDFTextExtractor class."""

    def test_parse_pdf_file_not_exists(self, tmp_path: Path) -> None:
        """Test parsing non-existent file raises FileNotFoundError."""
        extractor = PDFTextExtractor()
        pdf_path = tmp_path / "nonexistent.pdf"

        with pytest.raises(FileNotFoundError, match="PDF file not found"):
            extractor.parse_pdf_file(pdf_path, 2024)

    def test_parse_pdf_file_directory_not_file(self, tmp_path: Path) -> None:
        """Test parsing directory instead of file raises ValueError."""
        extractor = PDFTextExtractor()

        with pytest.raises(ValueError, match="PDF path must be a file"):
            extractor.parse_pdf_file(tmp_path, 2024)

    def test_parse_pdf_file_invalid_extension(self, tmp_path: Path) -> None:
        """Test parsing file with wrong extension raises ValueError."""
        extractor = PDFTextExtractor()
        txt_file = tmp_path / "test.txt"
        txt_file.touch()

        with pytest.raises(ValueError, match="Invalid file extension"):
            extractor.parse_pdf_file(txt_file, 2024)

    @patch("aletheia_probe.updater.sources.algerian_helpers.pdf_parser.pypdf.PdfReader")
    @patch("builtins.open", new_callable=mock_open)
    def test_parse_pdf_file_single_entry(
        self, mock_file: MagicMock, mock_pdf_reader: MagicMock, tmp_path: Path
    ) -> None:
        """Test parsing PDF with single entry."""
        pdf_path = tmp_path / "test.pdf"
        pdf_path.touch()

        mock_page = MagicMock()
        mock_page.extract_text.return_value = "1 Test Journal https://example.com"
        mock_pdf_reader.return_value.pages = [mock_page]

        extractor = PDFTextExtractor()
        entries = extractor.parse_pdf_file(pdf_path, 2024)

        assert len(entries) == 1
        assert entries[0]["journal_name"] == "Test Journal"

    @patch("aletheia_probe.updater.sources.algerian_helpers.pdf_parser.pypdf.PdfReader")
    @patch("builtins.open", new_callable=mock_open)
    def test_parse_pdf_file_multiple_entries(
        self, mock_file: MagicMock, mock_pdf_reader: MagicMock, tmp_path: Path
    ) -> None:
        """Test parsing PDF with multiple entries."""
        pdf_path = tmp_path / "test.pdf"
        pdf_path.touch()

        mock_page = MagicMock()
        mock_page.extract_text.return_value = "1 First Journal\n2 Second Journal"
        mock_pdf_reader.return_value.pages = [mock_page]

        extractor = PDFTextExtractor()
        entries = extractor.parse_pdf_file(pdf_path, 2024)

        assert len(entries) == 2

    @patch("aletheia_probe.updater.sources.algerian_helpers.pdf_parser.pypdf.PdfReader")
    @patch("builtins.open", new_callable=mock_open)
    def test_parse_pdf_file_empty_content(
        self, mock_file: MagicMock, mock_pdf_reader: MagicMock, tmp_path: Path
    ) -> None:
        """Test parsing PDF with empty content."""
        pdf_path = tmp_path / "test.pdf"
        pdf_path.touch()

        mock_page = MagicMock()
        mock_page.extract_text.return_value = ""
        mock_pdf_reader.return_value.pages = [mock_page]

        extractor = PDFTextExtractor()
        entries = extractor.parse_pdf_file(pdf_path, 2024)

        assert len(entries) == 0


class TestEntryTextLayout:
    """Layout artefacts of the ministry's PDF tables (text as pypdf extracts it)."""

    @pytest.fixture
    def extractor(self) -> PDFTextExtractor:
        return PDFTextExtractor()

    def _parse(self, extractor: PDFTextExtractor, text: str) -> list[dict]:
        return extractor._parse_entry_text(text, "test.pdf", 2024)

    def test_cover_page_is_not_an_entry(self, extractor: PDFTextExtractor) -> None:
        text = (
            "République Algérienne Démocratique et Populaire\n"
            "Liste des revues scientifiques prédatrices\n"
            "N° Les Revues URL\n"
            "1 First Journal http://first.example/\n"
        )
        entries = self._parse(extractor, text)
        assert [e["journal_name"] for e in entries] == ["First Journal"]

    def test_page_header_row_is_skipped(self, extractor: PDFTextExtractor) -> None:
        text = (
            "32 African Journal of Biological Sciences https://www.afjbs.com/\n"
            "N° Les Revues URL\n"
            "33 Next Journal http://next.example/\n"
            "N° Editeurs URL\n"
        )
        entries = self._parse(extractor, text)
        assert [e["journal_name"] for e in entries] == [
            "African Journal of Biological Sciences",
            "Next Journal",
        ]

    def test_wrapped_url_is_rejoined(self, extractor: PDFTextExtractor) -> None:
        text = (
            "125 Atomic Spectroscopy\n"
            "http://atomicspectroscoopyjournal.com/index.php/at-\n"
            "spectrosc/\n"
            "http://www.at-spectrosc.com/as/home\n"
        )
        entry = self._parse(extractor, text)[0]
        assert entry["journal_name"] == "Atomic Spectroscopy"
        assert entry["metadata"]["urls"] == [
            "http://atomicspectroscoopyjournal.com/index.php/at-spectrosc/",
            "http://www.at-spectrosc.com/as/home",
        ]

    def test_url_split_at_space_is_rejoined(self, extractor: PDFTextExtractor) -> None:
        text = (
            "140 Beijing Ligong Daxue Xuebao "
            "https://chn.oversea.cnki.net/KNavi/JournalDetail?pcode=CJF D&pykm=BJLG\n"
        )
        entry = self._parse(extractor, text)[0]
        assert entry["journal_name"] == "Beijing Ligong Daxue Xuebao"
        assert entry["metadata"]["urls"] == [
            "https://chn.oversea.cnki.net/KNavi/JournalDetail?pcode=CJFD&pykm=BJLG"
        ]

    def test_glued_urls_are_split(self, extractor: PDFTextExtractor) -> None:
        text = "7 Some Publisher http://www.ceser.in/http://ceserpublications.com/\n"
        entry = self._parse(extractor, text)[0]
        assert entry["metadata"]["urls"] == [
            "http://www.ceser.in/",
            "http://ceserpublications.com/",
        ]

    def test_url_without_scheme_leaves_name(self, extractor: PDFTextExtractor) -> None:
        entry = self._parse(extractor, "9 Biogecko www.biogecko.co.nz/\n")[0]
        assert entry["journal_name"] == "Biogecko"
        assert entry["metadata"]["urls"] == ["http://www.biogecko.co.nz/"]

    def test_number_on_its_own_line_starts_entry(
        self, extractor: PDFTextExtractor
    ) -> None:
        text = (
            "306 Dr.BGR Publications http://www.drbgrpublications.in/\n"
            "307\n"
            "DRUNPP Sarajevo (Society for Development of\n"
            "Teaching and Business Processes)\n"
            "http://www.drunpp.ba/\n"
        )
        entries = self._parse(extractor, text)
        assert [e["journal_name"] for e in entries] == [
            "Dr.BGR Publications",
            "DRUNPP Sarajevo (Society for Development of Teaching and Business Processes)",
        ]
        assert entries[1]["metadata"]["urls"] == ["http://www.drunpp.ba/"]
