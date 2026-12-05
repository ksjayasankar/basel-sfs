# Technical report — SFS Product Knowledge Assistant, `team name`

> **Draft, offered to the teammates who own the report.** Written in the build session from `docs/state.md`; every number is from a saved run, the results from the closing run of 5 December (08:29 to 08:42, commit `d4ae53b`). To use it: copy it over `technical_report.md` in the repository root and change the picture link from `flow.svg` to `docs/flow.svg`. The header fields are still to be filled.

- **Challenge partner:** SFS
- **Challenge:** SFS Product Knowledge Assistant - Trusted answers from technical product documentation
- **Event:** On-site Basel
- **Team:** `team name` — `member`, `member`, `member`
- **Demo:** `link to video`

## 1. Summary

SFS gave the teams 819 files of technical documentation on flat roof fastening products. Questions in German, English, French or Italian must be answered with the document and page the answer comes from, and the assistant must say so when the documents do not hold the answer.

Our assistant is a search pipeline with exactly one call to Apertus v1.5 70B [1] per question. The documents are prepared once: pages are parsed, Apertus labels each document and transcribes pages without a text layer, and a registry of products and article numbers is built next to a hybrid index. Per question, code finds product codes and article numbers, re-ranked search pools fill the context (8 pages by default), and Apertus returns JSON with reasoning, status (answer, not documented, out of scope, ask back), answer and pages used. Code then drops citations to pages outside the context, checks numbers against the cited pages, replaces internal document ids by titles and removes product codes the model put into an ask-back.

Final configuration (0.6B re-ranker, 8 context pages; closing run of 5 December): status right for 9 of 10 training questions, 23 of 28 must-have facts, expected page cited for 3 of 6; on 10 extra questions 3 answers agree with the SFS-reviewed answer, 5 partly, 2 disagree; 80 of 80 table lookups right; 107 of 120 rule-made probe questions on the development half and 107 of 120 on the held-out half. The 5 test questions, measured once after everything was frozen: status right 5 of 5, 10 of 15 must-have facts, expected source cited for 0 of 3. On 30 questions that teammates wrote on their own, also measured once after the freeze: status right 24 of 30, 56 of 81 must-have facts. Median response time: 5.8 s on the training set, 6.0 s on the test set; half an hour later the same training set took 7.9 s, because the Apertus call took 5.8 s where it had taken 4.1 s. The spec's goal of under 5 s is not met.

## 2. Architecture

![Architecture: indexing time and question time](flow.svg)

The picture is `docs/flow.svg`; `docs/flow.md` describes each box with its source file.

**Indexing time** (`uv run sfs ingest`, once per document set; each step caches its results):

1. **Parse.** Docling [2] reads the PDFs page by page; Word, Excel, PowerPoint and transcripts have their own readers. 8,258 PDF pages were read; 5,837 pages were kept and 2,614 dropped as other languages than DE, EN, FR, IT.
2. **Image pages.** Pages with almost no text, and 135 with a broken font encoding, go to Apertus as images (648 pages). Native text wins where usable.
3. **Labels.** One Apertus call per document: title, type, products, version, date, languages, summary.
4. **Registry.** 463 products and 789 article numbers from file names, tables and labels; on conflict the product sheet wins. It also records each product's own documents.
5. **Index.** Every page gets an identity line (title, type, products, version) and is embedded. 649 documents, 5,780 pages (460 with vision text), 40 MB (SQLite, NumPy vectors, BM25).

**Question time** (`pipeline.answer`, behind `sfs ask`, `batch`, `eval` and `serve`):

1. **Read the question** (code): language, product codes in any spelling, article numbers, sizes.
2. **Hybrid search:** a glossary of 457 terms adds English search terms. Three pools: pages of each named product, pages holding a named article number, and a broad pool of vectors and BM25 fused by reciprocal rank [4].
3. **Re-rank:** each pool separately, with Qwen3-Reranker-0.6B (the 4B is one setting away), plus small bonuses for document type and newest edition.
4. **Context** (code): the registry's page for a named number first, then the best page of each named product's own data sheet, then top pages per pool, filled to 8 pages; guaranteed pages and whole short documents can add more, under a cap of 12,000 tokens. Table rows holding a named article number or sized code are found in code and put in an evidence block before the pages.
5. **One Apertus call** with an enforced JSON schema (section 3).
6. **Checks after the call** (code): cited pages not in the context are dropped; an answer with no valid citation left gets the one retry, then a fixed refusal; numbers of three or more digits not on a cited page set confidence to low; an internal document id in the answer text is replaced by the document's title; product codes that the model lists in an ask-back and that the question did not name are removed; refusals get a handoff pointer (web shop, calculation service, technical support).
7. **Streaming:** `POST /ask/stream` sends stage events, the draft answer while it is written, then the checked reply; the UI marks the draft as unchecked.

