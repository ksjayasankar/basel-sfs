"""Registry (PRD 7.4) on small synthetic documents. Codes and names are invented."""

from __future__ import annotations

from sfs_assistant.config import Alias, RegistryBuildSettings, SourcesConfig
from sfs_assistant.ingest.registry import (
    PageRef,
    Registry,
    RegistryDoc,
    RegistryPage,
    build_registry,
    iter_blocks,
)

SOURCES = SourcesConfig.model_validate(
    {
        "doc_types": ["product_sheet", "catalogue", "dop", "other"],
        "registry": {
            "filename_patterns": {
                "product_sheet": [r"^(?:.*[ _])?(?P<code>[A-Za-z][^ _]*)_Sheet_"],
                "dop": [r"^(?P<code>[A-Za-z][^ _]*)_DoP\.pdf$"],
            }
        },
        "systems": [{"name": "zetafix", "kind": "system"}],
    }
)
SETTINGS = RegistryBuildSettings(
    article_number_doc_types=["product_sheet", "catalogue"],
    new_product_doc_types=["product_sheet"],
    code_cell_max_chars=40,
    code_cell_max_words=5,
    product_table_code_headers=["product code"],
    product_table_number_headers=["mat. no", "material no"],
    name_min_letters=3,
    date_years=(1900, 2100),
    new_product_min_sizes=2,
    doc_link_max_products=3,
)


def doc(sha: str, file_name: str, doc_type: str, pages: list[str], label_products: tuple[str, ...] = ()) -> RegistryDoc:
    return RegistryDoc(
        sha256=sha,
        file_name=file_name,
        doc_type=doc_type,
        label_products=label_products,
        pages=tuple(RegistryPage(PageRef(sha, i, 1), text) for i, text in enumerate(pages, start=1)),
    )


RANGE_TABLE = """## Product Range

| Product code | L mm | PU | Material no. |
|---|---|---|---|
| AB-6,1×35 | 35 | 1000 | 2154925 |
| AB-6,1×50 | 50 |  | 2154926 |
| AB-6,1×300 | 300 |  | 2156413 |
"""

GENERATION_TABLE = """| Product code | L mm | PU | Material no. |
|---|---|---|---|
| CD-20×40n | 40 | 2000 | 1814779 |
| CD-20×70n | 70 |  | 1814780 |
"""

TOOLS_TABLE = """| Product code | Description | Head drive | L mm | Mat. No. |
|---|---|---|---|---|
| T9-32-M6 | Insert bit with T9 drive, holds CD-20n | T9 | 32 | 1822294 |
| QQ-300 QQ-750 | Drive bar, length 300 mm and 750 mm | M6 | 300 750 | 1379406 1379407 |
| Bit holder QQ | Holder for bits | M6 | 58 | 1162306 |
| ZD15 | Short tool |  | 170 | 8018 |
| MM-4,8×100 | Pre-assembled | T9 | 100 | 1500001 |
| MM-4,8×120 | Pre-assembled | T9 | 120 | 1500002 |
| HX9×80 | Bit | HX9 | 80 | 1500003 |
| FI-Q | Hand tool |  |  | 1500004 |
"""


def build(docs: list[RegistryDoc], aliases: list[Alias] | None = None) -> Registry:
    return build_registry(docs, SOURCES, aliases or [], SETTINGS, min_digits=6, max_digits=8)


def sample_docs() -> list[RegistryDoc]:
    return [
        doc("s1", "AB-6.1_Sheet_EN_V3.pdf", "product_sheet",
            ["## AB-6,1\nSelf-drilling fastener. Combine with zetafix®.", RANGE_TABLE, "AB-6,1 page three"],
            label_products=("AB-6,1",)),
        doc("s2", "CD-20n_Sheet_EN_V3.pdf", "product_sheet", ["## CD-20n", GENERATION_TABLE]),
        doc("s3", "Tools_and_Accessories.pdf", "product_sheet", ["## Tools", TOOLS_TABLE]),
        doc("s4", "RP48_DoP.pdf", "dop", ["Declaration for RP48"]),
        doc("s5", "RP48n_Sheet_EN.pdf", "product_sheet", ["## RP48n sleeve"]),
        doc("s6", "R50-LN_Sheet_EN.pdf", "product_sheet", [
            "| Code | PU | No. |\n|---|---|---|\n| R50-LN×100 | 250 | 1600001 |\n| R50-LN/130-170 | | 1600002 |\n"
            "| AB-6,1/R50-LN×25 | 100 | 1600003 |\n| AB-6,1/R50-LN×35 | | 1600004 |"]),
        doc("c1", "Catalogue_DE_2025.pdf", "catalogue",
            ["Befestiger AB-6,1×300 300 9999999\nCD-20×70n Länge 70 1814780\nAB-6,1 und CD-20n 1111111 2222222",
             "| Artikel | Nr. |\n|---|---|\n| AB-6,1×35 | 3333333 |\n| XY-99 | 4444444 |"],
            label_products=("AB-6,1", "CD-20n", "GH-12", "Brandfast AB-6,1")),
    ]  # fmt: skip


