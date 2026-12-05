"""Tests for the evidence rows found in code (answer/evidence.py). All tables are invented."""

from __future__ import annotations

import pytest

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


# ---------------------------------------------------------------- registry lines (invented data)

from sfs_assistant.answer.evidence import (  # noqa: E402
    RegistryEntry,
    build_evidence,
    registry_entries,
    sizes_apart,
)

SHEET = PRODUCT_TABLE  # ZQ-7,2 product sheet: ×80 has 9900013
OLD_CATALOGUE = """\
| Bezeichnung | L | VPE | Art.-Nr. | Edelstahl | Art.-Nr. |
|---|---|---|---|---|---|
| ZQ-7,2×80 | 80 | 250 | 8800013 | ZQ-S-7,2×80 | 8800099 |
"""
REGISTRY = {
    ("ZQ7.2", "80"): RegistryEntry("ZQ7.2", "80", "9900013", "ZQ-7,2×80", doc_id=1, page=2, citation="Sheet ZQ | EN | V1, p. 2"),
    ("ZQ7.2", "100"): RegistryEntry("ZQ7.2", "100", "9900014", "ZQ-7,2×100", doc_id=1, page=2, citation="Sheet ZQ | EN | V1, p. 2"),
}


def evidence(documents, question, numbers=(), products=(), registry=REGISTRY):  # noqa: ANN001, ANN201
    return build_evidence(
        documents, question=question, numbers=list(numbers), products=list(products), registry=registry,
        code_headers=CODE_HEADERS, number_headers=NUMBER_HEADERS, fill_headers=FILL_HEADERS, max_rows=6,
    )


def lines(ev, documents) -> list[str]:  # noqa: ANN001
    return render_evidence(ev.rows, [f"D{i + 1}" for i in range(len(documents))], ev.notes, [d.title for d in documents]).splitlines()


def test_size_given_apart_counts_when_it_is_a_registered_size() -> None:
    products = [("ZQ7.2", None, "ZQ-7,2")]
    assert sizes_apart("Wie lang ist die ZQ-7,2 und welche Nummer hat die 80 mm?", products, REGISTRY) == [("ZQ7.2", "80", "")]
    # Not a registered size, a quantity with another unit, or two candidate sizes: nothing.
    assert sizes_apart("ZQ-7,2 for 120 mm insulation?", products, REGISTRY) == []
    assert sizes_apart("ZQ-7,2, 80 Stück?", products, REGISTRY) == []
    assert sizes_apart("ZQ-7,2 in 80 or 100 mm?", products, REGISTRY) == []
    # The digits of the product name itself are not a size.
    assert sizes_apart("ZQ-7,2?", [("ZQ7.2", None, "ZQ-7,2")], {("ZQ7.2", "7.2"): REGISTRY[("ZQ7.2", "80")]}) == []


def test_size_apart_finds_only_that_row() -> None:
    documents = [doc(1, SHEET)]
    ev = evidence(documents, "Welche Nummer hat die ZQ-7,2 mit 80 mm?", products=[("ZQ7.2", None, "ZQ-7,2")])
    assert [row.cells[-1] for row in ev.rows] == ["9900013"]


def test_registry_line_and_conflict_line_with_registry_document_first() -> None:
    documents = [doc(7, OLD_CATALOGUE, page=40), doc(1, SHEET)]
    ev = evidence(documents, "Nummer der ZQ-7,2×80?", products=[("ZQ7.2", "80", "ZQ-7,2×80")])
    out = lines(ev, documents)
    assert out[1] == "Registry: ZQ-7,2×80 has the article number 9900013 (D2, page 2)."
    # Only the number right after the code counts; the stainless number in the same row does not.
    assert out[2] == "Different article number for ZQ-7,2×80 in other documents: 8800013 in D1 (Doc 7)."
    assert [row.doc_index for row in ev.rows] == [1, 0]  # the registry's document first


