# State of the build

**Next action:** review and commit the HTTP API (`sfs serve`) when its coder reports, then connect the teammate's UI. The owner still has to say where that UI code is (folder, branch or repository). No fixing before the UI works.

Written 4 December 2026, 17:45. Updated 21:48: the pipeline is finished; the closing run is recorded below. Code freeze is Saturday 5 December, 12:00. Submit 14:30. Pitch 15:00 to 17:00.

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
| M4 Question pipeline and `sfs ask` | **Passed 21:28** (`cbc410d`, `74cac27`, `0edbfda`) | All three example questions of PRD section 13, asked by me: the length question gives 35 to 300 mm and article number 2156413 from page 2 of the product sheet (the coder got the same three times of three); the price question gives `not_documented` with the sales pointer; the vague sleeve question gives a question back |
| M5 Eval and batch | Done (`8f3e488`, `d0c5447`; batch checked 18:40) | `uv run sfs eval --set train` prints the metric table. `uv run sfs batch practice_set/SFS_training_set_10.xlsx --out data/batch/train_answers.xlsx` wrote XLSX and JSONL with all 7 required columns for 10 of 10 questions, 0 errors; a second run skipped all 10 stored results. Times in that run (median 29.5 s) are not response times: three jobs shared the gateway |
| M6 Apertus reads image pages | Code committed (`6aadadf`). **Not passed** | Hand check of ten table cells: 1 of 10 right. The overview transcription is invented; scanned ETA load tables have wrong values. Prose pages are fine |
| M7 Flag comparisons | Moved to the perfecting phase by the owner's order of work | First retrieval-only numbers exist (section "Retrieval measured without LLM calls"). Still to do: judged comparison runs, defaults updated |
| M8 UI and API | In progress: the HTTP API is being built here; the page comes from a teammate | The code interface is in the README |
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
| `74cac27` | Answering: table rows found in code, column names, 40-word reasoning, retry for cut-off replies |
| `1af3441` | Retrieval: a product's own data sheet always reaches the context |
| `461280e`, `a565134` | `flow.md` and the picture redrawn for the day's additions |
| `0edbfda` | Answering: the registry line settles which article number is current; size given apart; ask-back rule |
| `fae7a80` | Search glossary installed: 457 terms from the documents |

## Running now

UI phase, started 22:56. The owner's answer to "who provides the UI": a teammate's UI exists. Its code is not in this folder (no remote, no other branch, no new folder), so its location is still needed.

One coder is building what any UI needs (report due about 40 minutes after 22:56): `src/sfs_assistant/api.py` with `POST /ask` (the `AnswerResult` as JSON plus an image address per cited page), `GET /page-image/...` addressed by document id and page, `GET /health`, CORS for local origins; the `serve` command in `cli.py`; a `serve` section in the settings; `tests/test_api.py`; an "HTTP API" part in the README. No Gradio page is built here.

## Closing run: the pipeline's baseline (4 December, 21:30 to 21:48)

Run on the committed state `fae7a80` (glossary installed), one job after the other, nothing else on the gateway or the GPU. Defaults: 4B re-ranker, 8 context pages, overview page not pinned.

| Check | Result |
|---|---|
| Three example questions of PRD section 13 | all right: 35 to 300 mm with article number 2156413 from the product sheet; `not_documented` with the sales pointer; a question back |
| Training set (`20261204-213050-train`): status match | 9 of 10 |
| Training set: must-have facts | 23 of 28 |
| Training set: must-not violations | 2 |
| Training set: expected document and page cited | 4 of 6 |
| Training set: expected page in context | 5 of 6 |
| Training set: no source expected and none cited | 4 of 4 |
| Training set: answer language | 10 of 10 |
| Training set: response time | median 17.2 s, 95th percentile 24.0 s (re-rank 6.6 s, answer call 9.6 s) |
| Extra set (`20261204-213355-extra`): agrees, partly, disagrees | 4, 4, 2 |
| Extra set: reviewed page cited | 2 of 10 |
| Extra set: reviewed page in context | 5 of 10 |
| Extra set: response time | median 15.0 s, 95th percentile 19.9 s |
| Lookup check (`20261204-213926-lookup`): right | 78 of 80 |
| Lookup check: neighbouring row named | 1 |
| Lookup check: registry page cited | 80 of 80 |
| Batch on the training file | 10 of 10 answered, 0 errors, median 14.6 s, 95th percentile 21.9 s |
| Errors in all runs | 0 |

Where the day started (first index, 17:52): status 7 of 10, must-have facts 20 of 28, expected page cited 3 of 6; lookup check 59 of 80 (18:19).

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

## Prompt pass (commit `74cac27`, measured 18:37 to 20:10)