def test_blocks_split_tables_and_lines() -> None:
    blocks = list(iter_blocks("intro\n| a | b |\n|---|---|\n| 1 |  |\nafter"))
    assert blocks == [("line", "intro"), ("table", [["a", "b"], ["1", ""]]), ("line", "after")]


def test_seed_from_file_names_systems_and_labels() -> None:
    registry = build(sample_docs())
    products = registry.products
    assert products["AB6.1"].source == "filename"
    assert products["AB6.1"].display == "AB-6,1"  # the label's own spelling replaces the file name's 'AB-6.1'
    assert products["CD20N"].source == "filename"
    assert products["RP48"].source == "filename"  # from the DoP pattern
    assert products["ZETAFIX"].kind == "system" and products["ZETAFIX"].source == "system"
    assert products["GH12"].source == "label"  # named only by a label
    # A label entry that contains a known code links to it and adds nothing.
    assert "BRANDFASTAB6.1" not in products
    assert set(registry.doc_products["c1"]) == {"AB6.1", "CD20N", "GH12"}
    assert registry.counts["filename"] == 5
    assert registry.counts["system"] == 1
    assert registry.counts["label"] == 1


def test_article_numbers_with_sizes_empty_cells_and_generation_letter() -> None:
    registry = build(sample_docs())
    numbers = registry.article_numbers
    entry = numbers["2156413"][0]
    assert (entry.product_key, entry.variant, entry.display) == ("AB6.1", "300", "AB-6,1×300")
    assert entry.ref == PageRef("s1", 2, 1)
    # The empty pack size cell does not move the number into another column.
    assert numbers["2154926"][0].variant == "50"
    # A size before the generation letter belongs to the newer generation.
    gen = numbers["1814780"][0]
    assert (gen.product_key, gen.variant) == ("CD20N", "70")


def test_code_cells_without_a_known_product_become_products() -> None:
    registry = build(sample_docs())
    assert registry.products["T932M6"].source == "table"
    assert registry.article_numbers["1822294"][0].product_key == "T932M6"
    # Two codes in one cell pair with two numbers in order.
    assert registry.article_numbers["1379406"][0].product_key == "QQ300"
    assert registry.article_numbers["1379407"][0].product_key == "QQ750"
    # A 4-digit number is not an article number.
    assert "8018" not in registry.article_numbers
    # Codes that differ only in their size share one product; a lone sized code stays whole.
    assert registry.products["MM4.8"].display == "MM-4,8"
    assert [(e.product_key, e.variant) for e in registry.article_numbers["1500002"]] == [("MM4.8", "120")]
    assert registry.article_numbers["1500003"][0].product_key == "HX9X80"
    # A hyphenated code without digits is still a code.
    assert registry.article_numbers["1500004"][0].product_key == "FIQ"
    assert registry.counts["table"] == 8


def test_known_code_with_an_unsplit_size_and_combinations() -> None:
    registry = build(sample_docs())
    # A size after a letter, or a range after a slash, still belongs to the known product.
    assert [(e.product_key, e.variant) for e in registry.article_numbers["1600001"]] == [("R50LN", "100")]
    assert [(e.product_key, e.variant) for e in registry.article_numbers["1600002"]] == [("R50LN", "130-170")]
    # Two known codes joined with one number form a combination item; its sizes group under one product.
    combo = registry.article_numbers["1600004"][0]
    assert (combo.product_key, combo.variant, combo.display) == ("AB6.1R50LN", "35", "AB-6,1/R50-LN×35")
    assert registry.products["AB6.1R50LN"].source == "table"


def test_unresolved_rows_are_reported() -> None:
    registry = build(sample_docs())
    texts = [u.text for u in registry.unresolved]
    assert any("XY-99" in t for t in texts)  # catalogues never create products
    assert any("1111111" in t for t in texts)  # a line with two codes and two numbers is ambiguous
    assert "4444444" not in registry.article_numbers
    assert registry.counts["unresolved_rows"] == len(registry.unresolved)


ACCESSORY_TABLE = """| Product code | Description | PU | Mat. No. |
|---|---|---|---|
| Battery charger QQ 18V | Charger, 230 V | 1 | 1700001 |
| Product code | Description | PU | 1700002 |
|  | Second cable |  | 1700003 |
| Fits every drive bar. | Note |  | 1700004 |
| Bits, sockets | Note |  | 1700005 |
| 18 V | Battery voltage |  | 1700006 |
| Printed on list | Date of issue |  | 20250131 |
| Service desk line | Phone |  | 0717276 |
| Spare cable set | Cable, length 2 m |  | 1700007 |
"""


