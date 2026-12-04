# PRD: SFS Product Knowledge Assistant

Hack Apertus Basel, 4 to 5 December 2026. Challenge partner: SFS.
Repo template: https://github.com/HackApertus/basel-sfs
Status: ready to build. Owner: team. Last updated: 4 December 2026, 15:20.

Put this file at `docs/PRD.md` in the team repo. It is written for a coding agent (Claude Code) and for the team. Read sections 1 to 5 first. Sections 6 to 12 are the build spec.

---

## 1. What we are building

An assistant that answers questions about SFS flat roof fastening products from a fixed set of 819 technical files. Every answer names the document and page it came from. When the files do not contain the answer, the assistant says so.

One sentence for the pitch: a search pipeline with one Apertus call per question that is correct, cited and honest.

### How SFS scores it

SFS runs a hidden question list through the bot at the end and scores four things:

1. Answer correctness
2. Source reference accuracy (document and page)
3. Handling of uncertainty (refusing, asking back)
4. Response time

The jury also looks at robust document handling, usability, reproducible and sovereign deployment, and how feasible a later SFS integration is.

### What the practice questions tell us

From the 20 public training questions:

- 14 are German, 5 English, 1 Italian. Most source documents are English.
- In the main set, 6 of 10 expect no answer or a clarifying question.
- Sources used: product sheets, the system overview, the 2025 German catalogue, one FR Info, one ETA text page, one cover board table.
- Question kinds: table lookups (lengths, article numbers, pack sizes), comparisons, "which product for this substrate", reverse lookup by article number, out of scope (prices, wind load design, products SFS does not sell), and vague questions that need a question back.

### Deadlines

| When | What |
|---|---|
| Saturday 12:00 | Code freeze. Only fixes after this. |
| Saturday 14:30 | Submit on sprintd |
| Saturday 15:00 to 17:00 | Pitch to SFS, 7 minutes plus 2 for questions |

---

## 2. Goals and non-goals

### Goals

- G1. Correct answers with document and page citations in the SFS format, for example `Product Sheet BS-6,1 | EN | V3.01, p. 2`.
- G2. A clear refusal when the documents do not answer the question, with a pointer to where the answer lives.
- G3. A clarifying question when the question is too vague to answer.
- G4. Answers in the language of the question (DE, EN, FR, IT). Citations keep the original document title.
- G5. Median response time under 5 seconds, measured end to end.
- G6. A batch runner that takes the final question list and writes answers, sources and response times to a file.
- G7. A judge can clone the repo, download the data, run two commands and get a working assistant.
- G8. The pipeline is generic. Everything specific to SFS lives in config files, not in code.

### Non-goals

- No fine-tuning and no memory-in-weights approaches. They cannot cite pages.
- No agent loops and no LLM query rewriting by default. Other teams measured no gain and 0.5 to 0.8 seconds of extra delay.
- No enterprise integration, user accounts or permissions.
- No prompt tuning against individual practice questions.

---

## 3. Hard rules

These apply to every commit.

1. **Never commit SFS data.** No documents, extracted text, embeddings, page images, indexes or logs that contain page text. `data/` is in `.gitignore`. The README links to the official download.
2. **Apertus v1.5 must do a major part of the work.** It writes every answer, labels every document and reads image-only pages.
3. **Keep the template layout.** Do not rename or move template files. Code goes in `src/`.
4. **Permissive licences only.** The repo is Apache-2.0. Do not add AGPL or GPL dependencies. This rules out PyMuPDF. Use Docling (MIT) for all parsing.
5. **No answers in code.** No hardcoded answers, no rules keyed to a practice question ID, no stubs that make tests pass. If something is not implemented, raise an error.
6. **The 5 test questions are for measuring only.** Never look at them while changing prompts or code.
7. **Configuration through environment variables:** `LLM_NAME`, `LLM_BASE_URL`, `LLM_API_KEY` for Apertus (required by the template), plus `MODEL_SERVER_URL` and `MODEL_SERVER_TOKEN` for the helper models.

