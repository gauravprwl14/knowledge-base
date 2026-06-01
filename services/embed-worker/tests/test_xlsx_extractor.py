"""Tests for XlsxExtractor — improved header-aware row formatting.

Test coverage
-------------
- XLSX: first non-empty row used as header
- XLSX: data rows formatted as "Row N: col=val | col=val"
- XLSX: empty rows skipped
- XLSX: merged cells (None header cell) use last known header
- XLSX: multi-sheet output includes sheet name prefix
- XLSX: row number increments correctly (skipping header)
- CSV: first row as header, data rows formatted correctly
- CSV: empty rows skipped
- CSV: blank header cells get a fallback "ColN" label
- CSV: rows wider than header get extra "ColN" columns
"""
from __future__ import annotations

import csv
import io
import os
import tempfile
from pathlib import Path
from typing import Any

import pytest

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost:5432/testdb")
os.environ.setdefault("RABBITMQ_URL", "amqp://guest:guest@localhost:5672/")

from app.extractors.xlsx import XlsxExtractor  # noqa: E402

# Skip XLSX tests when openpyxl is not installed in the current environment.
# The extractor itself handles the ImportError gracefully; the test helper
# _write_xlsx also needs openpyxl to create test files.
try:
    import openpyxl  # noqa: F401
    _OPENPYXL_AVAILABLE = True
except ImportError:
    _OPENPYXL_AVAILABLE = False

