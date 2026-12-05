# Technical report — SFS Product Knowledge Assistant, `team name`

> **Draft, offered to the teammates who own the report.** Written in the build session from `docs/state.md` on 5 December; every number is from a saved run. To use it: copy it over `technical_report.md` in the repository root and change the picture link from `flow.svg` to `docs/flow.svg`. The numbers of the final run and the header fields are still to be filled.

- **Challenge partner:** SFS
- **Challenge:** SFS Product Knowledge Assistant - Trusted answers from technical product documentation
- **Event:** On-site Basel
- **Team:** `team name` — `member`, `member`, `member`
- **Demo:** `link to video`

## 1. Summary

SFS gave the teams 819 files of technical documentation on flat roof fastening products. Questions in German, English, French or Italian must be answered with the document and page the answer comes from, and the assistant must say so when the documents do not hold the answer.

Our assistant is a search pipeline with exactly one call to Apertus v1.5 70B [1] per question. The documents are prepared once: pages are parsed, Apertus labels each document and transcribes pages without a text layer, and a registry of products and article numbers is built next to a hybrid index. Per question, code finds product codes and article numbers, re-ranked search pools fill the context (8 pages by default), and Apertus returns JSON with reasoning, status (answer, not documented, out of scope, ask back), answer and pages used. Code then drops citations to pages outside the context and checks numbers against the cited pages.

Default configuration (4B re-ranker, 8 context pages): status right for 9 of 10 training questions, 23 of 28 must-have facts, expected page cited for 4 of 6; on 10 extra questions 4 answers agree with the SFS-reviewed answer, 4 partly, 2 disagree; 78 of 80 table lookups right; 91 and 93 of 100 rule-made probe questions in two runs. Median response time on the training set: 12.8 s. The spec's goal of under 5 s is not met.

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
6. **Checks after the call** (code): cited pages not in the context are dropped; an answer with no valid citation left gets the one retry, then a fixed refusal; numbers of three or more digits not on a cited page set confidence to low; refusals get a handoff pointer (web shop, calculation service, technical support).
7. **Streaming:** `POST /ask/stream` sends stage events, the draft answer while it is written, then the checked reply; the UI marks the draft as unchecked.

**Where it ran.** Apertus: the event's CSCS / Keera gateway. Embedding and re-ranking: our model server, on a rented GPU (private Hugging Face Space, A10G, 24 GB) and, on 5 December, also on the laptop itself. Everything else, including the HTTP API (on 127.0.0.1, no question logging) and the React UI, on a laptop with 16 GB of memory.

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

**Prompt.** The system prompt names no product: a role line; eight rules (use only the pages; "not documented" with a handoff entry when they lack the answer; "out of scope"; ask back when product, substrate or thickness is missing; say so when a product is not documented for the use asked; copy numbers exactly; prefer the newest edition; cite only supporting pages); how to read the evidence block; the output fields; the handoff pointers; reading conventions. The user message holds the evidence block, the context (documents as XML with short ids D1, D2 and their pages), the answer language and the question.

**Schema.** Reasoning (at most 40 words: what the question names, and which document, page and row the answer rests on), status, handoff id, answer, used pages (document id and page), confidence. The gateway writes keys in alphabetical order, so the fields carry letter prefixes (`a_reasoning` to `f_confidence`) to put reasoning first: the model locates the row before it writes the answer. On 14 fixed contexts, 12 runs each, correct replies went from 84 to 101 of 168; two table questions got worse.

**Settings.** Temperature 0, thinking off. This does not make the gateway repeat itself: with an identical prompt 5 of 10 answers came back word for word the same, with the same scores.

**Other models.** Apertus also transcribes image pages and labels documents at indexing time, and is the judge in evaluation (one yes or no per fact; agreement with reviewed answers). The judge is thus the model that writes the answers; no other judge was tested. EmbeddingGemma 2 (768 dimensions) embeds pages and questions. Qwen3-Reranker-4B scores pages against the question; the 0.6B model is an option.