def test_registry_page_not_in_the_context_is_named_by_citation() -> None:
    documents = [doc(7, OLD_CATALOGUE, page=40)]
    ev = evidence(documents, "8800013?", numbers=["9900013"])
    out = lines(ev, documents)
    assert out[1] == "Registry: ZQ-7,2×80 has the article number 9900013 (Sheet ZQ | EN | V1, p. 2, not in the context)."
    # The registry's code also finds the other edition's row, so the conflict is named.
    assert "8800013 in D1" in out[2]


def test_no_registry_entry_gives_rows_only() -> None:
    documents = [doc(1, SHEET)]
    ev = evidence(documents, "ZQ-7,2×60?", products=[("ZQ7.2", "60", "ZQ-7,2×60")])
    assert ev.notes == [] and [row.cells[-1] for row in ev.rows] == ["9900012"]
    assert not any(line.startswith("Registry:") for line in lines(ev, documents))


class _FakeIndex:
    """Stands in for store.Index: two numbers for one code, from a product sheet and a catalogue."""

    def __init__(self) -> None:
        from types import SimpleNamespace as NS

        self.pages = [NS(doc_id=1, page=2, language="en"), NS(doc_id=7, page=40, language="de")]
        self.docs = {1: NS(title="Sheet ZQ", languages=("en",), version="V1", doc_type="product_sheet"),
                     7: NS(title="Katalog", languages=("de",), version=None, doc_type="catalogue")}
        self._numbers = {"9900013": [NS(product_key="ZQ7.2", variant="80", display="ZQ-7,2×80", row=0)],
                         "8800013": [NS(product_key="ZQ7.2", variant="80", display="ZQ-7,2×80", row=1)]}
        self.article_numbers = frozenset(self._numbers)

    def number_info(self, number: str) -> list:
        return list(self._numbers.get(number, []))


def test_registry_entries_prefer_the_first_document_type() -> None:
    entries = registry_entries(_FakeIndex(), ["product_sheet", "catalogue"])
    assert entries[("ZQ7.2", "80")].number == "9900013"
    assert entries[("ZQ7.2", "80")].citation == "Sheet ZQ | EN | V1, p. 2"
    # With the order reversed the catalogue wins; the registry order decides, not the code.
    assert registry_entries(_FakeIndex(), ["catalogue", "product_sheet"])[("ZQ7.2", "80")].number == "8800013"


# ---------------------------------------------------------------- unknown-code lines (invented data)

from dataclasses import dataclass  # noqa: E402

from sfs_assistant.answer.evidence import UNKNOWN_CODE_LIMIT, UnknownCodes  # noqa: E402
from sfs_assistant.answer.generate import evidence_for  # noqa: E402
from sfs_assistant.answer.prompt import build_messages  # noqa: E402
from sfs_assistant.config import load_settings  # noqa: E402

UNKNOWN_LINE = (
    "Code check: XK-40 from the question is not a product code in the registry and appears on no page of the documents."
)


def with_unknown(documents, question, unknown_codes, products=(), max_rows=6):  # noqa: ANN001, ANN201
    return build_evidence(
        documents, question=question, numbers=[], products=list(products), registry=REGISTRY,
        code_headers=CODE_HEADERS, number_headers=NUMBER_HEADERS, fill_headers=FILL_HEADERS, max_rows=max_rows,
        unknown_codes=unknown_codes,
    )


def test_unknown_code_line_alone() -> None:
    documents = [doc(1, SHEET)]
    ev = with_unknown(documents, "Wie lang ist XK-40?", ["XK-40"])
    assert ev.notes == [UnknownCodes(("XK-40",), ())] and ev.rows == []
    assert lines(ev, documents) == ["<evidence>", UNKNOWN_LINE, "</evidence>"]


