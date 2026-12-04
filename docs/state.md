# State of the build

**Next action:** when the prompt pass reports (due 21:00), rerun its checks and commit; install the glossary (`cp` the candidate from the scratch folder named below to `config/glossary.yaml`); then run the final comparison: `uv run sfs eval --set train`, `--set extra`, `--set lookup` for the re-ranker choices, one job at a time.

Written 4 December 2026, 17:45. Updated 19:45: registry page first, pinned pages behind a setting, glossary ready, re-ranker measured on retrieval. Code freeze is Saturday 5 December, 12:00. Submit 14:30. Pitch 15:00 to 17:00.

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
| M3 Labels, registry, index | Done on the full index (built 18:32) | Article number 2156413 resolves to BS-6,1×300, page 2 of "Product Sheet BS-6,1". 649 documents, 5,780 pages, 463 products, 789 article numbers. Opens in 0.13 s |
| M4 Question pipeline and `sfs ask` | Code committed (`cbc410d`). **Not passed yet** | Price question: `not_documented` with the sales pointer. Vague sleeve question: `clarify`. Length question: right page and article number, but in one of my runs Apertus named 280 mm as the longest length (the table says 300 mm) |
| M5 Eval and batch | Done (`8f3e488`, `d0c5447`; batch checked 18:40) | `uv run sfs eval --set train` prints the metric table. `uv run sfs batch practice_set/SFS_training_set_10.xlsx --out data/batch/train_answers.xlsx` wrote XLSX and JSONL with all 7 required columns for 10 of 10 questions, 0 errors; a second run skipped all 10 stored results. Times in that run (median 29.5 s) are not response times: three jobs shared the gateway |
| M6 Apertus reads image pages | Code committed (`6aadadf`). **Not passed** | Hand check of ten table cells: 1 of 10 right. The overview transcription is invented; scanned ETA load tables have wrong values. Prose pages are fine |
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
| `d16f52b` | Code finding: an x glued to a code's last letter is the size sign |
| `3df1abc` | Registry: catalogue combinations and side-by-side rows |
| `8f3e488` | Eval: sources match on file names; `sfs eval --rescore` |
| `6aadadf` | Vision transcription and document labels |
| `b5e0737` | Index build: native page text wins over vision text |
| `d0c5447` | Lookup check: `sfs eval --set lookup` |
| `bf2141e` | Full index built; 4 pages per embedding request |
| `15de1ae` | Answer JSON fields get wire names that sort in the intended order |
| `b7ca251` | README: run steps and the interface for the UI and API |
| `e8fa1a7` | Eval: second lookup count; per-question view in `sfs eval --compare` |
| `1d7b6dc` | Retrieval: the registry's own page first; pinned documents behind a setting (off) |

## Running now, not yet committed

Two coders work in the same folder with separate file lists. Each has a deadline and a fixed number of measurement rounds; at most two jobs use the GPU server at once. Each one's work is reviewed, its checks are run again, and only then committed.

1. **A product's own data sheet missing from the context** (report due 20:45). Files: `src/sfs_assistant/retrieval/search.py`, `context.py`. For training question FS-032 page 1 of the named product's own sheet does not reach the context. Diagnose, then the smallest general fix, measured without LLM calls.
2. **Prompt pass, decided by measurement** (report due 21:00, at most four measurement rounds). Files: `src/sfs_assistant/answer/`, `llm.py`, `config/domain_notes.md`, the `answer` settings; uncommitted lines also in `pipeline.py`, `retrieval/context.py`, `config.py`, `config/settings.yaml`. Steps: table rows for the asked article number or code found in code and shown before the context; column names in the domain notes; status rules; two more sentences of neighbouring facts; reasoning of at most 40 words; pages read from images marked as transcriptions; a reply cut off at the token limit is retried with a larger limit (one extra-set question failed 4 times for this reason).

On hold after the review: the guarantee for a product's own document (built, then reverted), prompt tuning for statuses and completeness, any new table format.

The last clean full test run: 794 passed, 1 skipped, on the committed state (19:38).

## First real eval (10 training questions, first index, 17:52)

Run folder `data/eval/20261204-175153-train/`. The index had no catalogues and early labels, and the gateway was shared with other jobs, so times are too high.

- Status match 7 of 10. Must-have facts 20 of 28. Must-not-say violations 2 (one is a judge error).
- Expected document and page cited: 3 of 6 (after the scoring fix). Expected page in context: 3 of 6.
- Median 15.8 seconds: re-rank 6.4, answer call 8.8.
- The three source misses (FS-004, FS-030, FS-032) all need page 1 of the system overview, whose indexed text was an invented vision transcription.
- Four of the eight missing facts were in the context: the answers are too short. Two statuses are wrong because of prompt rules (a load calculation question became `clarify`; "do you supply X" became `answer`).

## Answer field order (commit `15de1ae`)