## 4. Evaluation

**Sets.**

- **Training set:** 10 SFS questions, 6 expecting a refusal or ask-back. Scored: status, 28 must-have facts (judged one by one), must-not statements, expected page (6 questions). Looked at all day; it guards against losses only.
- **Extra set:** 10 answerable SFS questions with expert-reviewed answers; the judge says agrees, partly or disagrees.
- **Lookup check:** 80 questions made from the registry with a fixed seed (product of an article number and the reverse, four languages), exact match in code. Saturated; it guards against losses in table reading.
- **Probe questions:** made by rule from index and registry, scored in code. Two halves of 100, five families of 20: refusal kinds (some not named in the prompt), made-up product codes, vague questions, two facts in one question, and answerable twins to catch over-caution. The halves share no wording, product or value; of the held-out half only totals are read. A sixth family (comparisons) was being added.
- **Checks over saved runs:** 9 checks in code, such as an internal id in the answer, codes in an ask-back, numbers on no cited page.

**Current default** (4B re-ranker, 8 pages):

| Set (run) | Result |
|---|---|
| Training (5 Dec, 01:21) | status 9 of 10; must-have 23 of 28; must-not 2; expected page in context 5 of 6, cited 4 of 6 |
| Training, time | median 12.8 s, 95th percentile 15.6 s (re-rank 6.7 s, answer call 6.2 s); closing run of 4 Dec: 17.2 s and 24.0 s |
| Extra (closing run) | 4 agree, 4 partly, 2 disagree; reviewed page cited 2 of 10; median 15.0 s |
| Lookup (closing run) | 78 of 80; registry page cited 80 of 80 |
| Probes, development half (two runs) | 91 and 93 of 100; per family of 20: refusal 18 and 19, made-up code 20 and 20, vague 17 and 18, two facts 16 and 16, answerable 20 and 20 |
| Checks, training run | ask-back naming a product code 1 of 1; internal id 0 of 10; number on no cited page 0 of 5 |

Two default runs on 97 identical probe questions differed in 2 results: that is the noise a change must beat.

**Tried and rejected.** Feature flags, one run each (4 December):

| Configuration | Status | Facts of 28 | Extra | Lookup | Median s |
|---|---|---|---|---|---|
| default (4B re-ranker) | 9 | 23 | 4, 4, 2 | 78 | 17.2 |
| 0.6B re-ranker | 8 | 22 | 3, 5, 2 | 79 | 7.9 |
| 0.6B, pages cut to 512 tokens | 9 | 23 | 3, 5, 2 | not run | 8.8 |
| no re-ranker | 8 | 18 | 3, 4, 3 | 77 | 8.1 |
| no BM25 | 9 | 22 | 3, 4, 3 | 77 | 11.8 |
| overview page pinned | 9 | 24 | 3, 6, 1 | not run | 15.2 |
| question translated for search | 9 | 23 | 3, 5, 2 | not run | 16.8 |

Only the loss without a re-ranker is clear; the rest is within noise.

*Faster re-ranker, a separate configuration* (0.6B, pages cut to 512 tokens, fresh runs on 5 December): status 9 of 10, 23 of 28 facts, extra 4, 4, 2, lookup 80 of 80, median 6.3 s against 12.8 s for the default in the same hour. It found the expected page once less (in context 4 of 6, cited 3 of 6). It met all seven pass rules; whether it becomes the default was still open at the time of writing.

*Pinned overview page* with the faster re-ranker: 19 of 28 facts in two runs; with that page first, two answers shrank to one sentence. Dropped.

**Against overfitting.** A change must name a failure class, not a question, and nothing from a practice set enters prompt, code or settings. Rule-made questions in two halves widen the base; a change is compared question by question with the default of the same hour, under a pass rule written before the run, and decided once on the held-out half. The 5 test questions decide nothing. An independent review found the prompt fitted to training questions in two places (the reasoning instruction and the examples of facts to add); each has a general replacement that is measured like any other change.