def test_named_items_of_a_product_table_become_products() -> None:
    docs = [
        doc("t1", "Accessories.pdf", "product_sheet", [
            ACCESSORY_TABLE,
            # No code column header: not a product table, so a name with a number stays unresolved.
            "| Name | Weight | No. |\n|---|---|---|\n| Battery pack large | 2 kg | 1700010 |",
            # A size column under the number header's neighbour does not count: the number is a size.
            "| Product code | Length | Mat. No. |\n|---|---|---|\n| Long drive bar | 1700011 | |"]),
        doc("c2", "Catalogue_DE_2025.pdf", "catalogue",
            ["| Product code | Mat. No. |\n|---|---|\n| Battery pack small | 1700020 |"]),
    ]  # fmt: skip
    registry = build(docs)
    named = {n: (e[0].product_key, e[0].display) for n, e in registry.article_numbers.items()}
    assert named["1700001"] == ("BATTERYCHARGERQQ18V", "Battery charger QQ 18V")
    assert named["1700007"] == ("SPARECABLESET", "Spare cable set")
    assert registry.products["BATTERYCHARGERQQ18V"].source == "table"
    assert registry.article_numbers["1700001"][0].ref.page == 1
    # Junk is never a product: a repeated header, an empty first cell, a sentence, a list, a unit,
    # a date and a phone number; nor a name outside a product table, nor any name in a catalogue.
    for number in ("1700002", "1700003", "1700004", "1700005", "1700006", "20250131", "0717276",
                   "1700010", "1700011", "1700020"):  # fmt: skip
        assert number not in registry.article_numbers, number
    unresolved = " ".join(u.text for u in registry.unresolved)
    for text in ("Second cable", "Fits every drive bar.", "18 V", "Battery pack large", "Battery pack small"):
        assert text in unresolved
    assert {k for k, p in registry.products.items() if p.source == "table"} == {
        "BATTERYCHARGERQQ18V", "SPARECABLESET"}


def test_catalogue_rows_and_lines_and_precedence() -> None:
    registry = build(sample_docs())
    # A text line with one code and one number; the following length never joins the size.
    line_entry = registry.article_numbers["9999999"][0]
    assert (line_entry.product_key, line_entry.variant, line_entry.doc_type) == ("AB6.1", "300", "catalogue")
    assert registry.article_numbers["3333333"][0].variant == "35"
    # The catalogue repeats a product sheet number: the product sheet entry stays, no duplicate.
    assert len(registry.article_numbers["1814780"]) == 1
    assert registry.article_numbers["1814780"][0].doc_type == "product_sheet"


CATALOGUE_COMBINATIONS = """| Kombination | VPE | Art.-Nr. |
|---|---|---|
| CD-20×70n/AB-6,1×110 | 250 | 1900001 |
| CD-20×70n / AB-6,1×140 | 250 | 1900002 |
| CD-20×70n/ZZ-4,8×110 | 250 | 1900003 |
| CD-20×70n AB-6,1×110 | 250 | 1900004 |
"""

CATALOGUE_SIDE_BY_SIDE = """| CL | Sleeve | PU | Sleeve No. | Fastener | PU | Fastener No. |
|---|---|---|---|---|---|---|
| 115 | CD-20×70n | 1.500 | 1900011 | AB-6,1×90 | 500 | 1900012 |
| 135 | YY-40-LN | 500 | 1900013 | AB-6,1×110 | 500 | 1900014 |
| 140 | CD-20×100n | 500 | 25624 | AB-6,1×120 | 750 | 1900015 |
| 150 | CD-20×130n | 500 |  |  |  | 1900016 |
| 160 | CD-20×130n | 500 | 1900017 |  |  |  |
"""