---

## 4. Architecture

```mermaid
flowchart LR
  subgraph A[1. Prepare once]
    A1[Read every page] --> A2[Apertus reads image pages]
    A2 --> A3[Apertus labels each document]
    A3 --> A4[Put the label on every page]
    A4 --> A5[(Index and product list)]
  end
  subgraph B[2. Answer each question]
    B1[Find product codes and numbers] --> B2[Search]
    B2 --> B3[Re-rank, pick whole pages]
    B3 --> B4[Apertus answers]
    B4 --> B5[Check citations, send]
  end
  A5 --> B2
```

### Components and where they run

| Component | Model or tool | Runs on | Licence |
|---|---|---|---|
| Answering, document labels, reading image pages | Apertus v1.5 70B | CSCS / Keera gateway | Apache-2.0 |
| Search model | `google/embeddinggemma-2` | Model server (GPU) | Apache-2.0 |
| Re-ranker | `Qwen/Qwen3-Reranker-4B`, fallback `Qwen/Qwen3-Reranker-0.6B` | Model server (GPU) | Apache-2.0 |
| Index and product list | SQLite, NumPy arrays, BM25 | Local disk | n/a |
| Pipeline, API, UI | Python | Laptop | Apache-2.0 |

The model server is our own small service. The same code runs on the MacBook (slower) or on a rented 24 GB GPU (L4 or A10G on Hugging Face). During the hackathon it runs on the rented GPU. The stated target architecture is on-premise, because every model has open weights and nothing needs an outside service at runtime except the Apertus endpoint.

---

## 5. Facts about the data

Known from analysis of the download. Do not rediscover these.

| Folder | Files | PDF pages | Notes |
|---|---|---|---|
| Product Sheets | 57 | 213 | Best source. English. 5 pages each. Tables hold lengths, article numbers, pack sizes. |
| DoPs | 101 | 2,121 | Each PDF repeats one declaration in 19 languages, one per page. Values often point to the ETA. |
| Catalogues | 3 | 590 | 2025 catalogue in DE, FR, IT. No English version. Practice answers cite the German one often. |
| ETA | 2 | 39 | Main approval. 33 of 38 pages are images, including the load tables. |
| FR Infos | 321 | 3,712 | Internal bulletins 2015 to 2024 with attachments. Newer statements replace older ones. |
| Warranties | 227 | 454 | Near-identical two-page files per product and period. German plus English. |
| Operating instructions | 4 | 1,052 | Tool manuals in 8 languages. |
| FM CoC documents | 25 | 25 | Certificates. Same approval ID can appear with two dates. |
| Others | 12 | about 100 | Cover board tables, safety factors, contact sheet, training deck, one Excel file. |
| FR Images | 67 | 0 | JPG photos. Skip in version 1. |

Other facts:

- File types: 621 PDF, 144 JPG, 15 TXT, 13 SRT, 10 XLSX, 10 DOCX, 6 PPTX.
- About 411 PDF pages have almost no extractable text (fewer than 60 characters).
- 59 files are exact copies of another file.
- 9 of 13 transcripts only contain the line `[No spoken narration in this video.]`. SRT files duplicate the TXT files.
- The same product code is written several ways: `BS-6,1`, `BS-6.1`, `BS-6_1`, `ASTL50` and `ASTL-50`, `IF/IG-C-82×40` and `IF-IG-C-82x40`.
- `RP48` and `RP48n` are different generations. Sika-branded products (Sarnafast, Sarnabar) are SFS products under another name.
- In product range tables, an empty pack size cell means the value from the nearest filled row above applies.
- Footnotes change meaning. In the cover board tables, `Yes*` means recommended and `Yes` means required.
- Page numbers in the practice answers match the PDF page index, starting at 1.
- The system overview is one page with a grid of dots. Plain text extraction keeps the row labels (substrate and fastener) and loses the columns.

