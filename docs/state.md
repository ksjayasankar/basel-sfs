# State of the build

**Next action:** when the labels are finished, rebuild the full index on the GPU, then run `uv run sfs eval --set train`. About 30 minutes.

Written 4 December 2026, 17:45. Updated 17:55. Code freeze is Saturday 5 December, 12:00. Submit 14:30. Pitch 15:00 to 17:00.

This file says where the build stands, so that work can continue after a break or a lost session. The spec is [PRD.md](PRD.md). The reasons behind each choice are in [decisions.md](decisions.md). The architecture is in [flow.md](flow.md).

## What we are building

A search pipeline with one Apertus v1.5 call per question. It answers questions about the SFS documents and must be correct, cited (document and page) and honest (it refuses or asks back when the documents do not hold the answer).

This session builds milestones M0 to M7. Teammates own M8 (UI and API), the technical report, the pitch deck and the video.

## Milestones

| Milestone | Status | Proof |
|---|---|---|
| M0 Gateway check | Done, commit `c5ca8ce` | `uv run sfs smoke`: text, JSON schema and image calls work |
| M1 Read every page | Done, commit `cd2f601` | 819 files, 651 parsed, 167 skipped by rule, 1 duplicate, 0 failed. Page counts match PRD section 5 for every folder |
| M2 Model server on the GPU | Done, commits `7bb22cd`, `7a8ceae` | All checks of `src/model_server/check_server.py` pass on the A10G. A German question ranks the matching English passage first |
| M3 Labels, registry, index | Passed on a first index, commit `66d1b9f`. Full rebuild still to do | Article number 2156413 resolves to BS-6,1×300, page 2 of the product sheet |
| M4 Question pipeline and `sfs ask` | Code committed (`cbc410d`). **Not passed yet** | Price question: `not_documented` with the sales pointer. Vague sleeve question: `clarify`. Length question: right page and article number, but in one of my runs Apertus named 280 mm as the longest length (the table says 300 mm) |
| M5 Eval and batch | Code committed (`38336bd`). First real eval run started 17:52 | Waiting: metric table of `uv run sfs eval --set train`, and `uv run sfs batch` on the real pipeline |
| M6 Apertus reads image pages | Running, not committed | Waiting: hand check of ten table cells |
| M7 Flag comparisons | Not started | Waiting: table of runs, defaults updated |
| M8 UI and API | Teammates | |
| M9 Image vectors, vision at answer time | Only if M7 shows a need | Both flags fail with a clear message today |
| M10 Report, README run steps | README run steps are ours, after M4. Report is the teammates' | |

## Commits on branch `build`

`main` is the untouched template (`8090094`). All work is on `build`. Nothing is pushed; there is no remote.

| Commit | What |
|---|---|
| `bebb1eb` | PRD, decision log, ignore rules, example env file |
| `1cac3f5`, `74354fd` | Product code normalisation and finding codes in a question |
| `c5ca8ce` | Environment, typed config, Apertus client, `sfs smoke` (M0) |
| `7bb22cd` | Model server for embeddings and re-ranking (M2) |
| `60e33b1` | Answering step: prompt, one Apertus call, citation and number checks |
| `778c0fd` | `flow.md` and the architecture picture |
| `38336bd` | Batch runner and evaluation harness |
| `cd2f601` | Page parsing with Docling and the folder rules (M1) |
| `66d1b9f` | Product registry, index, model server client (M3) |
| `7a8ceae` | Decision log: GPU deployment and review fixes |
| `d755711`, `557a50f` | This file; Space deploy script and corrected deploy steps |
| `e2d5423` | Code finding: a size is one number; size after a code ending in a letter |
| `7da7ddd` | Registry: tool and accessory items with names of several words |
| `cbc410d` | Question pipeline: search, re-rank, context, `sfs ask` |

## Running now, not yet committed

Three coders work in the same folder with separate file lists. Each one's work is reviewed, its checks are run again, and only then committed.