**Where it ran.** Apertus: the event's CSCS / Keera gateway. Embedding and re-ranking: our model server, on a rented GPU (private Hugging Face Space, A10G, 24 GB) and, on 5 December, also on the laptop itself (parts of the measuring round ran that way). Everything else, including the HTTP API (on 127.0.0.1, no question logging) and the React UI, on a laptop with 16 GB of memory.

**Interfaces for integration.** `POST /ask` and `POST /ask/stream` take a question and return status, answer, sources (document, page, address of the page image) and the response time; `sfs batch` takes XLSX, CSV or JSONL and writes XLSX and JSONL with answer, sources, status, confidence and response time, one question at a time so that the times are honest. Every default is one line in `config/settings.yaml`.

### Target architecture (mandatory)

**On-premise (a) is the target. Tried: everything except Apertus itself on one laptop, with no GPU and no outside call but the Apertus endpoint. Not tried: Apertus on own hardware. Air-gapped (b): the same, plus offline installation; not tried. Sovereign Swiss cloud (c): not claimed.**

- **What the laptop run showed (5 December, Apple M2 Pro, 16 GB):** the model server started from local model files with the Hub switched off (`HF_HUB_OFFLINE=1`) and served the whole pipeline. On the training set it gave the same scores as the GPU (status 9 of 10, 23 of 28 facts); the median answer took 15.0 seconds instead of 6.3, the difference being the re-ranker (7.9 seconds against 1.3).

- **Models:** Apertus v1.5 70B, `google/embeddinggemma-2`, `Qwen/Qwen3-Reranker-0.6B` (default) and `-4B` (by setting) [3], all with downloadable weights under Apache-2.0 (model cards checked on 5 December 2026; the Apertus weights are gated behind an access request).
- **Run-time calls:** two endpoints set in `.env`: an OpenAI-compatible chat endpoint for Apertus and our model server. Nothing else; the UI's three.js is a local copy.
- **To move for on-premise:** Apertus 70B on own GPUs behind an OpenAI-compatible API with JSON schema output; the model server on a local machine (one container or one Python command, one address in `.env`; CUDA, Apple MPS and CPU are supported; the response times we report are from the A10G); index and page images on local disk.
- **For air-gapped, also:** weights and packages copied in beforehand. The Space image already fetches weights at build time and runs with `HF_HUB_OFFLINE=1`.
- **Swiss cloud:** Apertus was reached through the CSCS / Keera gateway; we did not verify where the inference runs. The helper GPU was a rented Hugging Face Space, not a Swiss cloud and not a place for SFS's own data beyond this event; it stood in for an on-premise server. Moving the model server to a Swiss GPU host would need no code change (one container, one address in `.env`); not tried.

| Dependency | Build time | Run time |
|---|---|---|
| Apertus endpoint | image pages, labels | one call per question |
| Model server (rented GPU, or the laptop) | embedding all pages (about 4 min on the A10G) | one embedding, one re-rank per question |
| Hugging Face Hub, PyPI, npm | weights, packages (npm only to rebuild the UI) | none |

## 3. Use of Apertus

- **Model:** Apertus v1.5 70B, gateway id `apertus-v1-5-70b` (non-thinking).
- **How it is used:** inference only, one call per question. A second call happens only when a reply with status "answer" cites no page from the context: one retry with a note that a citation is required. A reply cut off at the 700-token limit is retried once with a higher limit; network errors are retried with backoff.
- **Where it runs:** the event's hosted endpoint (CSCS / Keera gateway).