def test_catalogue_combinations_and_side_by_side_rows() -> None:
    docs = sample_docs() + [
        doc("c3", "Katalog_DE.pdf", "catalogue",
            [CATALOGUE_COMBINATIONS, CATALOGUE_SIDE_BY_SIDE, "Set CD-20n x 70 Art. 1900021\nAB-6,1 CD-20n 1900022"]),
    ]  # fmt: skip
    registry = build(docs)
    numbers = registry.article_numbers
    # Known codes joined by a slash with one number: one entry per component, the combination as display.
    assert [(e.product_key, e.variant, e.display, e.ref.page) for e in numbers["1900001"]] == [
        ("CD20N", "70", "CD-20×70n/AB-6,1×110", 1), ("AB6.1", "110", "CD-20×70n/AB-6,1×110", 1)]  # fmt: skip
    assert {e.product_key for e in numbers["1900002"]} == {"CD20N", "AB6.1"}
    assert not any(c["number"] in ("1900001", "1900002") for c in registry.conflicts)
    # A catalogue never makes a product: an unknown component leaves the row unresolved,
    # and codes not joined by a slash do not form a combination.
    assert "1900003" not in numbers and "ZZ4.8" not in registry.products
    assert "1900004" not in numbers
    # Items side by side, each code with its own number, pair in order.
    assert [(e.product_key, e.variant) for e in numbers["1900011"]] == [("CD20N", "70")]
    assert [(e.product_key, e.variant) for e in numbers["1900012"]] == [("AB6.1", "90")]
    # An unknown code before its number: no pairing at all, so its number never goes to the next code.
    assert "1900013" not in numbers and "1900014" not in numbers
    # A segment whose own number is too short: the only number is not given to the first code.
    assert "1900015" not in numbers
    # A lone number in another item's column was shifted there when the table was read: not paired.
    assert "1900016" not in numbers
    assert any(u.reason == "number not in the code's column" and "1900016" in u.text for u in registry.unresolved)
    # A lone number in the code's own column pairs as usual.
    assert [(e.product_key, e.variant) for e in numbers["1900017"]] == [("CD20N", "130")]
    unresolved = [u.text for u in registry.unresolved if u.ref.sha256 == "c3"]
    assert sum("1900003" in t or "1900004" in t or "1900014" in t or "1900015" in t for t in unresolved) == 4
    # Text lines are read whole: a size after a spaced 'x' belongs to the code.
    assert [(e.product_key, e.variant) for e in numbers["1900021"]] == [("CD20N", "70")]
    assert "1900022" not in numbers  # two codes, one number


def test_catalogue_conflict_keeps_product_sheet_entry() -> None:
    docs = sample_docs() + [
        doc("c2", "Catalogue_FR.pdf", "catalogue", ["| Code | No |\n|---|---|\n| CD-20×40n | 2154925 |"])
    ]
    registry = build(docs)
    entries = registry.article_numbers["2154925"]
    assert [(e.product_key, e.doc_type) for e in entries] == [("AB6.1", "product_sheet")]
    assert any(c["number"] == "2154925" for c in registry.conflicts)


def test_page_scan_counts_lines_and_numbers() -> None:
    docs = sample_docs() + [
        doc("f1", "Bulletin.pdf", "other", ["AB-6.1 is new.\nUse AB 6,1 with RP48n.\nNothing here.\nAsk for 2156413."])
    ]
    registry = build(docs)
    link = registry.product_pages["AB6.1"][PageRef("f1", 1, 1)]
    assert link.mentions == 2 and link.via == "mention"
    assert registry.product_pages["RP48N"][PageRef("f1", 1, 1)].mentions == 1
    assert registry.number_pages["2156413"] == {PageRef("s1", 2, 1): 1, PageRef("f1", 1, 1): 1}
    # The system name is found with its trademark sign.
    assert PageRef("s1", 1, 1) in registry.product_pages["ZETAFIX"]


def test_document_links_cover_every_page_of_a_small_document() -> None:
    registry = build(sample_docs())
    links = registry.product_pages["AB6.1"]
    assert links[PageRef("s1", 2, 1)].via == "both"  # the code is on the page, and the sheet is about it
    assert PageRef("s1", 3, 1) in links
    # The catalogue names three products, within the limit, so its pages are linked too.
    assert links[PageRef("c1", 2, 1)].via in ("both", "document")


def test_aliases_resolve_to_their_product() -> None:
    docs = sample_docs() + [doc("f2", "Note.pdf", "other", ["Order Brandfast 61 today."])]
    registry = build(docs, [Alias(alias="Brandfast 61", product="AB-6,1"), Alias(alias="Nope", product="ZZ-1")])
    assert registry.aliases["BRANDFAST61"] == ("Brandfast 61", "AB6.1")
    assert "BRANDFAST61" in registry.known_keys()
    assert PageRef("f2", 1, 1) in registry.product_pages["AB6.1"]
    assert any("ZZ-1" in e for e in registry.alias_errors)
    assert registry.counts["alias"] == 1


def test_generations_stay_separate_and_related() -> None:
    registry = build(sample_docs())
    assert "RP48" in registry.products and "RP48N" in registry.products
    assert ("RP48", "RP48N") in registry.relations


def test_report_is_plain_data() -> None:
    report = build(sample_docs()).report()
    assert report["products_by_source"]["table"] == 8
    assert report["unresolved_rows"] == len(report["unresolved"])