1. **Vision and labels.** Files: `src/sfs_assistant/ingest/vision.py`, `label.py`, `tests/test_vision.py`, `tests/test_label.py` (all four still uncommitted). Finishing the real runs. Found: the download folder name carries "2026" and leaked into label dates; fixed with a setting. Also asked: titles that name the kind of document ("Product Sheet BS-6,1", not "BS-6,1"), and three labels that failed as invalid JSON.
2. **Code finder follow-up.** Files: `src/sfs_assistant/retrieval/normalize.py`, `entities.py`, their tests. `R50-LNx100` (x glued to the letters) reads as the wrong product R50. Rule asked for: the x is the size sign when the base is a known product and base plus X is not.
3. **Registry follow-up.** Files: `src/sfs_assistant/ingest/registry.py`, `tests/test_registry.py`, the `registry` settings. Register catalogue rows that join two known codes with one article number (about 1,270 pre-assembled items in the German catalogue). Report on 113 number conflicts between product sheets and catalogues.

Also running: the first real eval on the 10 training questions, on the first index (log in the session scratch folder).

The last clean full test run: 702 passed (17:48).

## Measured facts

**Apertus gateway** (model id `apertus-v1-5-70b`, thinking off)
- JSON schema output is enforced. The gateway does not keep the order of JSON fields.
- Images work. 8 to 16 parallel calls gave no rate limit.
- An answer call takes about 4.1 seconds at the median (about 35 output tokens per second).
- No free decimal number fields in schemas: one ran on until the token limit.

**GPU model server** (private Hugging Face Space, A10G, sleeps after 30 idle minutes, about 1 USD per running hour)
- Serves `google/embeddinggemma-2` (768 dimensions) and both re-rankers, `Qwen/Qwen3-Reranker-4B` and `Qwen/Qwen3-Reranker-0.6B`.
- One query embedding: 0.3 seconds.
- Re-ranking 30 pages of about 1,000 tokens: 6.1 seconds with the 4B, 1.9 seconds with the 0.6B. With 20 pages of about 660 tokens: 2.9 and 0.9 seconds.
- So the PRD pool sizes with the 4B model break the 5 second target. This is decided in M7 by measurement, not before.

**Parsing**
- 8,258 PDF pages read. 5,837 pages kept, 2,614 dropped as other languages. Kept pages: English 3,491, German 1,209, Italian 620, French 417.
- Seconds per page: table model 3.0, model-free reader 0.28.
- 135 pages have a broken font encoding. They are kept, marked `garbled`, and sent to vision.

**Registry and first index** (built before parsing and labels had finished)
- 293 products, 488 article numbers, 9 related-product pairs.
- 625 documents, 3,814 pages. The index opens in 0.2 seconds.

**Vision and labels, at 17:43, still running**
- Vision: 473 pages selected, 471 done, 2 failed with HTTP 502 from the gateway, none cut short. About 22 seconds per page.
- Labels: 648 of 650 documents labelled, 0 failed, 3 provisional, 2 skipped because they have no kept pages. 3 dates and 20 versions were rejected because the source does not show them.

## Known defects and open points

1. **Table columns merged.** On some product sheet tables two narrow columns come out as one (`L mm TL mm` with cells such as `60 45`). All values are present. Checked by eye against the page image.
2. **Split header.** The "Products to combine with" tables show the header `Product | Description | code`. Cells are all present.
3. **Response time.** Measured end to end on the GPU: 14 to 19 seconds per question (re-rank 6 to 7 seconds with the 4B model, answer call 5 to 12 seconds with about 8,600 prompt tokens and 150 output tokens). The goal is a median under 5 seconds (G5). Candidates for M7: the small re-ranker (1.9 seconds), smaller pools, shorter pages for the re-ranker, fewer context pages, a shorter reasoning field.
3a. **Table reading.** Apertus sometimes reads a long product range table wrongly (280 mm as the longest length; the wrong row for a bare article number). The page text given to it is correct. Temperature is 0 but the gateway's answers still vary between runs. Being measured with repeat runs.
3b. **Empty pack size cells.** The convention (take the value from the nearest filled row above) is in `config/domain_notes.md`, but a pack size question still came back as `not_documented`.
3c. **Two products in one question.** Each product pool is ranked against the whole question, so a page that mentions both products can push a product's own sheet out of its three guaranteed pages. To decide in M7.
4. **Clarify replies** sometimes list product facts and do not name what is missing. `not_documented` replies cite nothing.
5. **Label types differ from folder types in 41 documents.** Checked: the changes are right (ETA files, catalogue chapters and operating instructions attached to FR Infos). PRD 7.3 allows it. The 2017 catalogue chapters now count as catalogues, so their article numbers enter the registry: watch the conflict count at the rebuild.
6. **Label dates.** 49 labels are dated 2026 and 144 have no date. The label coder is checking whether the 2026 dates are printed in the documents or guessed.
7. **Laptop.** 16 GB memory, heavy swap. Disk had 0.12 GB free once today; now about 22 GB. Do not run `uv cache prune` while `uv run` jobs are active.