**Prompt.** The system prompt names no product: a role line; nine rules (use only the pages; "not documented" with a handoff entry when they lack the answer; "out of scope"; ask back when product, substrate or thickness is missing; say so when a product is not documented for the use asked; copy numbers exactly; prefer the newest edition; cite only supporting pages; answer a comparison, or the question which product suits a use, from what the pages state about each item even if no page compares them); how to read the evidence block; the output fields; the handoff pointers; reading conventions. The user message holds the evidence block, the context (documents as XML with short ids D1, D2 and their pages), the answer language and the question.

**Schema.** Reasoning (at most 40 words: what the question names, and which document, page and row the answer rests on), status, handoff id, answer, used pages (document id and page), confidence. The gateway writes keys in alphabetical order, so the fields carry letter prefixes (`a_reasoning` to `f_confidence`) to put reasoning first: the model locates the row before it writes the answer. On 14 fixed contexts, 12 runs each, correct replies went from 84 to 101 of 168; two table questions got worse.

**Settings.** Temperature 0, thinking off. This does not make the gateway repeat itself: with an identical prompt 5 of 10 answers came back word for word the same, with the same scores.

**Other models.** Apertus also transcribes image pages and labels documents at indexing time, and is the judge in evaluation (one yes or no per fact; agreement with reviewed answers). The judge is thus the model that writes the answers; no other judge was tested. EmbeddingGemma 2 (768 dimensions) embeds pages and questions. Qwen3-Reranker-0.6B scores pages against the question; the 4B model is an option.

## 4. Evaluation

**Sets.**

- **Training set:** 10 SFS questions, 6 expecting a refusal or ask-back. Scored: status, 28 must-have facts (judged one by one), must-not statements, expected page (6 questions). Looked at all day; it guards against losses only.
- **Extra set:** 10 answerable SFS questions with expert-reviewed answers; the judge says agrees, partly or disagrees.
- **Lookup check:** 80 questions made from the registry with a fixed seed, three seeds in all (product of an article number and the reverse, four languages), exact match in code. Saturated; it guards against losses in table reading.
- **Probe questions:** made by rule from index and registry, scored in code. Two halves of 120, six families of 20: refusal kinds (some not named in the prompt), made-up product codes, vague questions, two facts in one question, answerable twins to catch over-caution, and comparisons of two products. The halves share no wording, product or value; of the held-out half only totals are read, and it decides a change once.
- **Team set:** 30 questions in English with expected answers, must-have and must-not facts, written by teammates from the documents without sight of the pipeline's settings: 6 on table cells the source leaves empty (the value of the row above applies), 9 single values, 5 lists of fitting products, 5 that expect no answer, 5 that expect a question back. It reached the build session after the freeze and was run once.
- **Checks over saved runs:** 9 checks in code, such as an internal id in the answer, codes in an ask-back, numbers on no cited page.

**Final configuration** (0.6B re-ranker with pages cut to 512 tokens, 8 pages, nine prompt rules, two repairs). Closing run of 5 December, 08:29 to 08:42, model server on the A10G, commit `d4ae53b`, no failed question:

| Set | Result |
|---|---|
| Training | status 9 of 10; must-have 23 of 28; must-not 1; expected page in context 4 of 6, cited 3 of 6 |
| Training, time | median 5.8 s, 95th percentile 6.9 s (embedding the question 0.4 s, re-rank 1.3 s, answer call 4.1 s) |
| Extra | 3 agree, 5 partly, 2 disagree; median 7.4 s |
| Lookup (seed 3) | 80 of 80, 20 of 20 in each language; registry page cited 80 of 80 |
| Probes, development half | 107 of 120; per family of 20: refusal 20, made-up code 20, vague 15, two facts 19, answerable 20, comparisons 13 |
| Probes, held-out half (read once, same settings, model server on the laptop) | 107 of 120: refusal 20, made-up code 20, vague 12, two facts 20, answerable 20, comparisons 15 |
| Test set, 5 questions (measured once, after the freeze) | status 5 of 5; must-have 10 of 15; must-not 0; expected document in context 2 of 3, cited 0 of 3; median 6.0 s |
| Team set, 30 questions in English written by teammates (measured once, after the freeze) | status 24 of 30; must-have 56 of 81; must-not 3; expected document in context 19 of 20, cited 14 of 20; median 8.6 s |
| Checks, held-out runs | ask-back naming a product code 0 of 12 (5 of 13 without the repair); internal id 0 of 120; number on no cited page 0 of 63 answers |