**Status.** The measuring round of five prompt changes and two repairs in code is still running; until it ends all of them are off and the default above is unchanged.

## 5. Data

- **What:** the SFS dataset, 819 files (1.05 GB zip): PDF, Word, Excel and PowerPoint documents and video transcripts, from the event's download link; personal and commercial data blacked out by SFS. 651 files were parsed, 167 skipped by folder rules, 1 duplicate. Plus the practice questions in `practice_set/`.
- **Conditions:** Hack Apertus use only; any other use needs written approval of SFS. No documents, extracted text or embeddings in the repository; all copies deleted after the event.
- **How we keep to it:** git ignores all of `data/` (documents, text, page images, index, eval runs, screenshots) and stray `*.npy`, `*.db` and `answers*` files; secrets stay in the ignored `.env`. Page text leaves the laptop only to the Apertus gateway and our private model server. After the event the copies are deleted and the GPU Space paused or deleted.
- **Personal data, human subjects:** none used.

## 6. Limitations

- **Response time:** default median 12.8 to 17.2 s; goal under 5 s not met. The 4B re-rank takes about 6.7 s, the answer call 4 to 12 s depending on gateway load.
- **Image pages (M6 not passed):** of ten table cells transcribed by Apertus, 1 was right; prose is fine. Such pages are marked in the context.
- **Ask-backs list product codes** against the rule (about a third of the ask-backs on the probes); **internal ids** ("D1") reached answers in 18 of about 40 saved runs. Repairs in code exist, off until measured.
- **Two values in one question:** 4 of 20 probes miss one value or both, with the right page in the context.
- **Comparisons:** a first run of the new family (20 questions, made while it was built) passed 13 of 20; 6 were refused.
- **Wrong use:** one training question gets values for a substrate the product is not meant for. When registry and catalogue disagree, answers often name both numbers.
- **Sizes written as a range** are not read as a size (2 of 80 lookups). Some narrow table columns are merged in parsing; 607 table rows are not tied to a product.
- **Evaluation and stability:** 10 plus 10 questions, Apertus judging itself, wording not reproducible at temperature 0. What stands first in the context changes answer length, a known effect of position in long contexts [5].
- **Load:** four jobs at once on the model server made a re-rank take about 17 s; the Space sleeps after 30 idle minutes and takes up to about 5 minutes to wake. On 5 December the gateway refused calls with a valid key for about two minutes; the client retries such a refusal, but an outage of minutes fails the question (the UI offers a retry).
- **Not tested:** the hidden SFS set, on-premise or air-gapped installation, several users at once.

## 7. Reproducibility

**Hardware.** A laptop with 16 GB of memory, an A10G (24 GB) for the model server, the Apertus gateway. Python 3.12 through `uv`.

**Commands** (details in `README.md`):

```bash
uv sync && cp .env.example .env      # LLM_NAME, LLM_BASE_URL, LLM_API_KEY, MODEL_SERVER_URL, MODEL_SERVER_TOKEN
uv run sfs smoke                     # gateway check
uv run python src/model_server/deploy_space.py   # or run src/model_server locally
uv run sfs ingest                    # documents in data/raw/ as delivered
uv run sfs ask "..."                 # --trace shows the pages
uv run sfs serve                     # API and UI at http://127.0.0.1:8000/
uv run sfs batch questions.xlsx --out answers.xlsx
uv run sfs eval --set train          # also extra, lookup, probes
uv run pytest -q                     # unit tests, no services needed
```

**Seeds.** Lookup: seed 1. Probes: seed 20261205 (fingerprints of both halves in `docs/state.md`). Answers and judge at temperature 0. Each eval run is saved under `data/eval/` with its configuration and commit.

**Build time.** Embedding all pages: about 4 minutes on the A10G. Parsing: 3.0 s per page with the table model, 0.28 s with the model-free reader. The time of a full build was not recorded.

**Code.** Branch `build`; the exact commit is the one tagged for submission. 1,247 Python tests passed on commit `ee02566`; the React UI has 146 tests.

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
