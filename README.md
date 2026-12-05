# Hack Apertus Basel — Challenge Partner: SFS

Saarlanders

**FixFinder** is our submission. Demo video: <https://youtu.be/3Hn-5N8IpDs>. Hosted demo: <https://jesmilan-sfs-demo.hf.space>. Report: [Saarlanders_Report.pdf](Saarlanders_Report.pdf) (source: [technical_report.md](technical_report.md)). How to run it: "Getting started" below.

**Template and AI tools.** The repository started from the Hack Apertus template (`HackApertus/basel-sfs`). Code and documents were written with AI coding assistants: Claude Code with Claude Fable 5.2 as orchestrator, Claude Opus as coders and Claude Sonnet for installing tools. They are not part of the running system, which calls only Apertus v1.5 70B and two open-weight helper models (EmbeddingGemma 2 and Qwen3-Reranker-0.6B).

Template repository for [Hack Apertus](https://hackapertus.ch/) submissions.
Every project keeps the same layout, so organizers and judges find the same
things in the same place.

Submissions must use the v1.5 Apertus model family.
The submission must comply with the [HackApertus T&C](https://hackapertus.ch/terms-and-conditions) and the [model and challenge requirements](https://hackapertus.notion.site/basel-challenges-model-requirements)

## 🎯 The Challenge

SFS Product Knowledge Assistant -
Trusted answers from technical product documentation

## 🔧 Resources & Tools

Check our resources & tools page for detailed information:
[Resources & Tools](https://hackapertus.notion.site/basel-resources-tools)

| Models           | URL                                      |
|------------------|------------------------------------------|
| Apertus v1.5 8B  | [huggingface.co/swiss-ai/Apertus-v1.5-8B](https://huggingface.co/swiss-ai/Apertus-v1.5-8B)  |
| Apertus v1.5 70B | [huggingface.co/swiss-ai/Apertus-v1.5-70B](https://huggingface.co/swiss-ai/Apertus-v1.5-70B) |

## 📂 SFS Dataset

Download: **https://we.tl/t-kNrVE1Boqb4Vxx0g** (zip, 1.05 GB, 819 files; link valid until 10 Dec 2026)

- PDF, Word, Excel and PowerPoint documents in their original format; training videos are provided as transcripts (.txt/.srt).
- Personal and commercial data are blacked out in the documents.
- Read `DISCLAIMER_READ_FIRST.txt` in the zip before use: Hack Apertus use only, no other use without written approval of SFS Group Schweiz AG.
- **Do not commit the documents, extracted text or embeddings to your repository.** Link to this download instead.

### Workshop slides

The SFS deep-dive deck from Friday (products, dataset walkthrough, gotchas, questions and judging) is `slides/SFS_Challenge_DeepDive_2026-12-04.pdf` in the event's template repository. It is not kept in this repository.

### Practice set: training and test questions with golden answers

15 real questions in DE, EN, FR and IT, each with a golden answer, must-have facts, must-not-say facts and the source document + page. They include "not in the documents", out-of-scope and clarifying-question cases.

- `practice_set/SFS_training_set_10.xlsx` (+ `.jsonl`): 10 questions to build and tune your assistant
- `practice_set/SFS_test_set_5.xlsx` (+ `.jsonl`): 5 questions to test it; do not tune on them
- `practice_set/SFS_extra_training_set_10.xlsx` (+ `.jsonl`): 10 more real questions with answers reviewed as correct by SFS experts (no must-have facts or page references)

These files come with the event's template repository and are not kept in this repository. To run `sfs eval --set train` or `--set extra`, copy the template's `practice_set/` folder next to `src/`.

### Final assessment

SFS keeps a separate final question set that is not shared. At the end of the hackathon, when your bot is ready, you receive the final questions without answers. Run them through your bot and hand the answers (with sources and response time) back to the SFS mentor, who scores them for the final presentation.

## The structure

Keep the files and directories as shown below — don't rename or move them.

| Path | What it is |
| --- | --- |
| `README.md` | The submission requirements |
| `technical_report.md` | The deeper write-up: architecture, evaluation, limitations |
| `challenge_description.md` | Complete Challenge description incl. deliverables 
| `LICENSE` | Apache-2.0 |
| `src/` | Your code |

## Environment

- Include instructions for running the project in your technical report.
- Use the following environment variables:
```
LLM_NAME — name and version of the model
LLM_BASE_URL — endpoint base URL
LLM_API_KEY — your API key
```

## 📦 Submission Requirements & Deliverables

The submission must:
1. follow the template repo and include all prerequisite files and definitions
2. run end-to-end when judges try to run it

### Git repo (URL)
- Create your repo from this template (**Use this template**).
- Keep the layout as it is: don't rename or move its files.
- Set the repo to PUBLIC (Settings --> Collaborators --> Manage Visibility)
- Submit the URL of YOUR Git repo.

### Technical Report (pdf)
- Update [technical_report.md](technical_report.md) in this repository with all the details for your submission.
- Upload a pdf of your technical report to the root of the repo, named as `TeamName_Report.pdf`.
- Format: pdf, max. 6 pages w/o references
- Submit the pdf of the technical report.

### Demo video (URL)
- Max. 2 min demo video of your prototype
- Add the link to the **Demo** field at the top of [technical_report.md](technical_report.md)
- Submit the URL of the video.

### Pitch deck (pdf)
- Max. 10 slides

## Getting started

1. Click **Use this template** to create your own repository.

## Run the SFS Product Knowledge Assistant

The assistant answers questions about the SFS documents with one Apertus v1.5 call per question. Every answer names its sources (document and page), and it refuses or asks back when the documents do not hold the answer. The specification is `docs/PRD.md`, the architecture is `docs/flow.md`, the reasons behind each choice are in `docs/decisions.md`.

You need Python 3.11 or newer (uv installs 3.12 from `.python-version`), [uv](https://docs.astral.sh/uv/), access to the Apertus gateway and the SFS document set. The documents, the extracted text and the index stay in `data/`, which git ignores. Never commit them.

### Quick start: everything on one machine

**What you need first**

- [uv](https://docs.astral.sh/uv/getting-started/installation/) (`curl -LsSf https://astral.sh/uv/install.sh | sh`). uv installs Python 3.12 by itself; you do not need to install Python.
- macOS or Linux. On Windows use WSL; Windows was not checked.
- About 10 GB of free disk: 1.6 GB for the Python environment, 2.5 GB for the two helper models, about 1 GB for the work files and page images of the full document set, and the documents themselves (1.2 GB). `sfs ingest` stops taking new files when less than 1.5 GB is free.
- 16 GB of memory is enough (checked). Less was not checked.
- The Apertus endpoint from the event: the values for `LLM_NAME`, `LLM_BASE_URL` and `LLM_API_KEY`.
- No Hugging Face account. Both helper models (`google/embeddinggemma-2` and `Qwen/Qwen3-Reranker-0.6B`) are public and not gated (checked on the Hugging Face API on 5 December 2026); the first start downloads them without a login.
- The SFS document set (the zip from the event), unpacked into `data/raw/` with its folders as delivered.

**One command (macOS and Linux)**

```bash
scripts/run_local.sh
```

The first run creates `.env` from `.env.example` and stops with the list of values to fill in. Fill them in (`MODEL_SERVER_TOKEN` is any long random text, for example the output of `openssl rand -hex 32`) and run it again. It then installs the packages (`uv sync --extra server`), starts the helper model server in the background (log in `data/work/model_server.log`; the first start downloads the models), waits until it is ready, runs `uv run sfs doctor`, offers to build the index when there is none (it asks first, because the full build takes long and calls Apertus about 1,300 times; `--yes` skips the question), and starts the browser UI. It prints the address. Ctrl+C stops the UI and the model server it started; a model server that was already running is used and left alone, so the script is safe to run twice. Options: `--port N` for the UI (default 8000), `--no-serve` to stop after the checks and the index build.

`uv run sfs doctor` can be run on its own at any time. It prints one line per check (Python, `.env`, the Apertus endpoint with `GET /models`, the model server and its token, documents, index, the last ingest, page images, browser UI, free disk) with OK, WARN or FAIL and the command that fixes a FAIL. Its exit code is 0 only when a question can be answered. `--offline` skips the two network checks. It never prints secret values.

**The same by hand**

Steps 1 to 6 further down explain each command and the GPU variant. The only call that leaves the machine is the one to Apertus.

```bash
uv sync --extra server       # the assistant, plus the libraries for the two helper models
cp .env.example .env         # then fill in the three LLM_ values and MODEL_SERVER_TOKEN (any long random text)

# terminal 1: the helper models (search model and re-ranker). First start downloads about 2.5 GB.
uv run --env-file .env python -m model_server.app

# terminal 2
uv run sfs ingest            # once: reads the documents in data/raw/ and builds the index
uv run sfs ask "Bis zu welcher Länge gibt es die BS-6,1 und welche Materialnummer hat die 300 mm?"
uv run sfs serve             # the browser UI: http://127.0.0.1:8000
uv run sfs batch questions.xlsx --out answers.xlsx    # a list of questions in, answers with sources and times out
```

Who already has an index can copy `data/index/` into place and skip `sfs ingest`. When `sfs ingest` stops early because the disk is nearly full, it says so at the end and exits with code 3; `sfs doctor` then shows a WARN line for the last ingest. Free some space and run `uv run sfs ingest` again: it continues where it stopped.

**What takes how long** (Apple M2 Pro, 16 GB, no GPU)

| Step | Time | Measured or estimated |
|---|---|---|
| `uv sync --extra server`, packages already in uv's cache | 4 s | measured on a fresh clone, 5 Dec 2026 |
| `uv sync --extra server`, empty cache (about 1.5 GB download) | depends on the network | not measured |
| Model server start, models already downloaded | 15 to 20 s | measured |
| Model server first start (2.5 GB download) | depends on the network | not measured |
| `sfs ingest` of 20 documents (89 pages) | about 100 s: parse 70 s, Apertus 9 s, embedding 22 s | measured on a fresh clone |
| `sfs ingest` of the full set: parsing 819 files | 11 min | measured |
| full set: Apertus for 648 pages without text and 651 document labels | depends on the gateway | not timed in one piece |
| full set: embedding 5,780 pages on this laptop | about 25 min | estimate, from 89 pages in 22 s |
| full set: embedding on the A10G GPU | about 4 min | measured |
| One answer (`sfs ask`) | 12 to 15 s (about 6 s with the helper models on a GPU) | measured |
| `uv run pytest -q` | 30 s, needs no documents, gateway or model server | measured |

**Checked and not checked**

Checked on 5 December 2026 on a fresh clone (Apple M2 Pro, 16 GB, macOS, packages and the two helper models already in the local caches): `scripts/run_local.sh --yes` installed, started the model server, passed `sfs doctor`, built an index from 20 documents and started the browser UI, in about 2 minutes; `uv run sfs ask` then gave a cited answer; a second run of the script while the first was running reused the running model server and left it alone; stopping the script with a TERM signal stopped the UI and the model server it had started (Ctrl+C sends INT, which the script handles the same way, but was not tried in a terminal); `uv run pytest -q` passed. The script's stops for a missing `uv` and a missing `.env` were tried too.

Not checked: an empty uv or Hugging Face cache (the first download of the packages, of the two helper models and of Docling's layout models); Linux; Windows (use WSL); a machine with less than 16 GB of memory; a full `sfs ingest` of all documents from zero in one run on a fresh clone.

### 1. Install

```bash
uv sync
cp .env.example .env
```

Fill in `.env`: `LLM_NAME`, `LLM_BASE_URL`, `LLM_API_KEY` for Apertus, and `MODEL_SERVER_URL`, `MODEL_SERVER_TOKEN` for the helper model server of step 2. `.env.example` already holds the address of a model server on the same machine. To run that server from this project, install its libraries too: `uv sync --extra server`.

Check the gateway:

```bash
uv run sfs smoke
```

### 2. Start the helper model server

The search model (`google/embeddinggemma-2`) and the re-ranker (`Qwen/Qwen3-Reranker-0.6B`, the default since 5 December; the 4B by flag) run on one small server in `src/model_server/`. Both are open-weight models. Apertus stays the only model that writes answers.

On a GPU (private Hugging Face Space, A10G; needs `HF_TOKEN` with the Write role in `.env`):

```bash
uv run python src/model_server/deploy_space.py
```

The script prints the value for `MODEL_SERVER_URL`. Running the server on a laptop is described in `src/model_server/README.md`. Check that it answers:

```bash
set -a; source .env; set +a
uv run python src/model_server/check_server.py --url "$MODEL_SERVER_URL"
```

**Without the GPU (tried on 5 December 2026 on an Apple M2 Pro with 16 GB).** The same server runs on a laptop with the small re-ranker, which is the default; the 4B re-ranker needs the GPU. With the three `MODEL_SERVER_` and `RERANK_MODEL` lines of `.env.example` in `.env`:

```bash
uv sync --extra server
uv run --env-file .env python -m model_server.app       # listens on 127.0.0.1:7860
set -a; source .env; set +a
uv run python src/model_server/check_server.py --url "$MODEL_SERVER_URL" --expect-rerank-models Qwen/Qwen3-Reranker-0.6B
```

An index built with the GPU server is used unchanged (same search model). Measured: the server is ready in 12 to 20 seconds once the two models are in the local Hugging Face cache (about 2.5 GB; neither model needs a licence click); one answer took 14.4 seconds, of which 9.4 seconds re-ranking 40 pages (on the A10G: 1.3 seconds). A machine with neither a GPU nor Apple silicon was not tried.

### 3. Build the index

Put the SFS documents in `data/raw/`, with the folders as delivered. Then:

```bash
uv run sfs ingest
```

This reads every page (Docling), lets Apertus transcribe pages that have no usable text layer, labels every document, builds the product and article number registry and writes the index to `data/index/`. Each step keeps its results in `data/work/`, so a second run only does what is missing. Measured on 4 December 2026: 649 documents, 5,780 pages, 463 products, 789 article numbers; embedding all pages takes about 4 minutes on the A10G.

How long it takes: parsing the 819 delivered files took 11 minutes on the M2 Pro. After that, Apertus transcribes 648 pages that have no text layer and labels each document with one call (651 calls); these two steps depend on the gateway and were not timed in one piece. The build needs free disk space: when less than 1.5 GB is free, parsing stops taking new files, says so in the log (`stopped: only ... MB free on the work disk`) and still builds an index from what it has. Run `uv run sfs ingest` again to continue. `uv run sfs ingest --only "*Product Sheets/02 Fasteners/*"` builds a small index from one folder first (about one minute).

To skip the build, copy `data/index/` (40 MB) and, for page previews, `data/work/page_images/` (885 MB) from a teammate over a private channel. They contain SFS content.

### 4. Ask

```bash
uv run sfs ask "Bis zu welcher Länge gibt es die BS-6,1 und welche Materialnummer hat die 300 mm?"
uv run sfs ask "..." --trace    # also shows which pages were searched and chosen
uv run sfs ask "..." --json     # the full result as JSON
```

Questions can be in German, English, French or Italian. The answer comes in the language of the question.

### 5. Answer a list of questions

```bash
uv run sfs batch questions.xlsx --out answers.xlsx
```

The input is XLSX, CSV or JSONL with a question column and an optional ID column. The output is written as XLSX and JSONL with `id`, `question`, `answer`, `sources`, `status`, `confidence` and `response_time_s`. Questions run one at a time, so the recorded times are honest. A failed question does not stop the run, and a second run continues where the first one stopped.

This is the command for SFS's final question list: the output file holds, per question, the answer, its sources (document and page) and the response time.

### 6. Measure

```bash
uv run sfs eval --set train                  # 10 training questions, judged by Apertus (needs practice_set/, see above)
uv run sfs eval --set extra                  # 10 more
uv run sfs eval --set lookup                 # 80 table lookups made from the index, exact match, no judge
uv run sfs eval --set train --flags reranker=Qwen/Qwen3-Reranker-4B,retrieval.rerank_max_tokens=1024   # the larger re-ranker (GPU)
uv run sfs eval --compare RUN_A RUN_B        # two saved runs side by side, question by question
uv run sfs eval --set probes --probe-seed 3  # probe questions from another seed: a new slice, seed saved in the run
uv run sfs eval --checks RUN_A RUN_B         # the nine code checks over saved runs, no model call
uv run pytest -q                             # unit tests; they need no gateway, no server and no documents
```

Every run is saved under `data/eval/` with its settings. `--set test` is for the final measurement only; it is never used to tune prompts or code.

**What we measured** (closing run of 5 December 2026 on the default settings, helper models on one A10G GPU, no failed question; details, limits and rejected changes in `technical_report.md`):

| Set | Result |
|---|---|
| Training set, 10 questions | kind of reply right 9 of 10; must-have facts 23 of 28; median answer time 5.8 s |
| Extra set, 10 questions | 3 agree with the reviewed answer, 5 partly, 2 disagree |
| Table lookups, 80 made from the index | 80 of 80, with the table's page cited |
| Probe questions made by rule, 120 | 107 of 120 (refusals 40 of 40, comparisons 13 of 20, vague questions 15 of 20) |
| Test set, 5 questions, measured once at the end | kind of reply right 5 of 5; must-have facts 10 of 15; expected source cited 0 of 3; median 6.0 s |
| Team's own set, 30 questions, measured once at the end | kind of reply right 24 of 30; must-have facts 56 of 81; median 8.6 s |

The goal of answers in under 5 seconds is not reached. The time follows the load on the Apertus gateway: the same training set with the same code took 7.9 s half an hour after the closing run (the Apertus call 5.8 s where it had been 4.1 s).

**Version 2 (same day, one change in behaviour).** For 144 product codes a catalogue in the document set gives another article number than the product's own data sheet. Version 2 shows the model one row of such a document and marks it as another edition (`answer.evidence_conflict_rows: one_per_doc` in `config/settings.yaml`; `all` gives version 1, which is also the git tag `v1-frozen`). It also keeps the connections to the gateway and to the model server open between questions (about 0.15 s per question).

| Check | Version 1 | Version 2 |
|---|---|---|
| 24 questions made by rule about such products: only the data sheet's number / only the catalogue's / both | 10 / 2 / 12 | 24 / 0 / 0 |
| Probe questions, held-out half (read once per version) | 107 of 120 | 107 of 120 |
| Table lookups | 80 of 80 | 80 of 80 |
| Extra set: agree, partly, disagree | 3, 5, 2 | 3, 5, 2 |

The setting changes the request sent to Apertus for 2 of the 10 training questions, 2 of the 30 team questions and 2 of the 120 development probes; for all others the request is byte for byte the same as in version 1. The 5 test questions were not run again: their numbers above are version 1's. On this gateway the same request does not always get the same answer (training set on identical code: 23, 23, 26 and 25 of 28 facts in four runs of one morning), so totals of one run say less than the comparison question by question.

### Use it from code (UI and API)

```python
from sfs_assistant.pipeline import default_pipeline

pipeline = default_pipeline()   # loads the index and the clients once; safe to share between threads
pipeline.warm_up()              # optional: the first question then pays no start-up cost
result = pipeline.answer("What is the pack size of BS-6,1×300?")

result.status            # "answer", "clarify", "not_documented" or "out_of_scope"
result.answer            # text in the language of the question
result.sources           # ["Product Sheet BS-6,1 | EN | V3.01, p. 2", ...]
result.citations         # per source: doc_id, title, language, version, page, image
result.confidence        # "high", "medium" or "low"
result.response_time_s   # seconds, end to end
result.timings           # seconds per stage
result.model_dump()      # everything as a dict, ready for JSON
```

`citation.image` is the path of the page image relative to `data/work/`, or `None` when the page has no stored image. Settings live in `config/settings.yaml`; SFS wording lives in `config/glossary.yaml`, `config/handoffs.yaml` and `config/domain_notes.md`, not in code.

#### HTTP API

```
uv run sfs serve                     # http://127.0.0.1:8000; --host, --port and --flags as needed
```

It loads the index and warms up the services once, then answers over HTTP (`src/sfs_assistant/api.py`):

| Endpoint | Reply |
|---|---|
| `POST /ask` with `{"question": "...", "language": "de"}` | the reply below |
| `GET /page-image/{doc_id}/{page}` | the page image (JPEG), 404 when there is none |
| `GET /health` | `{"status": "ok", "pipeline_loaded": true, "documents": ..., "pages": ..., "ui": true}`; calls no model |
| `GET /` | the browser UI (see below), 404 when there is no UI folder |

```bash
curl -s http://127.0.0.1:8000/ask -H 'Content-Type: application/json' \
  -d '{"question": "What is the pack size of BS-6,1×300?", "language": "en"}'
```

The top level of the reply is what the browser UI reads; the full detail is under `result`:

```json
{
  "status": "answer",
  "answer": "...",
  "sources": [
    {"id": 1, "file": "Product Sheet BS-6,1 | EN | V3.01", "page": 2, "url": "http://127.0.0.1:8000/page-image/12/2"}
  ],
  "response_time_ms": 1400,
  "llm_used": true,
  "result": {"status": "answer", "answer": "...", "citations": [], "...": "..."}
}
```

- `status` is `answer`, `clarify` or `not_found`. The pipeline's `not_documented` and `out_of_scope` both become `not_found`; the pipeline's own status stays in `result.status`.
- `answer` is the pipeline's text; when `status` is `answer` and there are sources, the marks of all sources are appended at the end (`... [1] [2]`) so the UI's citation buttons work, unless the text already has one (`serve.append_source_marks` in `config/settings.yaml`, default true; `result.answer` is never changed).
- `sources` has one entry per citation, in order: `id` (1, 2, ...), `file` (the citation without its page), `page`, and `url`, the absolute address of the page image, only when the page has a stored image. There is no `section` and no `snippet`.
- `response_time_ms` is `response_time_s` in whole milliseconds; `llm_used` is true when Apertus was called.
- `result` has the fields of `result.model_dump()` above (`status`, `answer`, `sources`, `citations`, `confidence`, `response_time_s`, `timings`, `retrieved`, ...). Each entry of `citations` and `retrieved` also has `image_url`, for example `/page-image/12/2`, or `null` when the page has no stored image; prefix it with the server address to show the page.
- `language` in the request is optional: the UI's language (`de`, `en`, `fr` or `it`). The answer is in the language of the question; `language` is used only when the question's own language cannot be detected, for example a bare article number. Other values are ignored. From code: `pipeline.answer(question, language_hint="de")`.

Errors come as `{"detail": "..."}`: 422 for an empty question, 503 when the model server or the Apertus gateway fails, 500 for anything else.

**Streaming: `POST /ask/stream`.** The same request body as `/ask`; the same answer, sent while it is made, so a UI can show progress and the answer text as the model writes it. An empty or missing question is a plain 422 `{"detail": ...}` before the stream starts. Otherwise the reply is HTTP 200, `Content-Type: application/x-ndjson; charset=utf-8` (with `Cache-Control: no-store` and `X-Accel-Buffering: no`): one JSON object per line, each sent as soon as it exists:

```
{"event":"stage","stage":"search"}     at once: the question is read and the documents searched
{"event":"stage","stage":"rank"}       the found pages are re-ranked
{"event":"stage","stage":"write"}      the call to Apertus starts
{"event":"delta","text":"..."}         0 or more: the next piece of the draft answer text; append it
{"event":"reset"}                      0 or more: the draft so far is void, another model call follows
{"event":"stage","stage":"check"}      the model has finished; citations and numbers are checked
{"event":"final","reply":{...}}        last line: exactly the body POST /ask returns for this question
{"event":"error","status":503,"detail":"..."}   or instead: the error POST /ask would have returned (503, 500)
```

```bash
curl -sN http://127.0.0.1:8000/ask/stream -H 'Content-Type: application/json' \
  -d '{"question": "What is the pack size of BS-6,1×300?", "language": "en"}'
```

The text of the `delta` lines is a **draft**: only the answer field of the model's reply, decoded, without leading white space. The final reply is the truth and may differ from it: the code still checks the reply after the call. A reply that cites no valid page leads to a second call (a `reset`, then a new draft) and, failing that, to a fixed refusal sentence; a refusal gets a pointer sentence appended; the top-level `answer` gets the source marks. So a UI shows the draft while it arrives and replaces it with `reply.answer` from the `final` line. When the client goes away, the server stops writing and finishes the question on its own. `serve.stream_answers: false` in `config/settings.yaml` removes the route (404); a client then falls back to `/ask`.

The server listens on 127.0.0.1 only, because the documents are confidential; `--host 0.0.0.0` opens it to the network on purpose. Browser pages on any port of `localhost` or `127.0.0.1` may call it (CORS); the allowed origins are `serve.cors_origin_regex` in `config/settings.yaml`. Questions and answers are never logged.

#### Browser UI

```
uv run sfs serve                     # then open http://127.0.0.1:8000/
```

`sfs serve` serves the UI from the same server as the API: opening `/` redirects to `/?api=http://127.0.0.1:8000`, so the page asks this server. No Node.js is needed for that: the built files are in the repository.

There are two versions of the UI:

- **`src/ui-react/`** is the one that is served: the team's UI ported to React with TypeScript and Vite. Same look, same texts in German, English, French and Italian, same 3D welcome screen, same chat history in the browser. It has no mock mode and no canned answers: without the server it shows an error. A reply it does not understand is shown as an error, never as an answer. Its built files are in `src/ui-react/dist/`; how to change, test and rebuild it is in `src/ui-react/README.md`.
- **`src/ui/`** is the team's first version (plain HTML, CSS and JavaScript, no build step), kept unchanged. Serve it with `uv run sfs serve --flags serve.ui_dir=src/ui`. Opened without the server (for example with `python3 -m http.server` in `src/ui/`), it runs in its own mock mode with canned answers. Those are a frontend aid; they are not the assistant's answers and were used for no demo and no result.

The folder that is served is `serve.ui_dir` in `config/settings.yaml`; when it has no `index.html`, `sfs serve` says so and serves the API only.

**Hosted demo.** The submitted version runs at <https://jesmilan-sfs-demo.hf.space> until the end of the event. Such a demo is put on a Hugging Face Space with one command, behind a password by default or without a login with `--open-access`; the index stays in a private store and is deleted after the event. See [docs/hosting.md](docs/hosting.md). Dry run: `.venv/bin/python deploy/demo/deploy_demo.py`; go live with `--yes-create`; remove with `--delete --yes-delete`.

## License

All Hack Apertus projects are open-sourced. Please check our Terms & Conditions for specific licensing details (6. What you build is open source): https://hackapertus.ch/terms-and-conditions

## Support

### FAQ
💡 https://hackapertus.ch/faq

### Contact

💬 In case you have questions, join the conversation on Discord. Alternatively, send an email to “hello@hackapertus.ch”.
