# How the repo works

One picture, then the same thing as a list. The spec is [PRD.md](PRD.md). The reasons behind each choice are in [decisions.md](decisions.md).

![Architecture of the SFS Product Knowledge Assistant: stage 1 prepares the documents once, stage 2 answers each question](flow.svg)

Open [flow.html](flow.html) in a browser for the interactive version: click a box to read what it does.

> Status on 4 December 2026, 23:10: every box in the picture is built and runs on the full document set (649 documents, 5,780 pages). The HTTP API (`sfs serve`) is built; the browser page that calls it comes from a teammate and is not connected yet. [state.md](state.md) says what is measured and what is still open; [decisions.md](decisions.md) gives the reasons.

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

**Stage 2 runs once per question.** Command: `uv run sfs ask "..."`, or `POST /ask` on the server started with `uv run sfs serve`. Entry point in code: `pipeline.answer(question)`.

| Step | File | What it does | Calls |
|---|---|---|---|
| 1. Read question | `src/sfs_assistant/retrieval/entities.py`, `normalize.py` | Detects the language. Finds product codes in any spelling and known article numbers. | nothing outside |
| 2. Search | `src/sfs_assistant/retrieval/search.py` | Adds English search terms from the glossary. Three pools: pages of each product, pages with the exact article number, and a broad pool of vector search plus BM25. A pool also carries the page the registry read a named number or size from, and the pages of a named product's own data sheet. | model server (one embedding) |
| 3. Re-rank, pick pages | `src/sfs_assistant/retrieval/rerank.py`, `context.py` | Re-ranks each pool on its own. Takes first the registry's page for a named article number or size, then the best page of each named product's own data sheet, then the top pages per product and number. Fills up to 8 pages, includes a short document whole, caps the context at 12,000 tokens. Document types listed in `retrieval.pinned_doc_types` come first in every context (off by default). | model server |
| 4. Answer | `src/sfs_assistant/answer/evidence.py`, `prompt.py`, `generate.py` | Finds the table rows for an article number or sized code named in the question and shows them before the pages. One Apertus call returns JSON: short reasoning, status, answer, pages used. A reply cut off at the token limit is retried once. | Apertus (one call) |
| 5. Check and cite | `src/sfs_assistant/answer/verify.py`, `cite.py` | Drops citations that were not in the context. Checks every number against the cited pages. Formats the sources. | nothing outside |

## The parts around the two stages

- **`src/sfs_assistant/cli.py`**: the commands `ingest`, `ask`, `batch`, `eval`, `serve` and `smoke`.
- **`src/sfs_assistant/api.py`**: the HTTP API for the browser page. `POST /ask` returns the answer with its sources as JSON, `GET /page-image/{doc_id}/{page}` the image of a cited page, `GET /health` the index counts. It listens on this machine only and never logs questions or answers.
- **`src/sfs_assistant/config.py`**: typed settings from `config/settings.yaml` and the five environment variables.
- **`src/sfs_assistant/llm.py`**: the only code that talks to Apertus.
- **`src/sfs_assistant/model_client.py`**: the only code that talks to the model server.
- **`src/sfs_assistant/store.py`**: the index on disk and its reader.

Evaluation and the final test:

- **`src/sfs_assistant/batch.py`**: answers a file of questions one at a time and writes XLSX and JSONL.
- **`src/sfs_assistant/eval/`**: scores a practice set and saves every run under `data/eval/`. `sfs eval --set lookup` makes 80 table lookups from the index and scores them by exact match, without a judge. `sfs eval --compare A B` shows two runs question by question.

The helper models:

- **`src/model_server/`**: a small web service with `/embed` (EmbeddingGemma 2) and `/rerank` (Qwen3-Reranker). It runs on a GPU server.

## Where things live

- **`config/`**: everything specific to SFS. Folder rules, settings, handoff texts, glossary, reading conventions. The code holds no product names.
- **`data/`**: the documents, work files, the index and eval runs. Git ignores all of it.
- **`practice_set/`**: the practice questions from SFS.
- **`tests/`**: unit tests. They never call a real service.

## Models at run time

| Model | Job | Where it runs |
|---|---|---|
| Apertus v1.5 70B | Image pages, labels, the answer, the eval judge | CSCS gateway, Switzerland |
| EmbeddingGemma 2 | Search vectors | Model server |
| Qwen3-Reranker | Scores pages against the question | Model server |

## Redraw the picture

The picture is made with the archify skill from [flow.archify.json](flow.archify.json):

```bash
node ~/.claude/skills/archify/bin/archify.mjs finalize architecture docs/flow.archify.json docs/flow.html --quality showcase --json
node ~/.claude/skills/archify/bin/export-svg.mjs docs/flow.html docs/flow.svg auto
```

The export does not overwrite an existing file: export to a new name and move it over `docs/flow.svg`.