| Check | Before | After |
|---|---|---|
| Lookup check, 80 table lookups, exact match | 55 | 76 |
| Product from article number | 28 of 40 | 40 of 40 |
| Article number from product | 27 of 40 | 36 of 40 |
| Lookup answers naming a neighbouring row | 10 | 2 |
| Training set: status match | 9 of 10 | 9 of 10 |
| Training set: must-have facts | 22 of 28 | 21 of 28 |
| Training set: must-not violations | 2 | 1 |
| Extra set: answers judged as agreeing | 5 of 10 | 3 of 10 |
| Median reply length, training set | 223 tokens | 209 tokens |

The evidence rows alone took the lookup check from 55 to 68. The extra set got worse because two plain questions now get a question back; the rewritten ask-back rule is the suspect. The four lookup misses left: two sizes where the 2025 catalogues and the product sheet show different article numbers, and two sizes written as a range (460-560) that the code finder does not read as a size. Run folders are under `data/eval/`; the final round is `20261204-194450-lookup`, `20261204-200204-train`, `20261204-200743-extra`.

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

## Order of work (decided by the owner, 4 December, 20:26)

The owner's words: "after they are done, dont work on any more fixing. finish the entire pipeline, then we will work on integrating with the ui, then we will work on perfecting everything."

1. **Let the two running coders finish.** Review, run their checks again, commit. Nothing new is started.
2. **Finish the pipeline.** My reading: everything built is committed, installed and proven end to end on the final state. No new fixes.
   1. Done (`fae7a80`): the glossary is installed.
   2. Done (21:48, numbers in "Closing run"). It was: one closing run on the committed state, one job at a time: `uv run pytest -q`; `uv run sfs ask` for the three example questions of PRD section 13; `uv run sfs eval --set train`; `uv run sfs eval --set extra`; `uv run sfs eval --set lookup`; `uv run sfs batch practice_set/SFS_training_set_10.xlsx --out data/batch/train_answers.xlsx --force`. Write the numbers into this file as the pipeline's baseline.
   3. Done (`461280e`, `a565134`): `flow.md` and the picture are redrawn. This file and `decisions.md` are updated when the closing run ends.
3. **UI integration, with the owner.** `sfs serve`, `POST /ask` and the Gradio page (PRD section 10). The code interface is in the README.
4. **Perfecting.** Everything in the next section.

## Parked for the perfecting phase

Not to be worked on before steps 2 and 3 above are done.

1. **Registry conflicts in the answer.** The length question is settled (M4 passes). But when the registry and a catalogue disagree, the answer often names both numbers instead of the registry's number and the document it follows.
2. **M7 comparison table.** Re-ranker (none, 0.6B, 4B), overview page pinned or not, number of context pages; set the defaults to the best run. First numbers are in "Retrieval measured without LLM calls".
3. **Response time.** Measured on a quiet gateway at 21:20: median 18.5 seconds per question on the training set (re-rank 6.6 with the 4B model, answer call 10.7 for about 200 output tokens; the gateway was slower in the evening than in the afternoon). Goal G5 says a median under 5 seconds. Needed: one honest measurement on an idle gateway, then the re-ranker choice. The owner still has to say whether 5 seconds is hard or about 6 seconds with correctness first is acceptable.
4. **Ask-back replies** still list product codes from the pages as examples in three questions, although the rule forbids it. Two answers that hold all the facts got a refusal status (FS-009, FS-X02). One answer swapped two materials (FS-006).
5. **A value for the wrong use.** Training question FS-032 is answered with pull-out values on a substrate the product is not meant for.
6. **Neighbouring facts** are still missing in some answers (the pack unit, the second condition in the same table).
7. **Sizes written as a range** (460-560) are not read as a size by the code finder: 2 of 80 lookups.
8. **Fill pages of low relevance.** For a bare article number the context holds 14 pages, most of them unrelated. A relevance floor for fill pages is not built.
9. **Pages read from images.** The rule and the marking exist but no real question has exercised them. Vision misreads tables (M6: 1 of 10 cells right). The OCR table rebuilder is parked.
10. **Glossary matching.** No whole-word option per term, so some useful terms had to be left out.
11. **Model server.** Embedding requests are not packed by token count: 32 long pages per request ran the A10G out of memory, so the client sends 4. Four jobs at once make every re-rank call take about 17 seconds.
12. **Parsing.** On some tables two narrow columns come out as one (`L mm TL mm` with cells such as `60 45`); some headers are split. All values are present.
13. **Goal G8.** Product names appear in code comments and docstrings as examples (about 30 places). No logic depends on them.
14. **Wording slips.** An internal document id can appear in an answer ("aus D1, V3.01" in the length question), and a question back can still carry example values in brackets.
15. **Laptop.** 16 GB memory, heavy swap. Do not run `uv cache prune` while `uv run` jobs are active.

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
