# How the repo works

One picture, then the same thing as a list. The spec is [PRD.md](PRD.md). The reasons behind each choice are in [decisions.md](decisions.md).

![Architecture of the SFS Product Knowledge Assistant: stage 1 prepares the documents once, stage 2 answers each question](flow.svg)

Open [flow.html](flow.html) in a browser for the interactive version: click a box to read what it does.

> Status on 5 December 2026, 08:42: every box in the picture is built and runs on the full document set (649 documents, 5,780 pages), and version 1 is frozen as the git tag `v1-frozen`: the closing run and the one measurement of the test set were made on it. Version 2 is version 1 plus one setting for conflicting article numbers and kept-open connections (numbers in [state.md](state.md) and in the report). The browser UI that `sfs serve` serves is the React port (`src/ui-react/`) of the team's UI; the team's first version (`src/ui/`) is kept unchanged. Since the night of 5 December the eval side also makes probe questions by rule and runs nine code checks over saved runs. [state.md](state.md) says what is measured and what is still open; [decisions.md](decisions.md) gives the reasons.

## The two stages

**Stage 1 runs once per document set.** Command: `uv run sfs ingest --raw data/raw --out data/index`.

| Step | File | What it does | Calls |
|---|---|---|---|
| 1. Parse pages | `src/sfs_assistant/ingest/parse.py` | Reads every file page by page with Docling. Keeps German, English, French and Italian pages. Saves page text and one image per PDF page. | nothing outside |
| 2. Read image pages | `src/sfs_assistant/ingest/vision.py` | Sends pages without usable native text to Apertus as images and stores the transcription. Native text wins wherever it is usable. | Apertus |
| 3. Label documents | `src/sfs_assistant/ingest/label.py` | One call per document: title, type, products, version, date, languages, summary. | Apertus |
| 4. Registry | `src/sfs_assistant/ingest/registry.py` | Builds the product list and the article numbers from file names, product range tables and labels. One article number per product and size; when documents disagree the product sheet wins. Records which documents are a product's own. | nothing outside |
| 5. Index | `src/sfs_assistant/ingest/build_index.py` | Puts an identity line on every page, embeds every page and writes the index. | model server |

Each step caches its results by hash under `data/work/`, so a rerun only does missing work.

**Stage 2 runs once per question.** In the browser: `uv run sfs serve`, then `http://127.0.0.1:8000/`. On the command line: `uv run sfs ask "..."`. Entry point in code: `pipeline.answer(question)`.

| Step | File | What it does | Calls |
|---|---|---|---|
| 1. Read question | `src/sfs_assistant/retrieval/entities.py`, `normalize.py` | Detects the language. Finds product codes in any spelling, with the size if one is written, and known article numbers. A code must equal a registry entry; there is no fuzzy matching. | nothing outside |
| 2. Search | `src/sfs_assistant/retrieval/search.py` | Adds English search terms from the glossary. Three pools: pages of each product, pages with the exact article number, and a broad pool of vector search plus BM25. A pool also carries the page the registry read a named number or size from, and the pages of a named product's own data sheet. | model server (one embedding) |
| 3. Re-rank, pick pages | `src/sfs_assistant/retrieval/rerank.py`, `context.py` | Re-ranks each pool on its own. Takes first the registry's page for a named article number or size, then the best page of each named product's own data sheet, then the top pages per product and number. Fills up to 8 pages; pages the registry guarantees are kept on top of that, so a context can be longer (14 pages for a bare article number). Includes a short document whole, caps the context at 12,000 tokens. Document types listed in `retrieval.pinned_doc_types` come first in every context (off by default). | model server |
| 4. Answer | `src/sfs_assistant/answer/evidence.py`, `prompt.py`, `generate.py` | Finds the table rows for an article number or sized code named in the question and shows them before the pages. Since version 2 (5 December) a document that gives another article number for the same code than the registry shows one row there, marked as another edition (`answer.evidence_conflict_rows`). One Apertus call returns JSON: short reasoning, status, answer, pages used. A reply cut off at the token limit is retried once. Variants of the prompt and of the evidence block are settings under `answer:` in `config/settings.yaml`; each was measured before it could become a default (since 5 December the ninth rule, for comparisons, is on). | Apertus (one call) |
| 5. Check and cite | `src/sfs_assistant/answer/verify.py`, `cite.py` | Drops citations that were not in the context. Checks every number against the cited pages. Two repairs in code, each a setting and both on by default since 5 December: an internal document id in the answer text is replaced by the document's title, and product codes the question did not name are taken out of a question back to the user. Formats the sources. | nothing outside |

## The parts around the two stages

