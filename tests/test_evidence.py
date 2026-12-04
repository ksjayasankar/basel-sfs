"""Tests for the evidence rows found in code (answer/evidence.py). All tables are invented."""

from __future__ import annotations

from sfs_assistant.answer.evidence import (
    FILLED_MARK,
    code_keys,
    find_evidence,
    markdown_tables,
    render_evidence,
)
from sfs_assistant.answer.schema import ContextDocument, ContextPage

CODE_HEADERS = ["product code", "codice prodotto"]
NUMBER_HEADERS = ["material no", "mat. no"]
FILL_HEADERS = ["PU", "Q.tà"]

PRODUCT_TABLE = """\
## Range

| Product code | L mm | TL mm | PU | Material no. |
|---|---|---|---|---|
| ZQ-7,2×40 | 40 | 30 | 400 | 9900011 |
| ZQ-7,2×60 | 60 |  |  | 9900012 |
| ZQ-7,2×80* | 80 |  | 200 | 9900013 |
| ZQ-7,2×100 | 100 |  |  | 9900014 |

* invented footnote
"""

PLAIN_TABLE = """\
| Sleeve | Length | Count |
|---|---|---|
| alpha | 10 | 5 |
| beta | 20 |  |
| 9900099 | 30 |  |
"""


def doc(doc_id: int, text: str, page: int = 2) -> ContextDocument:
    return ContextDocument(doc_id=doc_id, title=f"Doc {doc_id}", doc_type="product_sheet", pages=[ContextPage(page=page, text=text)])


def find(documents: list[ContextDocument], numbers: list[str] = [], products: list = [], max_rows: int = 6):  # noqa: B006
    return find_evidence(
        documents,
        numbers=numbers,
        products=products,
        code_headers=CODE_HEADERS,
        number_headers=NUMBER_HEADERS,
        fill_headers=FILL_HEADERS,
        max_rows=max_rows,
    )


def test_markdown_tables_skip_separator_line() -> None:
    tables = markdown_tables(PRODUCT_TABLE)
    assert len(tables) == 1
    header, body = tables[0]
    assert header == ["Product code", "L mm", "TL mm", "PU", "Material no."]
    assert body[0][0] == "ZQ-7,2×40" and len(body) == 4


def test_number_matches_a_whole_cell_only() -> None:
    rows = find([doc(1, PRODUCT_TABLE)], numbers=["9900013"])
    assert [row.cells[0] for row in rows] == ["ZQ-7,2×80*"]
    assert rows[0].header[-1] == "Material no." and rows[0].page == 2
    # Part of a cell is not a match.
    assert find([doc(1, PRODUCT_TABLE)], numbers=["990001"]) == []


def test_code_and_size_match_after_normalising() -> None:
    # Spelled differently in the question; the footnote mark on the page is ignored.
    rows = find([doc(1, PRODUCT_TABLE)], products=[("ZQ7.2", "80", "ZQ-7.2x80")])
    assert [row.cells[-1] for row in rows] == ["9900013"]
    # The registry key with the size finds the row even when the spelling would not.
    rows = find([doc(1, PRODUCT_TABLE)], products=[("ZQ7.2", "60", "zq 7,2 / 60")])
    assert [row.cells[-1] for row in rows] == ["9900012"]


def test_product_without_size_names_no_row() -> None:
    assert find([doc(1, PRODUCT_TABLE)], products=[("ZQ7.2", None, "ZQ-7,2")]) == []


def test_generation_letter_after_the_size() -> None:
    table = "| Product code | PU | Material no. |\n|---|---|---|\n| YV40×120n | 50 | 9900201 |\n| YV40×150n |  | 9900202 |\n"
    assert code_keys([("YV40N", "150", "YV40-150")]) >= {"YV40X150N"}
    rows = find([doc(1, table)], products=[("YV40N", "150", "YV40-150")])
    assert rows[0].cells == ("YV40×150n", f"50 {FILLED_MARK}", "9900202")


def test_empty_pack_unit_cell_filled_from_above_with_mark() -> None:
    rows = find([doc(1, PRODUCT_TABLE)], numbers=["9900014"])
    # PU is filled from the nearest filled cell above (200, not 400); the empty TL cell stays empty.
    assert rows[0].cells == ("ZQ-7,2×100", "100", "", f"200 {FILLED_MARK}", "9900014")
    rows = find([doc(1, PRODUCT_TABLE)], numbers=["9900012"])
    assert rows[0].cells[3] == f"400 {FILLED_MARK}"


def test_table_without_product_headers_is_not_filled() -> None:
    rows = find([doc(1, PLAIN_TABLE)], numbers=["9900099"])
    assert rows[0].cells == ("9900099", "30", "")


def test_rows_from_several_documents_in_context_order_and_limit() -> None:
    documents = [doc(1, PLAIN_TABLE, page=5), doc(2, PRODUCT_TABLE), doc(3, PRODUCT_TABLE, page=7)]
    rows = find(documents, numbers=["9900011", "9900099"])
    assert [(row.doc_index, row.page) for row in rows] == [(0, 5), (1, 2), (2, 7)]
    assert len(find(documents, numbers=["9900011", "9900099"], max_rows=2)) == 2


def test_no_match_gives_no_block() -> None:
    rows = find([doc(1, PRODUCT_TABLE)], numbers=["1234567"], products=[("ZQ7.2", "999", "ZQ-7,2×999")])
    assert rows == []
    assert render_evidence(rows, ["D1"]) == ""


def test_render_evidence_names_document_page_header_and_row() -> None:
    rows = find([doc(1, PLAIN_TABLE), doc(2, PRODUCT_TABLE)], numbers=["9900014"])
    block = render_evidence(rows, ["D1", "D2"])
    assert block.splitlines() == [
        "<evidence>",
        '<row doc="D2" page="2">',
        "| Product code | L mm | TL mm | PU | Material no. |",
        f"| ZQ-7,2×100 | 100 |  | 200 {FILLED_MARK} | 9900014 |",
        "</row>",
        "</evidence>",
    ]