def test_unknown_code_line_names_the_known_products_and_comes_first() -> None:
    documents = [doc(1, SHEET)]
    ev = with_unknown(documents, "XK-40 oder ZQ-7,2×80?", ["XK-40"], products=[("ZQ7.2", "80", "ZQ-7,2×80")])
    rendered = lines(ev, documents)
    assert rendered[1:3] == [UNKNOWN_LINE, "Code check: the question also names ZQ-7,2×80, which the registry knows."]
    assert rendered[3].startswith("Registry: ZQ-7,2×80 has the article number 9900013")
    assert any("9900013" in line and line.startswith("|") for line in rendered)


def test_unknown_code_lines_are_capped_and_kept_without_rows() -> None:
    codes = ["XK-40", "WV-77", "XK-40", "QW-5", "VX-9"]
    ev = with_unknown([doc(1, SHEET)], "?", codes, max_rows=0)
    assert ev.notes == [UnknownCodes(("XK-40", "WV-77", "QW-5")[:UNKNOWN_CODE_LIMIT], ())]


@dataclass
class _Page:
    full_text: str


class _CodeIndex:
    pages = [_Page("Zubehör: WV 3")]
    product_keys = frozenset({"ZQ7.2"})


QUESTION_WITH_UNKNOWN = "Welche Länge hat XK-40 im Vergleich zu ZQ-7,2×80?"
PRODUCTS = [("ZQ7.2", "80", "ZQ-7,2×80")]


def _user_message(settings, index) -> str:  # noqa: ANN001
    documents = [doc(1, SHEET)]
    ev = evidence_for(QUESTION_WITH_UNKNOWN, documents, settings, products=PRODUCTS, registry=REGISTRY, index=index)
    messages, _ = build_messages(QUESTION_WITH_UNKNOWN, "de", documents, handoffs=[], domain_notes="", evidence=ev)
    return messages[1]["content"]


def test_setting_off_leaves_the_user_message_unchanged() -> None:
    settings = load_settings(load_env_file=False)
    assert settings.answer.unknown_code_note is False  # the default
    off = _user_message(settings, _CodeIndex())
    assert off == _user_message(settings, None)
    assert "Code check" not in off


def test_setting_on_adds_the_line_to_the_user_message() -> None:
    settings = load_settings(load_env_file=False).with_overrides("answer.unknown_code_note=true")
    on = _user_message(settings, _CodeIndex())
    assert UNKNOWN_LINE in on
    assert "Code check: the question also names ZQ-7,2×80, which the registry knows." in on
    assert on.replace(UNKNOWN_LINE + "\n", "").replace(
        "Code check: the question also names ZQ-7,2×80, which the registry knows.\n", ""
    ) == _user_message(load_settings(load_env_file=False), None)


# ---------------------------------------------------------------- several sizes given apart (answer.sizes_apart_max)

REGISTRY_FOUR = {
    **REGISTRY,
    ("ZQ7.2", "40"): RegistryEntry("ZQ7.2", "40", "9900011", "ZQ-7,2×40", doc_id=1, page=2, citation="Sheet ZQ | EN | V1, p. 2"),
    ("ZQ7.2", "60"): RegistryEntry("ZQ7.2", "60", "9900012", "ZQ-7,2×60", doc_id=1, page=2, citation="Sheet ZQ | EN | V1, p. 2"),
}
ZQ = [("ZQ7.2", None, "ZQ-7,2")]


def test_sizes_apart_default_is_one_size() -> None:
    settings = load_settings(load_env_file=False)
    assert settings.answer.sizes_apart_max == 3  # the shipped default since 5 December 2026
    assert settings.with_overrides("answer.sizes_apart_max=1").answer.sizes_apart_max == 1
    # The function's own default stays one size: a caller that passes nothing gets the behaviour of before.
    assert sizes_apart("ZQ-7,2 in 80 or 100 mm?", ZQ, REGISTRY) == []
    assert sizes_apart("ZQ-7,2 in 80 or 100 mm?", ZQ, REGISTRY, max_sizes=1) == []


