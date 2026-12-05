"""Tests for the table reading settings of the evidence block (answer/evidence.py docstring):
strict filling, rows of other editions, one-size products. All tables and codes are invented."""

from __future__ import annotations


import pytest

from sfs_assistant.answer.evidence import (
    FILLED_MARK,
    RegistryEntry,
    build_evidence,
    find_evidence,
    render_evidence,
    strict_fill_columns,
)
from sfs_assistant.answer.schema import ContextDocument, ContextPage
from sfs_assistant.config import AnswerSettings, load_settings

CODE_HEADERS = ["product code", "codice prodotto"]
NUMBER_HEADERS = ["material no", "mat. no"]
FILL_HEADERS = ["PU", "Q.tà"]

CLEAN = """\
| Product code | L mm | TL mm | PU | Material no. |
|---|---|---|---|---|
| QX-3,3×40 | 40 | 30 | 400 | 8800011 |
| QX-3,3×60 | 60 |  |  | 8800012 |
"""

# Thread length and pack unit merged into one parsed column; the second row's lone value is ambiguous.
MERGED = """\
| Product code | L mm TL | mm PU | Material no. |
|---|---|---|---|
| QM-5,5×40 | 40 | 33 600 | 8800021 |
| QM-5,5×60 | 60 | 44 | 8800022 |
| QM-5,5×80 | 80 |  | 8800023 |
"""

# The header slid one column: the pack unit values stand under 'Material', the numbers under 'PU no.'.
SHIFTED = """\
| Product code | L mm TL mm | Material | PU no. |
|---|---|---|---|
| QS-2,2×50 | 50 35 | 700 | 8800031 |
| QS-2,2×70 | 70 |  | 8800032 |
"""

CATALOGUE = """\
| Product code | PU | Material no. | Sleeve |
|---|---|---|---|
| QX-3,3×60 | 900 | 7700012 | s1 |
| QX-3,3×60 | 900 | 7700012 | s2 |
| QX-3,3×60 | 900 | 7700012 | s3 |
"""

SINGLE = """\
| Product code | L mm | PU | Material no. |
|---|---|---|---|
| QO-1,1×25 | 25 | 300 | 8800041 |
"""


def doc(doc_id: int, text: str, page: int = 2, doc_type: str = "product_sheet") -> ContextDocument:
    return ContextDocument(doc_id=doc_id, title=f"Doc {doc_id}", doc_type=doc_type, pages=[ContextPage(page=page, text=text)])


def find(documents: list[ContextDocument], products: list, strict: bool):
    return find_evidence(
        documents,
        numbers=[],
        products=products,
        code_headers=CODE_HEADERS,
        number_headers=NUMBER_HEADERS,
        fill_headers=FILL_HEADERS,
        max_rows=6,
        strict_fill=strict,
    )


def entry(key: str, size: str, number: str, display: str, doc_id: int = 1) -> RegistryEntry:
    return RegistryEntry(key, size, number, display, doc_id=doc_id, page=2, citation=f"Sheet {key} | EN | V1, p. 2")


# ---------------------------------------------------------------- strict filling


def test_strict_fill_keeps_filling_a_clean_column() -> None:
    off = find([doc(1, CLEAN)], [("QX3.3", "60", "QX-3,3×60")], strict=False)
    on = find([doc(1, CLEAN)], [("QX3.3", "60", "QX-3,3×60")], strict=True)
    assert off[0].cells == on[0].cells
    assert on[0].cells[3] == f"400 {FILLED_MARK}"
    assert on[0].unfilled == ()


def test_default_fills_a_merged_column_with_the_wrong_value() -> None:
    # Today's behaviour, kept by the default: the lone thread length above is copied as a pack unit.
    rows = find([doc(1, MERGED)], [("QM5.5", "80", "QM-5,5×80")], strict=False)
    assert rows[0].cells[2] == f"44 {FILLED_MARK}"
    assert render_evidence(rows, ["D1"]).count("Table check") == 0


def test_strict_fill_leaves_a_merged_column_empty_and_says_why() -> None:
    rows = find([doc(1, MERGED)], [("QM5.5", "80", "QM-5,5×80")], strict=True)
    assert rows[0].cells[2] == ""
    assert rows[0].unfilled == (("mm PU", "merged"),)
    block = render_evidence(rows, ["D1"])
    assert "Table check: column 'mm PU'" in block
    assert "merged" in block


def test_strict_fill_flags_a_shifted_header_over_article_numbers() -> None:
    # No header cell names the number column, so only the strict reading treats it as a product table.
    assert find([doc(1, SHIFTED)], [("QS2.2", "70", "QS-2,2×70")], strict=False)[0].unfilled == ()
    rows = find([doc(1, SHIFTED)], [("QS2.2", "70", "QS-2,2×70")], strict=True)
    assert rows[0].unfilled == (("Material", "slid"), ("PU no.", "numbers"))
    assert rows[0].cells[2] == f"700 {FILLED_MARK}"
    assert "| pack unit (parsed header: 'Material') |" in render_evidence(rows, ["D1"])
    block = render_evidence(rows, ["D1"])
    assert "parsed header is shifted" in block
    assert "| article number (parsed header: 'PU no.') |" in block