## Next steps, in order

1. Review and commit the three running pieces. Run their tests and checks again first.
2. Rebuild the full index on the GPU: move `data/work/embeddings.sqlite` aside (its vectors came from the laptop), then `uv run sfs ingest --raw data/raw --out data/index --skip-parse`. Check article number 2156413 again.
3. M4: ask the three example questions of PRD section 13 with `uv run sfs ask "..." --trace`.
4. M5: `uv run sfs eval --set train`, then `uv run sfs batch` on a practice file.
5. M6: compare ten table cells from vision pages with their page images.
6. M7: flag comparisons with `uv run sfs eval --compare`. Include the re-ranker, pool sizes, the glossary and response time. Update the defaults to the best run.
7. Finish: README run steps, fill `config/glossary.yaml`, remove the status note in `flow.md`, remove product names from code comments.

## Rules that must hold

1. Never commit SFS documents, extracted text, embeddings, page images, indexes or logs with page text. Git ignores all of `data/`.
2. Nobody opens `practice_set/SFS_test_set_5.jsonl` or `.xlsx`, people or agents. Only `uv run sfs eval --set test` reads them, and never while tuning.
3. Secrets live only in `.env` (mode 600, ignored by git). Never print, log or commit them.
4. No placeholders, no hardcoded answers, no silent stubs. A part that is not built fails with a clear message.
5. Apertus does the core task. At run time only Apertus and open-weights helper models.
6. The report must name the development models: Claude Fable 5.2 (orchestration), Claude Opus (code), Claude Sonnet (tool install).
7. Delete all copies of the SFS documents after the event. Pause or delete the GPU Space then as well.
8. One commit per finished unit of work, after its check has run for real, on branch `build`.

## Where things live

| Thing | Place |
|---|---|
| Secrets and endpoints | `.env`: `LLM_NAME`, `LLM_BASE_URL`, `LLM_API_KEY`, `MODEL_SERVER_URL`, `MODEL_SERVER_TOKEN`, `HF_TOKEN` |
| GPU Space address | `MODEL_SERVER_URL` in `.env`. The Space is named `sfs-model-server` under the team's Hugging Face account |
| Documents | `data/raw/SFS_HackApertus_Basel_2026/` (819 files) |
| Work files, all resumable | `data/work/`: `parsed/`, `page_images/`, `vision/`, `labels/`, `manifest.json`, the reports, `embeddings.sqlite` |
| Index | `data/index/`: `sfs.db`, `text_vecs.npy`, `bm25/` |
| Eval runs | `data/eval/<time>-<set>/` |
| Settings | `config/settings.yaml`, `sources.yaml`, `handoffs.yaml`, `glossary.yaml`, `domain_notes.md` |
| Space deploy script | `src/model_server/deploy_space.py`; steps in `src/model_server/README.md` |

## Pick up after a break

```bash
cd /Users/jayasankarks/Documents/GitHub/Apertus_SFS
date                                   # real clock; do not guess times
git log --oneline | head -12           # what is committed
git status --short                     # what is not
uv run pytest -q | tail -2             # test suite
uv run sfs smoke                       # Apertus gateway
```

Then read the "Next steps" list above and the top of [decisions.md](decisions.md).

**Next:** rebuild the full index on the GPU when the labels are finished. About 30 minutes.