def test_sizes_apart_two_sizes_in_question_order() -> None:
    assert sizes_apart("ZQ-7,2 in the sizes 100 and 80?", ZQ, REGISTRY, max_sizes=2) == [
        ("ZQ7.2", "100", ""),
        ("ZQ7.2", "80", ""),
    ]
    # One size still works with the higher limit.
    assert sizes_apart("ZQ-7,2 with 80 mm?", ZQ, REGISTRY, max_sizes=3) == [("ZQ7.2", "80", "")]


def test_sizes_apart_more_sizes_than_the_limit_gives_none() -> None:
    question = "ZQ-7,2 in 40, 80 and 100 mm?"
    assert sizes_apart(question, ZQ, REGISTRY_FOUR, max_sizes=2) == []
    assert [size for _, size, _ in sizes_apart(question, ZQ, REGISTRY_FOUR, max_sizes=3)] == ["40", "80", "100"]


def test_sizes_apart_same_size_twice_counts_once() -> None:
    assert sizes_apart("ZQ-7,2 80 mm, really 80 mm and 100?", ZQ, REGISTRY, max_sizes=2) == [
        ("ZQ7.2", "80", ""),
        ("ZQ7.2", "100", ""),
    ]
    assert sizes_apart("ZQ-7,2 80 mm or 80?", ZQ, REGISTRY, max_sizes=2) == [("ZQ7.2", "80", "")]


def test_sizes_apart_other_units_and_unregistered_sizes_do_not_count() -> None:
    # '100 Stück' is a count, '120' is not registered: only 80 is left.
    assert sizes_apart("ZQ-7,2 in 80 and 120 mm, 100 Stück?", ZQ, REGISTRY, max_sizes=2) == [("ZQ7.2", "80", "")]
    assert sizes_apart("ZQ-7,2 in 80 cm and 100 kg?", ZQ, REGISTRY, max_sizes=2) == []


def test_sizes_apart_digits_of_the_name_do_not_count() -> None:
    registry = {**REGISTRY, ("ZQ7.2", "7.2"): REGISTRY[("ZQ7.2", "80")]}
    assert sizes_apart("ZQ-7,2 in 80 and 100?", ZQ, registry, max_sizes=3) == [("ZQ7.2", "80", ""), ("ZQ7.2", "100", "")]


def test_sizes_apart_limit_must_be_positive() -> None:
    with pytest.raises(ValueError):
        sizes_apart("ZQ-7,2 in 80?", ZQ, REGISTRY, max_sizes=0)


def test_two_sizes_apart_give_both_registry_lines_and_rows() -> None:
    documents = [doc(1, SHEET)]
    question = "Which article numbers have the ZQ-7,2 in the sizes 100 and 80?"
    off = evidence(documents, question, products=ZQ)
    assert off.notes == [] and off.rows == []  # the default: two sizes are ambiguous
    ev = build_evidence(
        documents, question=question, numbers=[], products=ZQ, registry=REGISTRY,
        code_headers=CODE_HEADERS, number_headers=NUMBER_HEADERS, fill_headers=FILL_HEADERS, max_rows=6,
        sizes_apart_max=2,
    )
    out = lines(ev, documents)
    # One registry line per size, in question order; each table row once, in table order.
    assert out[1] == "Registry: ZQ-7,2×100 has the article number 9900014 (D1, page 2)."
    assert out[2] == "Registry: ZQ-7,2×80 has the article number 9900013 (D1, page 2)."
    assert [row.cells[-1] for row in ev.rows] == ["9900013", "9900014"]


def test_sizes_apart_max_setting_reaches_the_evidence() -> None:
    documents = [doc(1, SHEET)]
    question = "ZQ-7,2 in 80 and 100 mm?"
    settings = load_settings(load_env_file=False)
    one = settings.with_overrides("answer.sizes_apart_max=1")
    assert evidence_for(question, documents, one, products=ZQ, registry=REGISTRY).rows == []
    on = settings.with_overrides("answer.sizes_apart_max=2")
    assert [row.cells[-1] for row in evidence_for(question, documents, on, products=ZQ, registry=REGISTRY).rows] == [
        "9900013",
        "9900014",
    ]