---

## 6. Repository layout

```
README.md  technical_report.md  challenge_description.md  LICENSE   (template, keep)
docs/PRD.md
docs/architecture.md            one-page summary for SFS
config/
  settings.yaml                 paths, flags, model names, limits
  sources.yaml                  folder to document type, priority, vision rules, registry patterns
  glossary.yaml                 DE, FR, IT product terms mapped to English
  aliases.yaml                  optional manual aliases (brand names, renamed products)
  handoffs.yaml                 where to send the user when the documents have no answer
  domain_notes.md               short reading conventions given to Apertus
src/sfs_assistant/
  config.py  llm.py  pipeline.py  cli.py  api.py  ui.py
  ingest/      parse.py vision.py label.py registry.py build_index.py
  retrieval/   normalize.py entities.py search.py rerank.py context.py
  answer/      schema.py prompt.py generate.py verify.py cite.py
  eval/        run_eval.py judge.py report.py
src/model_server/
  app.py  Dockerfile  requirements.txt
tests/
data/                           gitignored: raw/ work/ index/ eval/
```

Python 3.11 or newer. Use `uv` for dependencies.

Allowed libraries: docling (parsing for every file type and page images), lingua-language-detector, bm25s, numpy, pydantic, httpx, openai (client only, for the OpenAI-compatible Apertus endpoint), fastapi, uvicorn, typer, pyyaml, gradio, pytest, sentence-transformers 6.1 or newer, transformers, torch.

---

## 7. Stage 1: prepare the documents once

Command: `uv run sfs ingest --raw data/raw --out data/index`

The stage is resumable. Each step caches its output under `data/work/` keyed by file hash, so a rerun only does missing work.

### 7.1 Read every page

Output: one record per page.

Docling is the only parsing library. It has two profiles, and `sources.yaml` assigns one to each folder.

| Profile | Docling setup | Use for |
|---|---|---|
| `tables` | Standard PDF pipeline, table structure on, TableFormer mode `ACCURATE`, OCR off | Product Sheets, cover board tables, catalogues, safety factors (about 800 pages) |
| `fast` | Native PDF pipeline (`NativePdfPipelineOptions`), which runs no layout, OCR or table models | FR Infos, DoPs, warranties, manuals, certificates (about 7,500 pages) |

OCR stays off in both profiles. Image-only pages go to Apertus in step 7.2.

| File type | How | What counts as a page |
|---|---|---|
| PDF | Docling with the folder's profile. Page images from `generate_page_images`. | PDF page, numbered from 1 |
| XLSX | Docling. Each sheet as a Markdown table with the sheet name. | One sheet. Split every 60 rows and repeat the header rows. |
| DOCX | Docling | Whole file is page 1 |
| PPTX | Docling | One slide |
| TXT transcripts | Plain text, no library | Blocks of about 400 words |
| SRT, JPG | Skip | n/a |

Before parsing everything, run the `tables` profile on five product sheets and check page 2 (the product range table) by hand:

- Empty cells stay empty.
- No rows are missing.
- Footnotes are still there.
- No ordinary line was turned into a heading.

Another team reported exactly these problems with Docling on their documents. If the check fails and `TableFormerMode.FAST` or `do_cell_matching = False` does not fix it, pdfplumber (MIT) is allowed as a fallback for the `tables` folders only.

Rules:

- Tables are stored as Markdown tables. Keep empty cells empty. Do not fill them in.
- Keep footnote lines with the page they belong to.
- Skip a file if its SHA-256 matches a file already read. Record `duplicate_of`.
- Skip transcripts that only contain the "no spoken narration" line.
- Detect the language of each page with lingua. Keep pages in EN, DE, FR and IT. Drop pages in other languages (this removes 15 of 19 language pages in each DoP and most manual translations). The list of kept languages is in `settings.yaml`.
- Save a JPEG of every kept PDF page at about 150 dpi (`images_scale=2.0`), longest side at most 1,600 px, into `data/work/page_images/`.
- Every page record keeps its page number. Read it from the Docling document, never from text order.
- Run parsing in parallel across files, and set Docling's thread options to use the CPU cores.