Two default runs on 100 identical probe questions differed in 4 results (2 gained, 2 lost, no family by more than 1): that is the noise a change must beat. It was measured with the 4B re-ranker and not again with the 0.6B.

**Tried and rejected.** Feature flags, one run each (4 December, when the 4B re-ranker was the default):

| Configuration | Status | Facts of 28 | Extra | Lookup | Median s |
|---|---|---|---|---|---|
| 4B re-ranker (the default then) | 9 | 23 | 4, 4, 2 | 78 | 17.2 |
| 0.6B re-ranker | 8 | 22 | 3, 5, 2 | 79 | 7.9 |
| 0.6B, pages cut to 512 tokens | 9 | 23 | 3, 5, 2 | not run | 8.8 |
| no re-ranker | 8 | 18 | 3, 4, 3 | 77 | 8.1 |
| no BM25 | 9 | 22 | 3, 4, 3 | 77 | 11.8 |
| overview page pinned | 9 | 24 | 3, 6, 1 | not run | 15.2 |
| question translated for search | 9 | 23 | 3, 5, 2 | not run | 16.8 |

Only the loss without a re-ranker is clear; the rest is within noise.

*Faster re-ranker* (0.6B, pages cut to 512 tokens, fresh runs on 5 December): status 9 of 10, 23 of 28 facts, extra 4, 4, 2, lookup 80 of 80, median 6.3 s against 12.8 s for the 4B in the same hour. It found the expected page once less (in context 4 of 6, cited 3 of 6). It met all seven pass rules and is the default since 5 December.

*Pinned overview page* with the faster re-ranker: 19 of 28 facts in two runs; with that page first, two answers shrank to one sentence. Dropped.

*Measuring round of 5 December.* Each change was run against the default of the same hour on the development probes, under a pass rule written before the run (no family more than 1 lower, total not more than 1 lower, a named gain where one was claimed):

| Change | Net of 120 | Verdict |
|---|---|---|
| reasoning instruction in parts | 0 (vague 5 lower) | rejected |
| general wording for the facts to add | 1 lower; with the other changes, vague 2 lower | rejected |
| evidence block after the context | 3 lower | rejected |
| closing reminder of the rules | 3 lower | rejected |
| rule 9 (comparisons, "which product suits") | 3 higher (comparisons 13 to 16) | adopted |
| two repairs in code (ids, codes in ask-backs) | checks only | adopted |
| two fixes in reading sizes from a question | 13 touched probes: 3 gained, 0 lost | adopted |