- **`src/sfs_assistant/cli.py`**: the commands `ingest`, `ask`, `batch`, `eval`, `serve` and `smoke`.
- **`src/sfs_assistant/api.py`**: the server behind `sfs serve`. It serves the browser UI at `/` and answers `POST /ask` in the shape that UI reads: status (`answer`, `clarify`, `not_found`), the answer with source marks, and one source per cited page with a link to the page image. `POST /ask/stream` gives the same answer while it is made, one JSON object per line: `stage` (search, rank, write, check), `delta` (the next piece of the draft answer text), `reset` (the draft is void, another model call follows) and one last line, `final` (exactly the `/ask` body) or `error`. The draft is not the answer: only the final reply has passed the checks. `serve.stream_answers: false` removes the route. `GET /page-image/{doc_id}/{page}` returns that image, `GET /health` the index counts. It listens on this machine only and never logs questions or answers.
- **`src/ui-react/`**: the browser UI that is served: the team's chat UI ported to React with TypeScript and Vite, with the same look, texts, 3D welcome screen and browser storage. `src/api/` holds the one request function and the typed errors, `src/i18n/` the texts in four languages, `src/state/` the chat history, `src/lib/` the pure helpers, `src/components/` the screen parts, `src/scene/` the 3D scene (three.js 0.149.0, moved unchanged from v1). It has no mock mode; a reply it does not understand is shown as an error. The chat reads `/ask/stream`: it shows what is happening and for how long, then the draft text under a neutral label, then the checked reply with its sources; it falls back to `/ask` when the stream route is missing. A reply to a clarifying question is sent together with the question it belongs to. `dist/` holds the built files and is in the repository, so serving needs no Node.js. Its own description is `src/ui-react/README.md`.
- **`src/ui/`**: the team's first chat UI (plain HTML, CSS, JavaScript, no build step), copied unchanged and kept as the reference for the port; `sfs serve --flags serve.ui_dir=src/ui` serves it. Its own description is `src/ui/README.md`. `src/ui/vendor/` holds three.js for its 3D welcome screen. Opened without `sfs serve` it runs in its own mock mode with canned answers; those are not the assistant's answers.
- **`src/sfs_assistant/config.py`**: typed settings from `config/settings.yaml` and the five environment variables.
- **`src/sfs_assistant/llm.py`**: the only code that talks to Apertus. It retries rate limits, server errors, timeouts and a 403 (the gateway refused a valid key for two minutes on 5 December). It can also stream a call (same retries, same result) and hand out the text as it arrives; `src/sfs_assistant/answer/stream.py` reads the answer field out of that partial JSON. Only `/ask/stream` uses this; `sfs ask`, batch and eval take the plain call.
- **`src/sfs_assistant/model_client.py`**: the only code that talks to the model server.
- **`src/sfs_assistant/store.py`**: the index on disk and its reader.

Evaluation and the final test:

- **`src/sfs_assistant/batch.py`**: answers a file of questions one at a time and writes XLSX and JSONL.
- **`src/sfs_assistant/eval/`**: scores a practice set and saves every run under `data/eval/`. `sfs eval --set lookup` makes 80 table lookups from the index and scores them by exact match, without a judge. `sfs eval --set probes` and `--set probes-held` make 120 questions each by rule from the index, in six families (must refuse, unknown product code, too vague, two facts, answerable, comparison) and four languages; the two halves share neither wordings nor products, and the held-out half prints totals only. `--probe-seed N` makes another slice. `sfs eval --checks RUN ...` runs nine code checks over saved runs without a model call (`eval/invariants.py`): for example an answer without a cited page, a number that is on no cited page, a refusal without its pointer. `sfs eval --compare A B` shows two runs question by question.

The helper models:

- **`src/model_server/`**: a small web service with `/embed` (EmbeddingGemma 2) and `/rerank` (Qwen3-Reranker). It runs on a GPU server; with the small re-ranker it also runs on a laptop (tried on 5 December, see the README).

## Where things live

- **`config/`**: everything specific to SFS. Folder rules, settings, handoff texts, glossary, reading conventions. The code holds no product names.
- **`data/`**: the documents, work files, the index and eval runs. Git ignores all of it.
- **`practice_set/`**: the practice questions from SFS.
- **`tests/`**: unit tests. They never call a real service.

## Models

| Model | When indexing | For each question | Where it runs |
|---|---|---|---|
| Apertus v1.5 70B | Reads image pages, labels each document | Writes the answer (one call); in `sfs eval` it also judges answers | CSCS / Keera gateway |
| EmbeddingGemma 2 | Search vector of every page | Search vector of the question | Model server |
| Qwen3-Reranker (0.6B by default since 5 December, 4B by setting) | not used | Scores pages against the question | Model server |

## Redraw the picture

The picture is made with the archify skill from [flow.archify.json](flow.archify.json):

```bash
node ~/.claude/skills/archify/bin/archify.mjs finalize architecture docs/flow.archify.json docs/flow.html --quality showcase --json
node ~/.claude/skills/archify/bin/export-svg.mjs docs/flow.html docs/flow.svg auto
```

The export does not overwrite an existing file: export to a new name and move it over `docs/flow.svg`.