### 7.2 Apertus reads image pages

A page goes to Apertus vision when:

- it has fewer than 60 characters of extracted text, or
- its file matches a `vision_always` pattern in `sources.yaml` (start with the system overview and the ETA).

Prompt intent: transcribe the page to Markdown, keep every table row and column, keep footnotes, add nothing that is not on the page, and for drawings list the labels and dimensions shown.

Store the transcription as the page text and keep the native text in `text_native`. Mark `text_source` as `native`, `vision` or `mixed`. Cache by image hash. Limit parallel calls with a setting.

Check by hand: compare five transcribed table cells from the ETA and five from the system overview against the page images. If the dot grid is unreliable, rely on the "Products to combine with" lists in the product sheets and say so in the report.

### 7.3 Apertus labels each document

One call per document with the file path, the first page of text and the first 1,500 characters of the second page. Output as JSON:

```json
{
  "title": "Product Sheet BS-6,1",
  "doc_type": "product_sheet",
  "products": ["BS-6,1"],
  "version": "V3.01",
  "doc_date": "2025-01-01 or null",
  "languages": ["en"],
  "summary": "one sentence"
}
```

`doc_type` starts from the folder mapping in `sources.yaml` and Apertus may only pick from that list. `doc_date` is taken from the file name or the document text. If neither gives a date, it is null. Never guess one.

### 7.4 Product list (registry)

Built from data, in this order:

1. Seed codes from file names using the patterns in `sources.yaml` (product sheets, DoPs). System names such as isofast, isotak and isoweld are listed in config as entries of kind `system`.
2. Add article numbers by reading the product range tables in product sheets: every row that has a product code and a 6 to 8 digit number.
3. Scan every page for known codes and record which pages mention which product.
4. Add manual aliases from `aliases.yaml` if present.

Normalising a code for matching (`retrieval/normalize.py`):

- Uppercase.
- `×` and `*` between digits become `X`.
- A comma, point or underscore between digits becomes a point.
- The match key removes every character except letters, digits and that point. `BS-6,1`, `BS-6.1` and `BS-6_1` all give `BS6.1`. `ASTL-50` and `ASTL50` both give `ASTL50`.
- A trailing size such as `×100` is split off as the variant.
- `RP48` and `RP48N` stay different products. Record them as related.

Unit tests cover every example in section 5.

### 7.5 Label on every page

The text that is embedded and re-ranked starts with one identity line, built from the document label:

```
[Product: BS-6,1] [Type: Product Sheet] [Version: V3.01] [Date: 2025] [Language: EN] [Page 2 of 5]
```

Documents about no single product use `[Title: ...]` in place of `[Product: ...]`.

### 7.6 Index

Written to `data/index/`:

- `sfs.db` (SQLite): documents, pages, products, product to page links, article numbers.
- `text_vecs.npy`: one 768-dimension vector per page from EmbeddingGemma 2, document prompt.
- `image_vecs.npy`: one vector per page image (priority P1).
- BM25 index over page text, built with bm25s. Product codes are indexed in normalised form as extra tokens.

Search is brute-force cosine in NumPy. With under 10,000 pages this takes a few milliseconds and needs no vector database.

---

## 8. Model server

`src/model_server/app.py`, FastAPI.

| Endpoint | Input | Output |
|---|---|---|
| `POST /embed` | `{"texts": [...], "kind": "query" or "document"}` or `{"images": [base64...]}` | vectors |
| `POST /rerank` | `{"query": "...", "documents": [...], "instruction": "..."}` | one score per document |
| `GET /health` | n/a | model names, device |

Details:

- EmbeddingGemma 2 through sentence-transformers. Use `prompt_name="SearchQuery"` for questions and `prompt_name="Document"` for pages. Images are passed as `{"image": ...}` with no prompt. Load text plus image only (`config_kwargs={"audio_config": None}`).
- Run EmbeddingGemma 2 in bfloat16 or float32. Never float16.
- Qwen3-Reranker follows its model card: format instruction, query and document, then compare the "yes" and "no" logits. Truncate each document to `rerank_max_tokens` (default 1,024). Batch by token count.
- Model names come from environment variables `EMBED_MODEL` and `RERANK_MODEL`.
- Requests need the bearer token in `MODEL_SERVER_TOKEN`.
- Do not log request bodies. They contain SFS text.
- The Dockerfile targets a 24 GB GPU. The same app starts on the MacBook with `uv run python -m model_server.app`.
- On the rented GPU, set the idle sleep time to 30 minutes.

---

## 9. Stage 2: answer each question

Entry point: `pipeline.answer(question: str) -> AnswerResult`. Every step records its duration.

### 9.1 Read the question (no model call)

- Detect the language with lingua. This is the answer language.
- Find product codes by matching normalised spans of the question against the registry. Longest match wins. At most 4 products.
- Find article numbers: any 6 to 8 digit number that exists in the number index.
- Add English terms from `glossary.yaml` for any glossary term found. The expanded text is used for search only.

### 9.2 Search

Three pools, run in parallel:

| Pool | Candidates | Size |
|---|---|---|
| Per product | Pages linked to that product, ranked by text vector similarity | Top 15 per product |
| Per article number | Pages that contain the exact number | Top 10 |
| Broad | Text vectors, BM25 and (P1) image vectors, merged with reciprocal rank fusion, k = 60 | Top 30 |

### 9.3 Re-rank and pick pages

- Re-rank each pool on its own with the model server. Never merge pools before re-ranking.
- Guarantee the top 3 pages of each product pool and the top 2 of each number pool.
- Fill the rest from the broad pool up to `context_pages` (default 8).
- After re-ranking, add a small bonus for document type priority and for the newest document date among documents of the same type and product. Weights are in `settings.yaml`.
- Small document rule: if a top 3 page belongs to a document with at most 6 pages, include the whole document. This covers product sheets.
- Cap the context at 12,000 tokens. Drop the lowest ranked pages first.

### 9.4 Apertus answers

One call. Temperature 0. Thinking mode off. `max_tokens` 700.

Context format:

```xml
<document id="D1" title="Product Sheet BS-6,1" type="product_sheet" version="V3.01" date="2025" language="en">
  <page num="2">...page text...</page>
</document>
```

Short ids (D1, D2) are mapped back to real document ids after the call.

Output, as JSON in this field order:

```json
{
  "reasoning": "at most 80 words",
  "status": "answer | not_documented | out_of_scope | clarify",
  "answer": "in the language of the question",
  "used_pages": [{"doc": "D1", "page": 2}],
  "confidence": "high | medium | low"
}
```

The system prompt is general. It states these rules and nothing about specific products:

1. Use only the pages provided. Never use outside knowledge for facts.
2. If the pages do not contain the answer, set `not_documented`, say what is missing and give the matching pointer from `handoffs.yaml`.
3. If the question is outside the documented product range, set `out_of_scope` and say what the documents cover.
4. If the question cannot be answered without knowing which product, substrate or thickness is meant, set `clarify` and ask for exactly what is missing.
5. If a product is not documented for the use asked about, say so, and list documented alternatives only if the pages show them.
6. Copy numbers and units exactly as written. Never estimate, convert or invent a value, a file name or a link.
7. When two sources disagree, prefer the newest date and say which edition the answer comes from.
8. `used_pages` lists only pages that directly support the answer.

`domain_notes.md` is appended to the system prompt. It holds a few reading conventions from section 5 (empty pack size cells, footnote marks, characteristic versus design values).

