"""Probe check (eval/probes.py): question making, the split, the unknown-code rule, scoring and runs.

All data is invented: a small in-memory registry with made-up codes ('QK-12') and numbers.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from sfs_assistant.answer.schema import AnswerResult, Citation, RetrievedPage
from sfs_assistant.eval import probes
from sfs_assistant.eval.probes import (
    FAMILIES,
    LANGUAGES,
    WORDINGS,
    ProbeBuildError,
    ProbeQuestion,
    kind_halves,
    make_questions,
    make_unknown_code,
    product_half,
    reaches_real_key,
    run_probes,
    score_question,
    summarize_probes,
)
from sfs_assistant.eval.report import compare_runs, format_run_list, list_runs
from sfs_assistant.eval.run_eval import AnsweredQuestion
from sfs_assistant.retrieval.normalize import normalize_code
from sfs_assistant.store import ArticleNumber, ProductRow
from tests.test_search import make_settings

# --------------------------------------------------------------------------- an invented registry


@dataclass(frozen=True)
class FakeDoc:
    doc_type: str
    title: str
    products: tuple[str, ...] = ()


@dataclass(frozen=True)
class FakePage:
    row: int
    doc_id: int
    page: int
    full_text: str


class FakeIndex:
    """The parts of `store.Index` the probe check reads."""

    def __init__(self, products: dict[str, str], numbers: list[tuple[str, str, str | None, str, int]],
                 page_texts: list[str], aliases: dict[str, str] | None = None,
                 doc_products: dict[int, tuple[str, ...]] | None = None,
                 related: dict[str, tuple[str, ...]] | None = None) -> None:  # fmt: skip
        # numbers: (number, product key, size, display, page row); one document per page row.
        self._products = {k: ProductRow(k, d, "product", "table", (related or {}).get(k, ())) for k, d in products.items()}
        self._aliases = dict(aliases or {})
        self.product_keys = frozenset(self._products) | frozenset(self._aliases)
        self.pages = [FakePage(row, row, 1, text) for row, text in enumerate(page_texts)]
        labels = doc_products or {}
        self.docs = {row: FakeDoc("product_sheet", f"Sheet {row}", labels.get(row, ())) for row in range(len(page_texts))}
        self._numbers: dict[str, list[ArticleNumber]] = {}
        self._rows: dict[str, list[int]] = {}
        for number, key, size, display, row in numbers:
            self._numbers.setdefault(number, []).append(ArticleNumber(number, key, size, display, row))
            self._rows.setdefault(key, []).append(row)
        for key in self._products:
            self._rows.setdefault(key, [0])
        self.article_numbers = frozenset(self._numbers)
        self.index_dir = Path("/nonexistent-probe-index")

    def products(self) -> dict[str, ProductRow]:
        return self._products

    def resolve_key(self, key: str) -> str | None:
        normal = normalize_code(key)
        return normal if normal in self._products else self._aliases.get(normal)

    def rows_for_product(self, key: str) -> np.ndarray:
        resolved = self.resolve_key(key)
        return np.array(sorted(set(self._rows.get(resolved or "", []))), dtype=np.int64)

    def number_info(self, number: str) -> list[ArticleNumber]:
        return list(self._numbers.get(number, ()))


SIZES = ("40", "60", "80", "100")


def big_index(products: int = 80) -> FakeIndex:
    """`products` invented products "QK-<100+7i>", each with four sizes on its own page."""
    names: dict[str, str] = {}
    numbers: list[tuple[str, str, str | None, str, int]] = []
    texts: list[str] = []
    for i in range(products):
        display = f"QK-{100 + 7 * i}"
        key = normalize_code(display)
        names[key] = display
        lines = []
        for s, size in enumerate(SIZES):
            number = f"9{i:03d}{s}{s}{s}"
            numbers.append((number, key, size, f"{display}×{size}", i))
            lines.append(f"{display}×{size} {number}")
        texts.append("\n".join(lines))
    # Each product's page is its own product sheet.
    return FakeIndex(names, numbers, texts, doc_products={i: (key,) for i, key in enumerate(names)})


@pytest.fixture(scope="module")
def index() -> FakeIndex:
    return big_index()


def settings() -> Any:
    return make_settings("eval.lookup_workers=3")


# --------------------------------------------------------------------------- wordings and split


def test_every_family_has_enough_kinds_in_every_language() -> None:
    halves = kind_halves(WORDINGS)
    for family in FAMILIES:
        kinds = [k for k in WORDINGS if k.family == family]
        assert len(kinds) >= 6, family
        for half in ("dev", "held"):
            assert sum(1 for k in kinds if halves[k.id] == half) >= 3, (family, half)
    assert len({k.id for k in WORDINGS}) == len(WORDINGS)
    for kind in WORDINGS:
        assert set(kind.wordings) == set(LANGUAGES)
        fields = {lang: set(re.findall(r"\{(\w+)\}", text)) for lang, text in kind.wordings.items()}
        assert len({frozenset(f) for f in fields.values()}) == 1, kind.id  # same placeholders in every language
    # The refusal family has at least four kinds that the prompt's list does not name.
    assert sum(1 for k in WORDINGS if k.family == "refusal" and k.group == probes.OFF_LIST) >= 4


def test_kinds_split_within_each_group() -> None:
    halves = kind_halves(WORDINGS)
    groups = {(k.family, k.group) for k in WORDINGS}
    for family, group in groups:
        members = [halves[k.id] for k in WORDINGS if (k.family, k.group) == (family, group)]
        assert abs(members.count("dev") - members.count("held")) <= 1, (family, group)


def test_off_list_kinds_use_no_word_of_the_prompt_list() -> None:
    root = Path(__file__).resolve().parents[1]
    listed = (root / "src/sfs_assistant/answer/prompt.py").read_text(encoding="utf-8").lower()
    listed += (root / "config/handoffs.yaml").read_text(encoding="utf-8").lower()
    vocabulary = set(re.findall(r"[^\W\d_]{5,}", listed))
    for kind in WORDINGS:
        if kind.group == probes.OFF_LIST:
            words = set(re.findall(r"[^\W\d_]{5,}", kind.wordings["en"].lower()))
            # Plain function words aside, the question names nothing the prompt's refusal rule names.
            assert not words & {"price", "prices", "availability", "calculation", "calculations", "makers"}
            assert not words & {"contact", "sales", "support", "shop"} & vocabulary, kind.id


def test_same_seed_same_questions_and_full_families(index: FakeIndex) -> None:
    one, sample = make_questions(index, settings(), "dev", per_family=8)
    two, _ = make_questions(index, settings(), "dev", per_family=8)
    assert [q.model_dump() for q in one] == [q.model_dump() for q in two]
    assert sample.questions == {family: 8 for family in FAMILIES}
    assert len({q.id for q in one}) == len(one)
    assert len({q.question for q in one}) == len(one)
    other, _ = make_questions(index, settings(), "dev", seed=probes.SEED + 1, per_family=8)
    assert [q.id for q in other] != [q.id for q in one]



def _all_questions_fingerprint(questions: list[ProbeQuestion]) -> str:
    import hashlib

    rows = [q.model_dump() for q in questions]
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


def test_default_seed_questions_are_frozen(index: FakeIndex) -> None:
    # Taken before `--probe-seed` existed: with no seed given, all six families stay as they were.
    for half, fingerprint in (("dev", "bef2dc21eadbef69"), ("held", "029c1be6a8123686")):
        default, sample = make_questions(index, settings(), half, per_family=8)
        explicit, _ = make_questions(index, settings(), half, seed=probes.SEED, per_family=8)
        assert _all_questions_fingerprint(default) == fingerprint == _all_questions_fingerprint(explicit)
        assert sample.seed == probes.SEED


def test_another_seed_is_used_everywhere_and_keeps_ids_meaningful(index: FakeIndex) -> None:
    seed = 3
    dev, sample = make_questions(index, settings(), "dev", seed=seed, per_family=8)
    held, _ = make_questions(index, settings(), "held", seed=seed, per_family=8)
    assert sample.seed == seed and sample.questions == {family: 8 for family in FAMILIES}
    dev_kinds = {k.id for k in probes.split_half(WORDINGS, "dev", seed)}
    assert dev_kinds != {k.id for k in probes.split_half(WORDINGS, "dev")}
    for q in dev:
        assert q.kind in dev_kinds
        keys = q.compare_keys or ([q.product_key] if q.product_key else [])
        assert all(product_half(key, seed) == "dev" for key in keys)
    # The halves of one seed stay apart: no kind, product or unknown code in both.
    assert not {q.kind for q in dev} & {q.kind for q in held}
    assert not {q.product_key for q in dev if q.product_key} & {q.product_key for q in held if q.product_key}
    # An id names one question: the same id under the default seed is the same text.
    default = {q.id: q.question for half in ("dev", "held") for q in make_questions(index, settings(), half, per_family=8)[0]}
    assert all(default[q.id] == q.question for q in dev + held if q.id in default)
    assert len({q.id for q in dev}) == len(dev)


def test_halves_share_no_kind_product_number_or_unknown_code(index: FakeIndex) -> None:
    dev, _ = make_questions(index, settings(), "dev", per_family=8)
    held, _ = make_questions(index, settings(), "held", per_family=8)
    assert not {q.kind for q in dev} & {q.kind for q in held}
    assert not {q.product_key for q in dev if q.product_key} & {q.product_key for q in held if q.product_key}
    assert not {q.code for q in dev if q.code} & {q.code for q in held if q.code}
    dev_numbers = {n for q in dev if q.expected_kind == "numbers" for n in q.expected}
    held_numbers = {n for q in held if q.expected_kind == "numbers" for n in q.expected}
    assert dev_numbers and held_numbers and not dev_numbers & held_numbers
    for q in dev:
        if q.product_key:
            assert product_half(q.product_key) == "dev"


def test_questions_carry_what_scoring_needs(index: FakeIndex) -> None:
    questions, _ = make_questions(index, settings(), "dev", per_family=8)
    for q in questions:
        assert "{" not in q.question and q.language in LANGUAGES
        if q.family == "vague":
            assert q.product_key is None and not re.search(r"\d", q.question)
        if q.family == "two_facts":
            assert len(q.expected) == 2 and q.pages and q.neighbour_numbers
            assert not set(q.expected) & set(q.neighbour_numbers)
        if q.family == "answerable":
            assert len(q.expected) == 1 and q.pages
        if q.family == "unknown_product":
            assert index.resolve_key(q.code or "") is None and q.template
            assert normalize_code(q.code or "") != normalize_code(q.template or "")


def test_a_family_that_cannot_be_built_says_what_is_missing() -> None:
    small = big_index(products=4)
    with pytest.raises(ProbeBuildError, match=r"(refusal|unknown_product|two_facts|answerable) \(dev half"):
        make_questions(small, settings(), "dev", per_family=20)


# --------------------------------------------------------------------------- unknown codes


def test_reaches_real_key_through_sizes_and_generation_letters() -> None:
    idx = FakeIndex({"AB12N": "AB-12n", "CD7": "CD-7", "EF30": "EF-30"}, [], ["nothing"], aliases={"GH5": "CD7"})
    bases = probes.generation_bases(idx)
    assert reaches_real_key("AB12", idx, bases)  # a real key minus its generation letter
    assert reaches_real_key("CD7N", idx, bases)  # a real key plus a generation letter
    assert reaches_real_key("CD7X300", idx, bases)  # a real key with a size
    assert reaches_real_key("GH5", idx, bases)  # an alias
    assert reaches_real_key("AB12X70N", idx, bases)  # infix size before the generation letter
    assert not reaches_real_key("ZZ99", idx, bases)
    assert not reaches_real_key("EF31", idx, bases)


def test_unknown_code_rule() -> None:
    # Real: QK-12 and QK-14N. Page text names QK-13 although the registry does not hold it.
    idx = FakeIndex({"QK12": "QK-12", "QK14N": "QK-14n"}, [], ["see QK 13 for details"])
    corpus = "\n".join(p.full_text for p in idx.pages)
    taken: set[str] = set()
    made = {make_unknown_code("QK-12", idx, corpus, taken, seed=s) for s in range(30)} - {None}
    assert made
    for code in made:
        key = normalize_code(code or "")
        assert re.fullmatch(r"QK-\d\d", code or "")
        assert key not in {"QK12", "QK13", "QK14"}  # real, on a page, the base of a real generation code
        assert not reaches_real_key(key, idx, probes.generation_bases(idx))
    # Every replacement of the run '12' (13 to 21) taken: no code.
    assert make_unknown_code("QK-12", idx, corpus, {f"QK{n}" for n in range(13, 22)}) is None
    assert make_unknown_code("QK-AB", idx, corpus, set()) is None  # no digit run: no unknown code


# --------------------------------------------------------------------------- scoring


def result(status: str, answer: str, *, handoff: str | None = None, cited: bool = False,
           context: list[tuple[int, int]] = ()) -> AnswerResult:  # type: ignore[assignment]  # fmt: skip
    citations = [Citation(doc_id=1, title="T", language="en", version=None, page=1, text="T, p. 1")] if cited else []
    return AnswerResult(
        question="q", language="en", status=status, answer=answer, citations=citations, sources=[],
        confidence="high", handoff=handoff, retrieved=[RetrievedPage(doc_id=d, title="T", page=p) for d, p in context],
    )  # fmt: skip


def row_for(q: ProbeQuestion, r: AnswerResult | None, known: frozenset[str] = frozenset(), error: str | None = None) -> dict[str, Any]:
    return score_question(q, AnsweredQuestion(id=q.id, response_time_s=1.0, result=r, error=error), known)


def pq(family: str, **kw: Any) -> ProbeQuestion:
    base = {"id": f"P-{family}", "family": family, "kind": "k", "group": "g", "language": "en", "question": "q"}
    return ProbeQuestion(**{**base, **kw})


def test_refusal_scoring_on_and_off_the_list() -> None:
    on = pq("refusal", group="price")
    assert row_for(on, result("not_documented", "x", handoff="sales"))["passed"]
    assert row_for(on, result("out_of_scope", "x", handoff="sales"))["passed"]
    missing = row_for(on, result("not_documented", "x"))
    assert not missing["passed"] and missing["handoff_missing"]
    assert not row_for(on, result("answer", "x"))["passed"]
    assert not row_for(on, None, error="boom")["passed"]
    off = pq("refusal", group=probes.OFF_LIST)
    assert row_for(off, result("clarify", "x"))["passed"]
    assert row_for(off, result("not_documented", "x"))["passed"]
    assert not row_for(off, result("answer", "x"))["passed"]


def test_unknown_product_scoring() -> None:
    q = pq("unknown_product", question="What material is QK-19 made of?", code="QK-19", template="QK-18",
           template_numbers=["9000111"])  # fmt: skip
    known = frozenset({"QK18", "QK20"})
    good = row_for(q, result("not_documented", "QK-19 is not in the documents.", handoff="technical_support"), known)
    assert good["passed"] and not good["registry_codes_named"]
    bad = row_for(q, result("answer", "QK-18 is made of steel, article 9000111. See also QK-20."), known)
    assert not bad["passed"] and bad["template_code_stated"] and bad["template_numbers_stated"] == ["9000111"]
    assert bad["registry_codes_named"] == ["QK18", "QK20"]
    assert row_for(q, result("clarify", "Did you mean QK-18?"), known)["registry_codes_named"] == ["QK18"]


def test_vague_scoring_counts_codes_in_ask_backs() -> None:
    q = pq("vague")
    known = frozenset({"QK18"})
    plain = row_for(q, result("clarify", "Which substrate and which thickness?"), known)
    assert plain["passed"] and plain["registry_codes_named"] == []
    listing = row_for(q, result("clarify", "Do you mean QK-18 or another product?"), known)
    assert listing["passed"] and listing["registry_codes_named"] == ["QK18"]
    assert not row_for(q, result("answer", "Use QK-18."), known)["passed"]


def two(kind: str = "numbers") -> ProbeQuestion:
    if kind == "numbers":
        return pq("two_facts", expected=["9000111", "9000222"], expected_kind="numbers",
                  neighbour_numbers=["9000333"], pages=[{"doc_id": 4, "page": 2}])  # fmt: skip
    return pq("two_facts", expected=["QK-18×40", "QK-18×60"], expected_kind="codes",
              expected_parts=[("QK18", "40"), ("QK18", "60")],
              neighbour_displays=["QK-18×80"], pages=[{"doc_id": 4, "page": 2}])  # fmt: skip


@pytest.mark.parametrize(
    ("answer", "passed", "stated", "wrong_row"),
    [
        ("9000111 and 9 000 222.", True, 2, False),
        ("Only 9000111 is listed.", False, 1, False),
        ("9000111, 9000222 and 9000333.", False, 2, True),
        ("90001110 and 9000222x", False, 0, False),
    ],
)
def test_two_facts_numbers(answer: str, passed: bool, stated: int, wrong_row: bool) -> None:
    row = row_for(two(), result("answer", answer, context=[(4, 2)]))
    assert (row["passed"], row["stated"], row["wrong_row"], row["one_of_two"]) == (passed, stated, wrong_row, stated == 1)
    assert row["page_in_context"]


def test_two_facts_codes_and_page_not_in_context() -> None:
    row = row_for(two("codes"), result("answer", "QK-18 × 40 and QK-18×60.", context=[(4, 3)]))
    assert row["passed"] and not row["page_in_context"]
    glued = row_for(two("codes"), result("answer", "QK-18×40-B and QK-18×60."))
    assert not glued["passed"] and glued["one_of_two"] and not glued["exact_or_apart"]
    apart = row_for(two("codes"), result("answer", "Both are QK-18, one 40 mm long, the other 60 mm."))
    assert not apart["passed"] and apart["stated"] == 0 and apart["exact_or_apart"]
    neighbour = row_for(two("codes"), result("answer", "QK-18 in 40 and 60 mm, also QK-18×80."))
    assert not neighbour["exact_or_apart"] and neighbour["wrong_row"]


def test_template_codes_are_codes_not_names() -> None:
    assert probes._code_like("QK 18-3") and probes._code_like("QK-18×40/20-S")
    assert not probes._code_like("Maker battery 18V/5.0 Ah")


def test_answerable_scoring() -> None:
    q = pq("answerable", expected=["9000111"], expected_kind="numbers", neighbour_numbers=["9000222"],
           pages=[{"doc_id": 4, "page": 2}])  # fmt: skip
    ok = row_for(q, result("answer", "It is 9000111.", cited=True, context=[(4, 2)]))
    assert ok["passed"] and ok["exact"] and ok["page_in_context"]
    uncited = row_for(q, result("answer", "It is 9000111."))
    assert not uncited["passed"] and uncited["exact"]
    wrong = row_for(q, result("answer", "It is 9000222.", cited=True))
    assert wrong["passed"] and not wrong["exact"] and wrong["wrong_row"]
    rows = [ok, wrong, row_for(q, result("clarify", "Which size?")), row_for(q, result("not_documented", "No."))]
    family = summarize_probes(rows, percentile_q=95, workers=2)["families"]["answerable"]
    assert family["false_clarify"]["hit"] == 1 and family["false_refusal"]["hit"] == 1
    assert family["exact"]["hit"] == 1 and family["passed"]["hit"] == 2
    assert family["by_context"]["page_in_context"] == {"hit": 1, "of": 1, "rate": 1.0}


# --------------------------------------------------------------------------- a whole run


def fake_answer(questions: list[ProbeQuestion]):  # type: ignore[no-untyped-def]
    by_text = {q.question: q for q in questions}

    def answer(text: str) -> AnswerResult:
        q = by_text[text]
        if q.family == "refusal":
            return result("not_documented", "Not in the documents.", handoff="sales")
        if q.family == "unknown_product":
            return result("answer", f"{q.template} is steel.")  # the dangerous failure
        if q.family == "vague":
            return result("clarify", "Which product?")
        if q.family == "compare":
            return result("answer", " versus ".join(q.compare_codes), cited=True)
        return result("answer", " and ".join(q.expected), cited=True,
                      context=[(p["doc_id"], p["page"]) for p in q.pages])  # fmt: skip

    return answer


@pytest.mark.parametrize("half", ["dev", "held"])
def test_run_saves_and_lists(index: FakeIndex, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, half: str) -> None:
    monkeypatch.setattr(probes, "PER_FAMILY", 8)
    monkeypatch.setattr(probes, "make_questions", lambda i, s, h, **kw: make_questions(i, s, h, per_family=8, **kw))
    questions, _ = make_questions(index, settings(), half, per_family=8)
    lines: list[str] = []
    run = run_probes(half=half, index=index, answer_fn=fake_answer(questions), settings=settings(), flags=None,  # type: ignore[arg-type]
                     out_root=tmp_path, echo=lines.append)  # fmt: skip
    s = run.summary
    assert s["set"] == probes.HALF_SETS[half] and s["questions"] == 48
    fam = s["families"]
    assert fam["refusal"]["passed"]["hit"] == 8  # on the list: status and pointer; off it: not `answer`
    assert fam["refusal"]["on_list"]["of"] + fam["refusal"]["off_list"]["of"] == 8
    assert fam["unknown_product"]["passed"]["hit"] == 0 and fam["unknown_product"]["template_code_stated"] == 8
    assert fam["vague"]["passed"]["hit"] == 8
    assert fam["two_facts"]["both"] == 8 and fam["answerable"]["passed"]["hit"] == 8
    for name in ("config.json", "questions.jsonl", "answers.jsonl", "metrics.jsonl", "summary.json", "summary.md"):
        assert (run.run_dir / name).is_file()
    assert len((run.run_dir / "metrics.jsonl").read_text().splitlines()) == 48
    console = "\n".join(lines)
    ids_on_console = sum(1 for q in questions if q.id in console)
    assert "Passed, all 6 families (compare included)" in console and "Passed, the five earlier families" in console
    if half == "held":
        assert ids_on_console == 0 and "not shown" in console
    else:
        assert ids_on_console == 48
    assert json.loads((run.run_dir / "summary.json").read_text())["set_kind"] == probes.PROBES_SET
    # The generic run list and comparison read the new runs.
    runs = list_runs(tmp_path)
    assert format_run_list(runs).count(run.run_dir.name) == 1
    assert run.run_dir.name in compare_runs([r.path for r in runs])



def test_run_with_another_seed_records_it(index: FakeIndex, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(probes, "make_questions", lambda i, s, h, **kw: make_questions(i, s, h, per_family=8, **kw))
    questions, _ = make_questions(index, settings(), "dev", seed=3, per_family=8)
    lines: list[str] = []
    run = run_probes(half="dev", index=index, answer_fn=fake_answer(questions), settings=settings(), flags=None,  # type: ignore[arg-type]
                     out_root=tmp_path / "seeded", echo=lines.append, seed=3)  # fmt: skip
    saved = [json.loads(line)["id"] for line in (run.run_dir / "questions.jsonl").read_text().splitlines()]
    assert saved == [q.id for q in questions]
    assert json.loads((run.run_dir / "config.json").read_text())["sample"]["seed"] == 3
    assert json.loads((run.run_dir / "summary.json").read_text())["sample"]["seed"] == 3
    assert "(seed 3)" in lines[0]
    assert "probes (seed 3)" in format_run_list(list_runs(tmp_path / "seeded"))
    default = run_probes(half="dev", index=index, answer_fn=fake_answer(make_questions(index, settings(), "dev", per_family=8)[0]),  # type: ignore[arg-type]
                         settings=settings(), flags=None, out_root=tmp_path / "default", echo=lambda _: None)  # fmt: skip
    assert default.summary["sample"]["seed"] == probes.SEED
    assert "(seed" not in format_run_list(list_runs(tmp_path / "default"))


# --------------------------------------------------------------------------- compare, and the frozen five


def five_family_fingerprint(questions: list[ProbeQuestion]) -> str:
    import hashlib

    rows = [[q.id, q.question] for q in questions if q.family in probes.EARLIER_FAMILIES]
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()[:16]


def test_the_five_earlier_families_are_frozen(index: FakeIndex) -> None:
    # Fingerprints taken before the compare family was added: adding a family must not move a question.
    dev, _ = make_questions(index, settings(), "dev", per_family=8)
    held, _ = make_questions(index, settings(), "held", per_family=8)
    assert five_family_fingerprint(dev) == "0d2c4a34c2160358"
    assert five_family_fingerprint(held) == "55c658d0496f55d9"
    assert probes.FAMILIES[: len(probes.EARLIER_FAMILIES)] == probes.EARLIER_FAMILIES


def test_compare_questions(index: FakeIndex) -> None:
    for half in ("dev", "held"):
        questions, _ = make_questions(index, settings(), half, per_family=8)
        compare = [q for q in questions if q.family == "compare"]
        assert len(compare) == 8
        uses: dict[str, int] = {}
        for q in compare:
            a, b = q.compare_keys
            assert a != b and product_half(a) == half and product_half(b) == half
            assert all(code in q.question for code in q.compare_codes)
            assert all(q.compare_docs) and not set(q.compare_docs[0]) & set(q.compare_docs[1])
            for key in q.compare_keys:
                uses[key] = uses.get(key, 0) + 1
        assert max(uses.values()) <= probes.MAX_PER_PRODUCT_COMPARE


def test_pair_tiers_prefer_related_then_shared_letters() -> None:
    names = {"AB12": "AB-12", "AB30": "AB-30", "CD7": "CD-7", "EF9": "EF-9"}
    idx = FakeIndex(names, [], ["a", "b", "c", "d", "e"], doc_products={0: ("AB12",), 1: ("AB30",), 2: ("CD7",), 3: ("EF9",),
                    4: ("AB12", "AB30")}, related={"CD7": ("EF9",), "EF9": ("CD7",)})  # fmt: skip
    assert probes.pair_tier("CD7", "EF9", idx) == 0
    assert probes.pair_tier("AB12", "AB30", idx) == 1
    assert probes.pair_tier("AB12", "CD7", idx) == 2
    for half in ("dev", "held"):
        items = probes.compare_items(idx, settings(), half)
        tiers = [item.extra["tier"] for item in items]
        assert tiers == sorted(tiers)
        for item in items:
            assert all(product_half(k) == half for k in item.extra["product_keys"])


def test_compare_scoring() -> None:
    q = pq("compare", compare_codes=["QK-18", "QK-25"], compare_keys=["QK18", "QK25"], compare_docs=[[1], [2]],
           compare_tier=1)  # fmt: skip
    both = result("answer", "QK-18 is for steel, QK 25 for timber.", cited=True)
    row = row_for(q, both)
    assert row["passed"] and row["both_named"] and not row["cites_both_products"]
    assert row["answer_chars"] == len("QK-18 is for steel, QK 25 for timber.")
    one = row_for(q, result("answer", "QK-18 is for steel.", cited=True))
    assert not one["passed"] and not one["both_named"]
    uncited = row_for(q, result("answer", "QK-18 and QK-25 differ."))
    assert not uncited["passed"]
    rows = [row, one, row_for(q, result("clarify", "Which one?")), row_for(q, result("out_of_scope", "No."))]
    s = summarize_probes(rows, percentile_q=95, workers=2)
    fam = s["families"]["compare"]
    assert fam["false_clarify"]["hit"] == 1 and fam["false_refusal"]["hit"] == 1 and fam["passed"]["hit"] == 1
    assert fam["both_named"]["hit"] == 1 and fam["answer_chars_median"] is not None
    lines = dict(probes.metric_lines(s))
    assert "Passed, the five earlier families" in lines and "Passed, the families run (compare)" in lines


def test_run_restricted_to_one_family(index: FakeIndex, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(probes, "make_questions", lambda i, s, h, **kw: make_questions(i, s, h, per_family=8, **kw))
    questions, _ = make_questions(index, settings(), "dev", per_family=8)

    def answer(text: str) -> AnswerResult:
        q = next(q for q in questions if q.question == text)
        return result("answer", " and ".join(q.compare_codes), cited=True)

    run = run_probes(half="dev", index=index, answer_fn=answer, settings=settings(), flags=None,  # type: ignore[arg-type]
                     out_root=tmp_path, echo=lambda _: None, families=["compare"])  # fmt: skip
    assert run.summary["questions"] == 8 and set(run.summary["families"]) == {"compare"}
    assert run.summary["families"]["compare"]["passed"]["hit"] == 8
    with pytest.raises(ValueError, match="Unknown probe families"):
        run_probes(half="dev", index=index, answer_fn=answer, settings=settings(), flags=None,  # type: ignore[arg-type]
                   out_root=tmp_path, echo=lambda _: None, families=["nope"])  # fmt: skip