The gateway writes JSON keys in alphabetical order. The fields are now sent as `a_reasoning, b_status, c_handoff, d_answer, e_used_pages, f_confidence`, so the model reasons first. Measured on 14 fixed contexts, 12 runs each: 84 of 168 right before, 101 after. Not uniform: the longest-length question went from 7 to 12 of 12 and two vague questions now ask back, but two table questions got worse (5 to 0, 12 to 0) because the model writes a wrong summary of the table first. A bare article number is still read from the neighbouring row. Replies are 35 to 100 tokens longer, which costs 1 to 3 seconds.

## Lookup check, baseline (first index, 18:19)

Run folder `data/eval/20261204-181944-lookup/`. 59 of 80 correct. The right page was in the context for all 80, so every miss is a reading or wording failure:

- 9 gave the product code back where the article number was asked. The table column is called "Material no."; the model does not connect it with "article number". To fix in `config/domain_notes.md`.
- 6 named a neighbouring row of the table.
- 3 gave code and length apart (counted wrong by the strict rule).
- 3 answered `not_documented`.

## Retrieval measured without LLM calls (19:00 to 19:45)

Scripts in `/private/tmp/claude-501/s/558536090568/scratchpad/retrieval/` (`retr_only.py`, `own36_retrieval.py`); they are scratch files and may be gone after a reboot.

| Questions | No re-ranker | 0.6B | 4B |
|---|---|---|---|
| 80 lookups, registry page in context, before the registry-first change | 72 | 72 (74 with pages cut to 512 tokens) | 71 |
| 80 lookups, after the change | 80 | 80 | not run |
| 6 training questions with an expected page | 4 | 3 | 4 |
| 36 meaning-based questions (de, fr, it), glossary on: target page in context | 29 | 27 | 30 |
| Same 36: target among the first three pages | 21 | 26 | 29 |
| Re-rank time per question | 0 | about 1.2 s | about 6.9 s |

Glossary on the 36 questions, no re-ranker: 29 with, 21 without. The candidate file is `/private/tmp/claude-501/s/558536090568/scratchpad/glossary/glossary.candidate.yaml` (457 terms); it is not installed yet.

Training set on the full index with the field order fix (run `20261204-190042-train`, shared gateway): status match 9 of 10, must-have facts 22 of 28, must-not violations 2, expected page cited 4 of 6. Two identical runs differ on 2 questions by 0.25 in the must-have score: that is the noise level.

## Plan after the independent review, in order

1. Done: native text wins in the index build; full index built at 18:32 (5,320 pages native text, 460 vision text, 259 vision transcriptions not used).
2. Pin the overview page for every question behind a flag (`pinned_doc_types` in settings), and measure it.
3. Lookup check as the measuring tool for table reading; rerun after the field order fix.
4. If the bare article number still fails: add the matching table row in code above the context (header repeated, empty cells filled from the row above).
5. One prompt pass for statuses and completeness, measured with paired comparisons on train plus extra, each configuration run two or three times.
6. Response time: measure on an idle gateway; small re-ranker with shorter pages and about 20 candidates; reasoning capped at about 40 words. A realistic result is 5 to 7 seconds; under 5 probably costs correctness. The owner decides.
7. Mark pages read only by vision as image transcriptions (about 460 pages, about 190 of them with tables): the answer points to the page and does not state a number from such a table as fact. Part of the prompt pass (item 5).
8. Parked: an OCR table rebuilder. RapidOCR read 8 of 10 test cells right (Apertus vision 1, Docling with OCR 5), but placing numbers into rows and columns needed hand tuning per page. Scratch work in the session folder `ocr/`.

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
3a. **Table reading.** Measured on a fixed, correct context: the longest length was wrong in 1 of 12 runs; a bare article number was mapped to the neighbouring row in 12 of 12 runs. Temperature is 0 but replies still vary between runs. One cause found: the gateway writes JSON keys in alphabetical order, so `answer` came before `reasoning`.
3b. **Empty pack size cells.** The convention (take the value from the nearest filled row above) is in `config/domain_notes.md`, but a pack size question still came back as `not_documented`.
3c. **Two products in one question.** Each product pool is ranked against the whole question, so a page that mentions both products can push a product's own sheet out of its three guaranteed pages. To decide in M7.
4. **Clarify replies** sometimes list product facts and do not name what is missing. `not_documented` replies cite nothing.
5. **Label types differ from folder types in 41 documents.** Checked: the changes are right (ETA files, catalogue chapters and operating instructions attached to FR Infos). PRD 7.3 allows it. The 2017 catalogue chapters now count as catalogues, so their article numbers enter the registry: watch the conflict count at the rebuild.
6. **Label dates.** 49 labels are dated 2026 and 144 have no date. The label coder is checking whether the 2026 dates are printed in the documents or guessed.
6a. **Model server memory.** The first full rebuild failed at 5,184 of 5,778 pages: with 32 pages per embedding request the longest pages ran the A10G out of memory (the server answers 503 and recovers). With 4 per request it finished; the setting is now 4. Still to do in the server: pack embedding batches by token count as the re-ranker does.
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