If the gateway supports JSON schema output, use it. If it does not, ask for JSON in the prompt, validate with pydantic and retry once on failure.

### 9.5 Check and send (no model call)

- Remove any cited page that was not in the context.
- If the status is `answer` and no valid cited page remains, retry the call once with a note that a citation is required. If it fails again, return `not_documented`.
- Number check: every number of 3 or more digits in the answer must appear in the text of a cited page, after normalising decimal commas. If one does not, set confidence to `low` and add it to `unsupported_numbers` in the result.
- Build citations as `{title} | {LANG} | {version}, p. {page}`. Leave out parts that are null.
- Return the answer, status, citations, confidence, per-stage timings and total response time.

`handoffs.yaml` defaults: prices and availability go to the SFS web shop or sales office. Wind load design and fastener counts per square metre go to the Roof Calculator or the SFS wind uplift calculation service. Everything else goes to SFS technical support.

---

## 10. Interfaces

### Command line

```
uv run sfs ingest --raw data/raw --out data/index
uv run sfs ask "Bis zu welcher Länge gibt es die BS-6,1?"
uv run sfs batch questions.xlsx --out answers.xlsx
uv run sfs eval --set train
uv run sfs serve          # API and UI
```

### Batch runner (needed for the final test)

- Input: XLSX, CSV or JSONL with a question column. An ID column is optional. Column names are matched case-insensitively (`Question`, `ID`).
- Output: XLSX and JSONL with `id`, `question`, `answer`, `sources`, `status`, `confidence`, `response_time_s`.
- One failed question never stops the run. Errors are written to the row.
- Resumable: questions with a stored result are skipped unless `--force` is set.
- Questions run one at a time, so the recorded response time is honest.

### API and UI

- `POST /ask` returns the `AnswerResult` as JSON.
- UI built with Gradio: a question box, the answer, the list of sources, the status, the response time and a preview of each cited page image. A footer says that answers must be checked against current SFS documentation before engineering use.

---

## 11. Evaluation

Command: `uv run sfs eval --set train|extra|test [--flags ...]`

Inputs are the files in `practice_set/`. Columns in the main set: `ID`, `Question`, `Language`, `Expected result`, `Category`, `Expected answer`, `Must-have facts`, `Must not say`, `Source of truth`.

Metrics per run:

| Metric | How |
|---|---|
| Status match | `Answer` maps to `answer`. `No answer` maps to `not_documented` or `out_of_scope`. `Clarifying question` maps to `clarify`. |
| Must-have facts | Apertus as judge, one yes or no per fact, JSON output |
| Must-not-say | Apertus as judge, one yes or no per item |
| Source match | Document title and page parsed from `Source of truth`, compared with the citations |
| Answer language | Detected language equals the question language |
| Response time | Median and 95th percentile, plus per-stage medians |

Rules:

- Every run is saved under `data/eval/<timestamp>/` with the full config, so runs can be compared.
- `--set test` prints a warning and the result is only reported, never used for tuning.
- Each feature has a flag in `settings.yaml`: `use_bm25`, `use_image_vectors`, `use_rerank`, `reranker`, `context_pages`, `translate_query`, `vision_at_answer`. A change stays only if it improves the training run. Record the comparison in the technical report.
- Look at five answers by hand after every larger change. Do not trust the judge alone.

Open decisions to settle with this harness:

1. Does BM25 help? Expected yes, because article numbers need exact matches.
2. Is the 4B re-ranker worth its extra time over the 0.6B?
3. Do page image vectors help on table questions?
4. Does translating the question to English before search help? Default is off.

---

## 12. Build order

Work top to bottom. Each milestone has a check that must pass before moving on.