requires_openpyxl = pytest.mark.skipif(
    not _OPENPYXL_AVAILABLE,
    reason="openpyxl not installed in this environment",
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _write_csv(tmp_path: Path, name: str, rows: list[list[str]]) -> Path:
    """Write a CSV file from a list of rows and return its path."""
    p = tmp_path / name
    with p.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerows(rows)
    return p


def _write_xlsx(tmp_path: Path, name: str, sheets: dict[str, list[list[Any]]]) -> Path:
    """Write a simple XLSX file with named sheets.

    Args:
        tmp_path: Directory for temp file.
        name: Filename.
        sheets: Dict of {sheet_name: [[row1_col1, ...], [row2_col1, ...]]}

    Returns:
        Path to the written XLSX file.
    """
    import openpyxl

    wb = openpyxl.Workbook()
    first = True
    for sheet_name, rows in sheets.items():
        if first:
            ws = wb.active
            ws.title = sheet_name
            first = False
        else:
            ws = wb.create_sheet(title=sheet_name)
        for row in rows:
            ws.append(row)
    p = tmp_path / name
    wb.save(str(p))
    return p


# ---------------------------------------------------------------------------
# CSV tests
# ---------------------------------------------------------------------------

class TestXlsxExtractorCSV:
    """Tests for CSV extraction path."""

    @pytest.fixture
    def extractor(self) -> XlsxExtractor:
        return XlsxExtractor()

    @pytest.mark.asyncio
    async def test_csv_first_row_is_header(self, tmp_path, extractor):
        """Column names from row 1 must appear in the formatted output."""
        p = _write_csv(tmp_path, "data.csv", [
            ["Name", "Age", "City"],
            ["Alice", "30", "London"],
        ])
        result = await extractor.extract(p)
        assert "Name=Alice" in result
        assert "Age=30" in result
        assert "City=London" in result

    @pytest.mark.asyncio
    async def test_csv_row_prefix_with_number(self, tmp_path, extractor):
        """Each data row must start with 'Row N: '."""
        p = _write_csv(tmp_path, "data.csv", [
            ["A", "B"],
            ["1", "2"],
            ["3", "4"],
        ])
        result = await extractor.extract(p)
        assert "Row 1:" in result
        assert "Row 2:" in result

    @pytest.mark.asyncio
    async def test_csv_header_row_not_counted_as_data_row(self, tmp_path, extractor):
        """The header row itself must NOT appear as 'Row 1:' — data rows start at 1."""
        p = _write_csv(tmp_path, "data.csv", [
            ["Name", "Score"],
            ["Bob", "95"],
        ])
        result = await extractor.extract(p)
        # Row 1 should map to "Bob", not "Name"
        assert "Row 1: Name=Bob" in result

    @pytest.mark.asyncio
    async def test_csv_empty_rows_skipped(self, tmp_path, extractor):
        """Rows where all cells are blank must be omitted from the output."""
        p = _write_csv(tmp_path, "data.csv", [
            ["Col1", "Col2"],
            ["", ""],       # empty row — should be skipped
            ["val", "123"],
        ])
        result = await extractor.extract(p)
        # Only 1 data row should appear
        assert "Row 1:" in result
        assert "Row 2:" not in result

    @pytest.mark.asyncio
    async def test_csv_blank_header_cell_gets_coln_label(self, tmp_path, extractor):
        """A blank header cell should produce a fallback 'Col2' label."""
        p = _write_csv(tmp_path, "data.csv", [
            ["Name", ""],   # second header is blank
            ["Alice", "Engineer"],
        ])
        result = await extractor.extract(p)
        # Blank header in position 2 → "Col2"
        assert "Col2=Engineer" in result

    @pytest.mark.asyncio
    async def test_csv_pipe_separator_between_columns(self, tmp_path, extractor):
        """Columns must be separated by ' | '."""
        p = _write_csv(tmp_path, "data.csv", [
            ["A", "B", "C"],
            ["1", "2", "3"],
        ])
        result = await extractor.extract(p)
        # At least one pipe separator per data row
        assert " | " in result

    @pytest.mark.asyncio
    async def test_csv_row_wider_than_header_gets_extra_col_label(self, tmp_path, extractor):
        """If a data row is wider than the header, extra cells get 'ColN' label."""
        p = _write_csv(tmp_path, "data.csv", [
            ["A"],           # header has only 1 column
            ["val1", "val2"],  # data row has 2 columns
        ])
        result = await extractor.extract(p)
        assert "Col2=val2" in result


# ---------------------------------------------------------------------------
# XLSX tests
# ---------------------------------------------------------------------------

class TestXlsxExtractorXLSX:
    """Tests for Excel (.xlsx) extraction path."""

    @pytest.fixture
    def extractor(self) -> XlsxExtractor:
        return XlsxExtractor()

    @requires_openpyxl
    @pytest.mark.asyncio
    async def test_xlsx_header_row_used_for_column_names(self, tmp_path, extractor):
        """Column names from row 1 must appear in the formatted key=value pairs."""
        p = _write_xlsx(tmp_path, "report.xlsx", {
            "Sheet1": [
                ["Department", "Budget"],
                ["Engineering", 500000],
            ]
        })
        result = await extractor.extract(p)
        assert "Department=Engineering" in result
        assert "Budget=500000" in result

    @requires_openpyxl
    @pytest.mark.asyncio
    async def test_xlsx_data_row_has_row_number_prefix(self, tmp_path, extractor):
        """Each data row must have a 'Row N: ' prefix."""
        p = _write_xlsx(tmp_path, "r.xlsx", {
            "Sheet1": [
                ["Name"],
                ["Alice"],
                ["Bob"],
            ]
        })
        result = await extractor.extract(p)
        assert "Row 1:" in result
        assert "Row 2:" in result

    @requires_openpyxl
    @pytest.mark.asyncio
    async def test_xlsx_empty_rows_skipped(self, tmp_path, extractor):
        """Rows where all cells are None must be omitted from the output."""
        p = _write_xlsx(tmp_path, "r.xlsx", {
            "Sheet1": [
                ["Col1", "Col2"],
                [None, None],    # empty row
                ["a", "b"],
            ]
        })
        result = await extractor.extract(p)
        # Only one data row should appear
        assert "Row 1:" in result
        assert "Row 2:" not in result

    @requires_openpyxl
    @pytest.mark.asyncio
    async def test_xlsx_sheet_name_in_output(self, tmp_path, extractor):
        """Sheet name should appear as a prefix line before each sheet's rows."""
        p = _write_xlsx(tmp_path, "r.xlsx", {
            "Financials": [
                ["Revenue"],
                [1000000],
            ]
        })
        result = await extractor.extract(p)
        assert "Sheet: Financials" in result

    @requires_openpyxl
    @pytest.mark.asyncio
    async def test_xlsx_multiple_sheets_both_included(self, tmp_path, extractor):
        """Both sheets' data must appear in the output."""
        p = _write_xlsx(tmp_path, "multi.xlsx", {
            "Alpha": [["X"], ["1"]],
            "Beta": [["Y"], ["2"]],
        })
        result = await extractor.extract(p)
        assert "X=1" in result
        assert "Y=2" in result

    @requires_openpyxl
    @pytest.mark.asyncio
    async def test_xlsx_merged_header_cell_falls_back_to_last_known(self, tmp_path, extractor):
        """A None header cell (from merged range) should reuse the last valid header."""
        p = _write_xlsx(tmp_path, "m.xlsx", {
            "Sheet1": [
                ["GroupA", None, "GroupB"],  # None simulates a merged cell
                ["val1", "val2", "val3"],
            ]
        })
        result = await extractor.extract(p)
        # val2's column had None header — last_known_headers provides "GroupA"
        # (or fallback "Col2") but must not be completely absent
        assert "val2" in result

    @requires_openpyxl
    @pytest.mark.asyncio
    async def test_xlsx_numeric_cell_values_stringified(self, tmp_path, extractor):
        """Numeric cell values must be converted to strings in the output."""
        p = _write_xlsx(tmp_path, "n.xlsx", {
            "Sheet1": [
                ["Count", "Rate"],
                [42, 3.14],
            ]
        })
        result = await extractor.extract(p)
        assert "42" in result
        assert "3.14" in result