Rule 9 with the two repairs was then read once on the held-out half: 104 to 107 of 120, comparisons 12 to 15, no family lower. Its guards passed: training status 9 of 10 and 22 of 28 facts (one fewer than the default's 23 in that hour; the closing run gave 23), extra 3, 5, 2, lookup 80 of 80 against 79.

**Against overfitting.** A change must name a failure class, not a question, and nothing from a practice set enters prompt, code or settings. Rule-made questions in two halves widen the base; a change is compared question by question with the default of the same hour, under a pass rule written before the run, and decided once on the held-out half. The 5 test questions decide nothing. An independent review found the prompt fitted to training questions in two places (the reasoning instruction and the examples of facts to add); each got a general replacement that was measured like any other change; both lost on the probes (table above), so the two places stand as the review found them.

**Status.** Version 1 was frozen on 5 December at 08:42, after the closing run and the one measurement of the test set (git tag `v1-frozen`). Every number above is version 1's.

**Version 2 (5 December, 09:20 to 10:45): one change in behaviour.** For 144 sized product codes of 15 products, a catalogue in the document set gives another article number than the product's own data sheet, on which the registry rests. Version 1 showed the model every such row; asked for the article number, it named only the data sheet's number in 10 of 24 questions made by rule, both numbers in 12 and only the catalogue's in 2. Version 2 shows one row per such document and marks it as another edition (`answer.evidence_conflict_rows: one_per_doc`): 24 of 24 name only the data sheet's number. Held-out probes, read once: 107 of 120, as for version 1 (vague 13, comparisons 14). Lookup 80 of 80; extra set 3, 5, 2. Connections to the gateway and the model server are kept open between questions (0.13 s and 0.04 s saved per question). The test set was not run on version 2.

*How it was measured, and what failed.* The gateway does not return the same answer for the same request at temperature 0: of 10 training answers, 4 to 5 are word for word the same between two runs of identical code, and one training question moves between a full answer (3 of 3 facts) and "not documented". Four runs of version 1 in one morning gave 23, 23, 26 and 25 of 28 training facts. Our guard written beforehand (training facts not more than 1 below the default of the same hour) was therefore narrower than the noise, and version 2 failed it by the letter (21 against 25). We then recorded, without calling the model, the request for every question with and without the setting: it differs for 2 of 10 training questions (scores unchanged), 2 of 30 team questions (one from 0 of 2 facts to 2 of 2, one unchanged) and 2 of 120 development probes (both pass either way); the questions that lost facts get identical requests. On that evidence, and with the project owner's agreement, the setting went on to the held-out read above, which it passed. Rejected the same morning: a stricter rule for filling empty table cells (it failed the same guard together with two other settings, takes the pack size from 41 table rows and fills 146 cells that nobody checked) and a prompt rule that prefers the registry's row (not measured on its own).


## 5. Data

- **What:** the SFS dataset, 819 files (1.05 GB zip): PDF, Word, Excel and PowerPoint documents and video transcripts, from the event's download link; personal and commercial data blacked out by SFS. 651 files were parsed, 167 skipped by folder rules, 1 duplicate. Plus the practice questions in `practice_set/`.
- **Conditions:** Hack Apertus use only; any other use needs written approval of SFS. No documents, extracted text or embeddings in the repository; all copies deleted after the event.
- **How we keep to it:** git ignores all of `data/` (documents, text, page images, index, eval runs, screenshots) and stray `*.npy`, `*.db` and `answers*` files; secrets stay in the ignored `.env`. Page text leaves the laptop only to the Apertus gateway and our private model server. After the event the copies are deleted and the GPU Space paused or deleted.
- **Personal data, human subjects:** none used.

## 6. Limitations

- **Response time:** median 5.8 s (training set) and 6.0 s (test set) with the model server on an A10G; goal under 5 s not met. The answer call takes 4.1 to 4.5 s, re-ranking 1.3 s. The time follows the load on the Apertus gateway: with the same code, the training set took 7.9 s half an hour later (answer call 5.8 s), and the team set 8.6 s (answer call 6.9 s). With the model server on the laptop: about 15 s.
- **Test set:** a third of the must-have facts is missing (10 of 15), and the expected source document was cited for none of the 3 questions that name one (it was in the context for 2). We did not read the test questions, so the cause is unknown. On the training set the expected page is cited for 3 of 6.
- **Vague questions:** the ask-back comes in 15 of 20 (development) and 12 of 20 (held-out) probes, and in 1 of the 5 team questions that expect one; in the rest the assistant answers for a product that search returned, or gives the values for each case.
- **Comparisons:** 13 of 20 and 15 of 20 probes pass; the pass rule checks status and citations, not the content of the comparison.
- **Image pages (M6 not passed):** of ten table cells transcribed by Apertus, 1 was right; prose is fine. Such pages are marked in the context.
- **Wrong use:** one training question gets values for a substrate the product is not meant for. When registry and catalogue disagree, answers often name both numbers.
- **Tables:** some narrow table columns are merged in parsing; 607 table rows are not tied to a product. Where the source leaves a cell empty because the value of the row above applies, the answer is often wrong: 3 of 6 such team questions were fully right. Causes found: two columns merged in parsing (a thread length then stands where the pack size belongs), a header shifted by one column, and a catalogue with other values than the data sheet (only the last is addressed, in version 2).
- **Lists:** asked which products fit a use, the assistant names some and not all: none of 5 such team questions got the full list (15 of 24 expected names), and one answer named a product that does not belong.
- **Evaluation and stability:** 10 plus 10 plus 5 SFS questions, the rest made by rule; Apertus judging itself; neither wording nor, for some questions, the kind of reply is reproducible at temperature 0 (see version 2 above); noise measured with the 4B re-ranker only. An independent review listed 11 faults of the probe measure (for example, an answerable probe passes on status and citation alone); two passes it found false would put a run 2 lower. The prompt keeps two places that a review called fitted to training questions. What stands first in the context changes answer length, a known effect of position in long contexts [5].
- **Load and operation:** four jobs at once on the model server made a re-rank take about 17 s; the Space sleeps after 30 idle minutes and takes up to about 5 minutes to wake. On 5 December the gateway refused calls with a valid key for about two minutes, and the venue's network could not reach the rented GPU for about an hour (the model server on the laptop took over). The client retries; an outage of minutes fails the question (the UI offers a retry).
- **Not tested:** SFS's own final list of questions, on-premise or air-gapped installation, Apertus on own hardware, several users at once.

## 7. Reproducibility

**Hardware.** A laptop with 16 GB of memory, an A10G (24 GB) for the model server, the Apertus gateway. Python 3.12 through `uv`.

**Commands** (details in `README.md`). Everything on one machine, two terminals; checked on a fresh clone on 5 December (Apple M2 Pro, 16 GB, no GPU):

```bash
uv sync --extra server && cp .env.example .env   # fill in LLM_NAME, LLM_BASE_URL, LLM_API_KEY, MODEL_SERVER_TOKEN
uv run --env-file .env python -m model_server.app  # terminal 1: search model and re-ranker
uv run sfs ingest                    # terminal 2, once: documents in data/raw/ as delivered
uv run sfs ask "..."                 # --trace shows the pages
uv run sfs serve                     # API and UI at http://127.0.0.1:8000/
uv run sfs batch questions.xlsx --out answers.xlsx   # a list of questions: answers, sources, times
uv run sfs eval --set train          # also extra, lookup, probes
uv run pytest -q                     # unit tests, no services needed
```

On that clone: model server ready in 20 s, one cited answer in 14.4 s, 1,288 tests passed and 1 skipped (it needs the documents). With a GPU for the two helper models (`src/model_server/deploy_space.py`, or the same server on own hardware) an answer takes about 6 s.

**Seeds.** Lookup: `eval.lookup_seed` 1 (default), 2 and 3 (the closing run used 3). Probes: seed 20261205 (fingerprints of both halves in `docs/state.md`). Answers and judge at temperature 0. Each eval run is saved under `data/eval/` with its configuration and commit.

**Build time.** Parsing the 819 files: 11 minutes on the laptop (3.0 s per page with the table model, 0.28 s with the model-free reader, several files at once). Embedding all pages: about 4 minutes on the A10G. The Apertus steps of the build (648 image pages, 651 labels) were not timed in one piece.

**Code.** Version 1's results are from commit `d4ae53b` (tag `v1-frozen` adds documents only). Version 2 is the branch head; `--flags answer.evidence_conflict_rows=all,llm.keepalive_s=5,model_server.keepalive_s=5` gives version 1's behaviour. 1,317 Python tests pass; the React UI has 146 tests.

**Disclosure.** Code and documents were written with AI coding assistants: Claude Fable 5.2 as orchestrator, Claude Opus as coders, Claude Sonnet for installing tools. They are not part of the running system, which calls only the models named in section 3. The first version of the team's browser UI (`src/ui/`) had canned demo answers as a frontend aid; they were used for no demo and no score, and the shipped UI (`src/ui-react/`) has no mock mode.

## License

Creative Commons Attribution 4.0 (CC-BY-4.0). All HackApertus projects are open-sourced. The code is under Apache-2.0 (`LICENSE`).

## References

1. Swiss AI Initiative. Apertus v1.5 model family. huggingface.co/swiss-ai/Apertus-v1.5-70B.
2. Docling, document conversion toolkit. github.com/docling-project/docling.
3. `google/embeddinggemma-2`, `Qwen/Qwen3-Reranker-4B`, `Qwen/Qwen3-Reranker-0.6B`: model cards on Hugging Face.
4. Cormack, Clarke, Büttcher. Reciprocal Rank Fusion outperforms Condorcet and individual rank learning methods. SIGIR 2009.
5. Liu et al. Lost in the Middle: How Language Models Use Long Contexts. TACL 2024.
6. Project documents: `docs/PRD.md`, `docs/flow.md`, `docs/flow.svg`, `docs/decisions.md`, `docs/state.md`.