| # | Milestone | Priority | Check |
|---|---|---|---|
| M0 | Repo setup, config loading, Apertus smoke test | P0 | A script confirms: text call works, JSON output works, an image call works, and prints the response time of each. Record what the gateway supports. |
| M1 | Read every page (7.1) | P0 | The five-sheet table check passes. Page counts per folder match section 5 within a small margin. BS-6,1 page 2 shows the product range as a Markdown table. The time per page of each profile is recorded. |
| M2 | Model server (8) on the rented GPU | P0 | `/embed` and `/rerank` answer. A German question ranks the matching English page first. |
| M3 | Labels, registry, page labels, index (7.3 to 7.6) | P0 | All normalisation tests pass. Article number 2156413 resolves to BS-6,1×300. |
| M4 | Question pipeline (9) and `sfs ask` | P0 | The three example questions in section 13 behave as described. |
| M5 | Eval harness and batch runner (10, 11) | P0 | `sfs eval --set train` prints the metric table. `sfs batch` writes a complete output file. |
| M6 | Apertus reads image pages (7.2) | P1 | Hand check of ten table cells passes. |
| M7 | Flag comparisons from section 11 | P1 | A table of runs exists. Defaults are updated to the best run. |
| M8 | UI and API | P1 | A question can be asked in the browser and the cited page is shown. |
| M9 | Page image vectors, vision at answer time | P2 | Only if M7 shows table questions still fail. |
| M10 | Report, one-page architecture, README run steps | P0 | A teammate follows the README on a clean checkout and gets an answer. |

If time runs short, ship M0 to M5 and M10. That is a complete entry.

---

## 13. Acceptance examples

These show the expected behaviour. They are not to be special-cased.

| Question | Expected behaviour |
|---|---|
| "Bis zu welcher Länge gibt es die BS-6,1 und welche Materialnummer hat die 300 mm?" | Status `answer`, in German, with the longest length and the article number from the product range table, citing the product sheet page 2. |
| "Was kostet die BS-6,1×100 pro 100 Stück?" | Status `not_documented`. No price. Pointer to the web shop or sales. |
| "Passt die Tülle auf unsere Schraube?" | Status `clarify`. Asks for the product code of the sleeve and of the fastener. |

---

## 14. Deployment statement for the report

- Target architecture: on-premise.
- Runtime dependencies: the Apertus endpoint (CSCS, Switzerland) and the model server. No other outside service.
- Build-time dependencies: Hugging Face for model downloads, and a rented GPU that stood in for an on-premise server during the hackathon.
- All helper models have open weights under Apache-2.0.
- SFS data stays on the team's machines. Page text is sent to the Apertus endpoint and to the private model server only. Everything is deleted after the event, as the SFS terms require.

---

## 15. Risks and open questions

| Risk or question | What to do |
|---|---|
| The gateway may not accept images or JSON schema output | M0 finds out in the first hour. Without images, M6 falls back to Docling's built-in OCR for image-only pages. Without JSON mode, use prompt plus validation. |
| Docling is slow or misreads tables | The `fast` profile runs no models, so the bulk stays quick. The five-sheet check in M1 catches table errors early. pdfplumber is the allowed fallback for table folders. |
| Gateway rate limits slow down labelling and vision | Cache every call. Limit parallel calls. Use Apertus 8B for labelling if needed. |
| Vision misreads dense tables | Hand check in M6. Keep native text for number checks. |
| Re-ranking whole pages is slow | Measure. Lower the candidate count, shorten `rerank_max_tokens`, or use the 0.6B model. |
| Overfitting to 20 questions | General prompt, config flags, hidden test set, hand checks. |
| Format of the final question list is unknown | Ask the SFS mentor. The batch runner already accepts XLSX, CSV and JSONL. |
| Is it acceptable to SFS that page text passes through a rented GPU outside Switzerland? | Ask the SFS mentor. If not, run the model server on the MacBook with the 0.6B re-ranker. |
| Two-column pages (warranties) extract with mixed column order | Accept in version 1. Warranties are low priority. Note it in the report. |