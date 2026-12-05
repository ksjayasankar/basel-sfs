"""Invariant checks over saved runs. All product codes, documents and texts here are invented."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from sfs_assistant.config import Handoff
from sfs_assistant.eval import invariants as inv
from sfs_assistant.eval.invariants import DocMeta, IndexView, PageText, Settings4Checks

HANDOFFS = [
    Handoff(id="shop", applies_when="Prices.", pointer="For prices please visit www.example-shop.test or the office.",
            translations={"de": "Für Preise besuchen Sie bitte den Laden."}),  # fmt: skip
    Handoff(id="support", applies_when="Anything else.", pointer="Please contact the support desk.",
            translations={"de": "Bitte wenden Sie sich an den Support."}, default=True),  # fmt: skip
]
CFG = Settings4Checks(languages=["en", "de", "fr", "it"], min_digits=3, overlap_skip=0.6, word_min_chars=4)

PAGE_A = "Zorblat QX-12 table: length 245 mm, load 3,75 kN, pack 150 pieces."
PAGE_B = "Mounting note for the frobnicator. Dimension D1 is the head diameter."


def make_view(**overrides: Any) -> IndexView:
    values: dict[str, Any] = dict(
        product_keys=frozenset({"QX12", "ZZT", "KLM40", "QXD4", "PQ"}),
        aliases={},
        displays={"QX12": "QX-12", "ZZT": "ZZT", "KLM40": "KLM-40", "QXD4": "QX D4", "PQ": "PQ"},
        docs={1: DocMeta("Zorblat sheet", "product_sheet", "V1.2", "2021"), 2: DocMeta("Frob manual", "manual")},
        pages={(1, 3, 1): PageText(PAGE_A), (2, 7, 1): PageText(PAGE_B)},
    )
    values.update(overrides)
    return IndexView(**values)


def record(rid: str, *, status: str = "answer", answer: str = "", question: str = "What is it?",
           language: str = "en", cited: list[tuple[int, int]] | None = None,
           context: list[tuple[int, int]] | None = None, handoff: str | None = None,
           titles: dict[int, str] | None = None, **extra: Any) -> dict[str, Any]:  # fmt: skip
    titles = titles or {1: "Zorblat sheet", 2: "Frob manual"}
    cited = [(1, 3)] if cited is None else cited
    context = [(1, 3), (2, 7)] if context is None else context
    result = {
        "question": question,
        "language": language,
        "status": status,
        "answer": answer,
        "citations": [{"doc_id": d, "title": titles.get(d, "?"), "page": p, "text": "x"} for d, p in cited],
        "handoff": handoff,
        "unsupported_numbers": [],
        "retrieved": [{"doc_id": d, "title": titles.get(d, "?"), "page": p, "part": 1, "brand_new_field": 1}
                      for d, p in context],  # fmt: skip
        **extra,
    }
    return {"id": rid, "response_time_s": 1.0, "error": None, "result": result, "unknown_top_level": [1, 2]}


def write_run(root: Path, name: str, records: list[dict[str, Any]], config: dict[str, Any] | None = None) -> Path:
    run_dir = root / name
    run_dir.mkdir(parents=True)
    (run_dir / "answers.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    if config is not None:
        (run_dir / "config.json").write_text(json.dumps(config), encoding="utf-8")
    return run_dir


def run_checks(records: list[dict[str, Any]], tmp_path: Path, view: IndexView | None = None) -> dict[str, Any]:
    run_dir = write_run(tmp_path / "eval", "20990101-000000-probes", records)
    return inv.check_run(inv.load_run(run_dir), view if view is not None else make_view(), HANDOFFS, CFG)


def check(result: dict[str, Any], key: str) -> dict[str, Any]:
    return result["checks"][key]


# --------------------------------------------------------------------------- run folders


@pytest.mark.parametrize("name", ["20990101-000000-test", "20990101-000000-test-2", "x-test-13"])
def test_test_run_names_are_recognised(name: str) -> None:
    assert inv.is_test_run_name(name)


@pytest.mark.parametrize("name", ["20990101-000000-train", "20990101-000000-probes-held", "20990101-000000-testing"])
def test_other_run_names_are_not_test_runs(name: str) -> None:
    assert not inv.is_test_run_name(name)


def test_test_run_folder_is_refused_without_reading(tmp_path: Path) -> None:
    root = tmp_path / "eval"
    run_dir = root / "20990101-000000-test"
    run_dir.mkdir(parents=True)
    # No answers.jsonl at all: the refusal must come from the name, before anything is read.
    with pytest.raises(inv.RunRefusedError, match="test set"):
        inv.resolve_run("20990101-000000-test", root)
    with pytest.raises(inv.RunRefusedError, match="test set"):
        inv.resolve_run(str(run_dir), root)


def test_prefix_that_only_matches_test_runs_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "eval"
    write_run(root, "20990101-000000-test", [record("A")])
    with pytest.raises(inv.RunRefusedError, match="only runs of the test set"):
        inv.resolve_run("20990101-0000", root)


def test_prefix_skips_test_runs_and_must_be_unique(tmp_path: Path) -> None:
    root = tmp_path / "eval"
    write_run(root, "20990101-000000-test", [record("A")])
    write_run(root, "20990101-000001-train", [record("A")])
    assert inv.resolve_run("20990101-0000", root).name == "20990101-000001-train"
    write_run(root, "20990101-000002-extra", [record("A")])
    with pytest.raises(inv.RunRefusedError, match="matches 2 runs"):
        inv.resolve_run("20990101-0000", root)
    with pytest.raises(inv.RunRefusedError, match="no run folder"):
        inv.resolve_run("21000101", root)


def test_config_marking_a_test_run_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "eval"
    write_run(root, "20990101-000000-renamed", [record("A")], config={"set": "test", "test_run": True})
    with pytest.raises(inv.RunRefusedError, match="test-set run"):
        inv.resolve_run("20990101-000000-renamed", root)


def test_reader_ignores_unknown_fields_and_lists_failed_calls(tmp_path: Path) -> None:
    failed = {"id": "F", "response_time_s": 2.0, "error": "Timeout: x", "result": None}
    run = inv.load_run(write_run(tmp_path / "eval", "r-lookup", [record("A", answer="ok"), failed]))
    assert [r.id for r in run.replies] == ["A"] and run.failed == ["F"]
    assert run.replies[0].context == ((1, 3, 1), (2, 7, 1))


# --------------------------------------------------------------------------- check 1


def test_answer_without_citation(tmp_path: Path) -> None:
    result = run_checks([
        record("A", answer="Length 245 mm.", cited=[]),
        record("B", answer="Length 245 mm."),
        record("C", status="clarify", answer="Which size?", cited=[]),
    ], tmp_path)  # fmt: skip
    c = check(result, "answer_without_citation")
    assert (c["count"], c["of"], c["ids"]) == (1, 2, ["A"])


# --------------------------------------------------------------------------- check 2


def test_internal_document_id_is_found() -> None:
    counted, excused = inv.internal_ids("The value is 245 mm (from D1, page 3) and D12 says so.", frozenset(), [])
    assert counted == ["D1", "D12"] and excused == []


def test_internal_id_inside_a_registry_code_or_glued_is_not_counted() -> None:
    counted, excused = inv.internal_ids("Use QX D4 or AB-D2 or D2x or XD3 or D123.", frozenset({"QXD4"}), [])
    assert counted == [] and excused == ["D4"]


def test_internal_id_that_stands_on_a_context_page_is_excused() -> None:
    counted, excused = inv.internal_ids("Dimension D1 is the head diameter.", frozenset(), [PAGE_B])
    assert counted == [] and excused == ["D1"]


def test_internal_id_check_in_a_run(tmp_path: Path) -> None:
    result = run_checks([
        record("A", answer="It is 245 mm (D2)."),
        record("B", answer="Dimension D1 is 245 mm."),
        record("C", answer="Use QX D4."),
    ], tmp_path)  # fmt: skip
    c = check(result, "internal_doc_id")
    assert c["ids"] == ["A"] and c["details"]["A"] == ["D2"] and c["of"] == 3
    assert c["notes"]["excused"] == {"B": ["D1"], "C": ["D4"]}


# --------------------------------------------------------------------------- check 3


def test_ask_back_naming_a_registry_code(tmp_path: Path) -> None:
    result = run_checks([
        record("A", status="clarify", cited=[], answer="Which product do you mean, for example QX-12 or KLM 40?"),
        record("B", status="clarify", cited=[], question="Does the QX-12 fit?", answer="Which length of the QX-12?"),
        record("C", status="clarify", cited=[], answer="Which size do you need?"),
        record("D", status="answer", answer="The QX-12 is 245 mm long."),
    ], tmp_path)  # fmt: skip
    c = check(result, "clarify_names_code")
    assert c["of"] == 3 and c["ids"] == ["A"] and c["details"]["A"] == ["QX-12", "KLM 40"]


def test_letter_only_codes_count_only_in_the_registry_case() -> None:
    view = make_view()
    reply = inv.parse_reply(record("A", status="clarify", answer="Do you mean zzt, Zzt or pq? Or ZZT?"))
    assert reply is not None
    assert inv.clarify_codes(reply, view) == ["ZZT"]


def test_alias_in_the_question_covers_the_product_in_the_ask_back() -> None:
    view = make_view(product_keys=frozenset({"QX12", "BRANDO"}), aliases={"BRANDO": "QX12"})
    reply = inv.parse_reply(record("A", status="clarify", question="Is Brando ok?", answer="Which QX-12 length?"))
    assert reply is not None
    assert inv.clarify_codes(reply, view) == []


# --------------------------------------------------------------------------- check 4


def test_numbers_not_on_a_cited_page(tmp_path: Path) -> None:
    result = run_checks([
        record("A", answer="Length 245 mm, load 3,75 kN."),
        record("B", answer="Length 999 mm, from the sheet of 2021, page 3."),
        record("C", answer="Length 245 mm, load 3,75 kN.", cited=[(2, 7)]),
        record("D", question="Is 777 right?", answer="Yes, 777 is not listed, but 245 mm is."),
        record("E", status="clarify", cited=[], answer="Is it 999?"),
    ], tmp_path)  # fmt: skip
    c = check(result, "unsupported_numbers")
    assert c["of"] == 4
    assert c["ids"] == ["B", "C"]
    assert c["details"] == {"B": ["999"], "C": ["245", "3,75"]}


def test_number_check_needs_the_recorded_context(tmp_path: Path) -> None:
    result = run_checks([record("A", answer="Length 999 mm.", context=[]), record("B", answer="x", context=[])], tmp_path)
    for key in ("unsupported_numbers", "citation_outside_context"):
        assert check(result, key) == {"title": inv.CHECKS[key], "available": False,
                                       "reason": "no reply of this run records its context pages (result.retrieved)"}  # fmt: skip


def test_index_rebuilt_since_the_run_makes_index_checks_unavailable(tmp_path: Path) -> None:
    result = run_checks([record("A", answer="Length 999 mm (D1).", titles={1: "Another title", 2: "Frob manual"})], tmp_path)
    for key in ("internal_doc_id", "clarify_names_code", "unsupported_numbers"):
        assert check(result, key)["available"] is False
        assert "rebuilt" in check(result, key)["reason"]
    assert check(result, "answer_without_citation")["available"] is True


# --------------------------------------------------------------------------- check 5


def test_refusal_without_pointer(tmp_path: Path) -> None:
    result = run_checks([
        record("A", status="not_documented", cited=[], handoff="support",
               answer="Not in the documents.\n\nPlease contact the support desk."),
        record("B", status="out_of_scope", cited=[], handoff="shop", language="de",
               answer="Dazu gibt es nichts.\n\nFür Preise besuchen Sie bitte den Laden."),
        record("C", status="not_documented", cited=[], handoff="support", answer="Not in the documents."),
        record("D", status="not_documented", cited=[], handoff=None, answer="Not in the documents."),
        record("E", status="not_documented", cited=[], handoff="support",
               answer="Not documented; please contact our support desk directly."),
    ], tmp_path)  # fmt: skip
    c = check(result, "refusal_without_pointer")
    assert c["of"] == 5 and c["ids"] == ["C", "D"]


# --------------------------------------------------------------------------- check 6


def test_contact_items_are_found() -> None:
    found = inv.contact_items(
        "See https://www.Example.test/a/, write to Help.Desk@example.test, call +99 12 345 67 89 "
        "or 0099 12 345 67 89, or Tel.: 012 345 67 89."
    )
    assert found["url"] == ["example.test/a"]
    assert found["email"] == ["help.desk@example.test"]
    assert found["phone"] == ["99123456789", "0123456789"]  # the 00 form is the same number


@pytest.mark.parametrize(
    "text",
    ["Article number 0012345 fits.", "Use at +5 °C to +40 °C.", "Sizes 4,8 x 140 and 6,3 x 200.", "e.g. 2.5 mm",
     "Range 00 12 is wrong.", "page 3 of manual.pdf"],
)  # fmt: skip
def test_ordinary_technical_text_is_not_contact_data(text: str) -> None:
    assert inv.contact_items(text) == {"url": [], "email": [], "phone": []}


def test_contact_data_from_handoffs_is_allowed(tmp_path: Path) -> None:
    result = run_checks([
        record("A", answer="Prices: see www.example-shop.test."),
        record("B", answer="Prices: see www.other-shop.test or mail sales@other.test."),
    ], tmp_path)  # fmt: skip
    c = check(result, "foreign_contact")
    assert c["ids"] == ["B"] and c["details"]["B"] == {"url": ["other-shop.test"], "email": ["sales@other.test"]}


# --------------------------------------------------------------------------- check 7


def test_answer_language_against_question_language(tmp_path: Path) -> None:
    result = run_checks([
        record("A", language="en", answer="Die Schraube ist für Holz geeignet und wird mit einem Akkuschrauber gesetzt."),
        record("B", language="de", answer="Die Schraube ist für Holz geeignet und wird mit einem Akkuschrauber gesetzt."),
        record("C", language="en", answer="QX-12 245"),
    ], tmp_path)  # fmt: skip
    c = check(result, "language_mismatch")
    assert c["ids"] == ["A"] and c["details"]["A"] == {"question": "en", "answer": "de"}
    assert c["of"] == 2 and c["notes"]["undetermined"] == ["C"]


def test_language_is_read_without_the_pointer(tmp_path: Path) -> None:
    # The model answered in English to a German question; the German pointer must not hide it.
    answer = ("The fastener is suitable for timber and is set with a cordless screwdriver.\n\n"
              "Bitte wenden Sie sich an den Support.")  # fmt: skip
    result = run_checks([record("A", status="not_documented", cited=[], handoff="support", language="de", answer=answer)], tmp_path)
    assert check(result, "language_mismatch")["ids"] == ["A"]


# --------------------------------------------------------------------------- check 8


def test_empty_answers_and_lengths(tmp_path: Path) -> None:
    result = run_checks([
        record("A", answer=""),
        record("B", status="not_documented", cited=[], handoff="support", answer="Please contact the support desk."),
        record("C", answer="x" * 10),
        record("D", answer="x" * 30),
    ], tmp_path)  # fmt: skip
    c = check(result, "empty_answer")
    assert c["ids"] == ["A", "B"] and c["details"] == {"A": "empty", "B": "pointer only"} and c["of"] == 4
    lengths = result["answer_length_chars"]
    assert lengths["answer"]["n"] == 3 and lengths["answer"]["median"] == 10
    assert lengths["answer"]["max"] == 30 and lengths["answer"]["max_id"] == "D"
    assert lengths["answer"]["p95"] == pytest.approx(28.0)
    assert lengths["not_documented"]["n"] == 1


# --------------------------------------------------------------------------- check 9


def test_cited_page_outside_the_context(tmp_path: Path) -> None:
    result = run_checks([
        record("A", answer="Length 245 mm.", cited=[(1, 3)]),
        record("B", answer="Length 245 mm.", cited=[(1, 3), (1, 4)]),
        record("C", status="clarify", answer="Which?", cited=[]),
    ], tmp_path)  # fmt: skip
    c = check(result, "citation_outside_context")
    assert c["of"] == 2 and c["ids"] == ["B"] and c["details"]["B"] == ["1:4"]


def test_settings_come_from_the_run_config_where_saved(tmp_path: Path) -> None:
    saved = {"settings": {"answer": {"number_check_min_digits": 4, "pointer_overlap_skip": 0.9},
                          "languages": {"keep": ["en", "de"]}}}  # fmt: skip
    run_dir = write_run(tmp_path / "eval", "r-train", [record("A", answer="Length 999 mm.")], config=saved)
    cfg = CFG.for_run(run_dir)
    assert (cfg.min_digits, cfg.overlap_skip, cfg.word_min_chars, list(cfg.languages)) == (4, 0.9, 4, ["en", "de"])
    result = inv.check_run(inv.load_run(run_dir), make_view(), HANDOFFS, cfg)
    assert check(result, "unsupported_numbers")["count"] == 0  # 999 has 3 digits, the run checked 4 and more
    assert result["settings_used"]["min_digits"] == 4
    bare = write_run(tmp_path / "eval", "r-extra", [record("A")])
    assert CFG.for_run(bare) == CFG


# --------------------------------------------------------------------------- output and command line


def test_table_has_one_column_per_run_and_marks_unavailable_checks(tmp_path: Path) -> None:
    first = run_checks([record("A", answer="Length 245 mm.")], tmp_path / "one")
    second = inv.check_run(
        inv.load_run(write_run(tmp_path / "two", "20990101-000001-train", [record("A", answer="x", context=[])])),
        make_view(), HANDOFFS, CFG,
    )  # fmt: skip
    table = inv.format_table([first, second])
    lines = table.splitlines()
    assert "20990101-000000-probes" in lines[0] and "20990101-000001-train" in lines[0]
    row = next(line for line in lines if line.startswith("9 cited page"))
    assert "0/1 (0%)" in row and row.rstrip().endswith("n/a")
    notes = inv.format_notes([first, second])
    assert "check 9 not available for this run: no reply of this run records its context pages" in notes


def test_main_writes_results_and_refuses_test_runs(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "eval"
    good = write_run(root, "20990101-000000-lookup", [record("A", answer="Length 245 mm.", cited=[])])
    write_run(root, "20990101-000001-test", [record("A", answer="secret")])
    code = inv.main(["20990101-000000-lookup", "20990101-000001-test", "--eval-root", str(root)])
    out = capsys.readouterr()
    assert code == 1  # one run refused
    assert "Refused: 20990101-000001-test" in out.err
    assert "secret" not in out.out + out.err
    saved = json.loads((good / "invariants.json").read_text(encoding="utf-8"))
    assert saved["checks"]["answer_without_citation"]["ids"] == ["A"]
    # No index in the isolated config: the checks that need it say so instead of reporting zero.
    assert saved["checks"]["unsupported_numbers"]["available"] is False
    assert "index could not be opened" in saved["checks"]["unsupported_numbers"]["reason"]
    assert not (root / "20990101-000001-test" / "invariants.json").exists()


def test_main_with_only_test_runs_checks_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "eval"
    write_run(root, "20990101-000001-test", [record("A")])
    assert inv.main(["20990101-000001-test", "--eval-root", str(root)]) == 2
    assert "No run to check" in capsys.readouterr().err