def test_strict_fill_columns_direct() -> None:
    header = ["Product code", "PU", "PU pcs", "Material no."]
    body = [["QX-3,3×40", "10", "20", "8800011"], ["QX-3,3×60", "", "", "8800012"]]
    safe, unsafe = strict_fill_columns(header, body, FILL_HEADERS)
    assert safe == {1}
    assert unsafe == {2: "merged"}


# ---------------------------------------------------------------- rows of other editions


def build(documents, products, registry, **kwargs):
    return build_evidence(
        documents,
        question="q",
        numbers=[],
        products=products,
        registry=registry,
        code_headers=CODE_HEADERS,
        number_headers=NUMBER_HEADERS,
        fill_headers=FILL_HEADERS,
        max_rows=6,
        **kwargs,
    )


def test_conflict_rows_all_shows_every_row() -> None:
    # The behaviour before 5 December 2026 (answer.evidence_conflict_rows=all).
    registry = {("QX3.3", "60"): entry("QX3.3", "60", "8800012", "QX-3,3×60")}
    documents = [doc(2, CATALOGUE, page=9, doc_type="catalogue"), doc(1, CLEAN)]
    evidence = build(documents, [("QX3.3", "60", "QX-3,3×60")], registry, conflict_rows="all")
    assert sum(1 for row in evidence.rows if row.doc_index == 0) == 3
    assert "another edition" not in render_evidence(evidence.rows, ["D1", "D2"], evidence.notes)


def test_conflict_rows_one_per_doc_keeps_one_row_and_names_the_edition() -> None:
    registry = {("QX3.3", "60"): entry("QX3.3", "60", "8800012", "QX-3,3×60")}
    documents = [doc(2, CATALOGUE, page=9, doc_type="catalogue"), doc(1, CLEAN)]
    evidence = build(documents, [("QX3.3", "60", "QX-3,3×60")], registry, conflict_rows="one_per_doc")
    assert [row.doc_index for row in evidence.rows] == [1, 0]  # registry document first, one catalogue row
    block = render_evidence(evidence.rows, ["D1", "D2"], evidence.notes)
    assert "7700012 in D1" in block
    assert "another edition" in block and "(D2, page 2)" in block


def test_conflict_rows_rejects_an_unknown_value() -> None:
    with pytest.raises(ValueError):
        build([doc(1, CLEAN)], [], {}, conflict_rows="some")


# ---------------------------------------------------------------- one-size products


def test_single_size_product_is_read_as_sized_only_when_on() -> None:
    registry = {("QO1.1", "25"): entry("QO1.1", "25", "8800041", "QO-1,1×25")}
    products = [("QO1.1", None, "QO-1,1")]
    assert build([doc(1, SINGLE)], products, registry).rows == []
    evidence = build([doc(1, SINGLE)], products, registry, single_size=True)
    assert [row.cells[0] for row in evidence.rows] == ["QO-1,1×25"]
    assert "8800041" in render_evidence(evidence.rows, ["D1"], evidence.notes)


def test_product_with_several_sizes_stays_unsized() -> None:
    registry = {
        ("QX3.3", "40"): entry("QX3.3", "40", "8800011", "QX-3,3×40"),
        ("QX3.3", "60"): entry("QX3.3", "60", "8800012", "QX-3,3×60"),
    }
    evidence = build([doc(1, CLEAN)], [("QX3.3", None, "QX-3,3")], registry, single_size=True)
    assert evidence.rows == []


# ---------------------------------------------------------------- settings


def test_settings_defaults_and_switchable_with_flags() -> None:
    settings = load_settings(load_env_file=False)
    assert settings.answer.evidence_fill_strict is False
    assert settings.answer.evidence_conflict_rows == "one_per_doc"  # the default since 5 December 2026
    assert settings.answer.single_size_as_sized is False
    assert AnswerSettings.model_fields["evidence_conflict_rows"].default == "one_per_doc"  # Python agrees with YAML
    old = settings.with_overrides("answer.evidence_conflict_rows=all")
    assert old.answer.evidence_conflict_rows == "all"
    on = settings.with_overrides(
        "answer.evidence_fill_strict=true,answer.evidence_conflict_rows=one_per_doc,answer.single_size_as_sized=true"
    )
    assert on.answer.evidence_fill_strict is True
    assert on.answer.evidence_conflict_rows == "one_per_doc"
    assert on.answer.single_size_as_sized is True


def test_slid_header_is_not_assumed_when_the_left_column_holds_two_values() -> None:
    table = SHIFTED.replace("| 700 |", "| 700 9 |")
    rows = find([doc(1, table)], [("QS2.2", "70", "QS-2,2×70")], strict=True)
    assert rows[0].unfilled == (("PU no.", "numbers"),)
    assert rows[0].cells[2] == ""
