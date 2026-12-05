# State of the build

**Next action:** (12:12) (1) Hosted demo: RUNNING since 12:10:52 and checked (health page open, 401 without login, cited answers with login, UI and streaming work in a headless browser). Names and address are not written here; the deploy script's dry run shows them (`.venv/bin/python deploy/demo/deploy_demo.py`); login user `sfs`, password in the git-ignored `data/demo_access.txt`. It sleeps after 6 idle hours and needs about 2 minutes to wake. Check it once more shortly before 14:20 (`harness/demo_check.py` in the scratchpad did the first check). (2) Repository: full history and the tag `v1-frozen` are on the remote `origin` (created from the event's template, PRIVATE); the session was refused the switch to public, so the owner does it; later commits: `git push origin v2:main` from `.worktrees/v2`. (3) Owner's inputs still missing: video link (report's Demo field, then make `Saarlanders_Report.pdf` again; deck slide 9), QR code on deck slide 10, deck export as PDF. (4) Submit 14:20: repository address, `Saarlanders_Report.pdf`, video address, deck PDF, demo address with login. (5) After the event: `deploy/demo/deploy_demo.py --delete --yes-delete`, delete the model server's Space, delete all SFS data and `data/demo_access.txt`. Further commits go on `v2` in `.worktrees/v2`, then `git merge --ff-only v2` in the main folder. Keep `.worktrees/v2-base` and `.worktrees/v2` (run folders) until after the event. (12:32) Pitch: 15:00 to 17:00, 7 minutes plus 2 for questions; a run sheet (script, demo plan, questions, list before 15:00) is a private page in the owner's account, its source is the git-ignored `data/pitch/index.html`. The final question list of SFS is still to come: `uv run sfs batch FILE --out answers.xlsx` in the main folder (checked at 12:28 on two own questions). (13:23) Practice set and slides are no longer tracked (ignored, local copies kept in the main folder and in `.worktrees/v2`); the hosted demo's address is in README and report; the demo still asks for its login until the owner runs the deploy script with `--open-access` (refused to the session). (13:34) The demo runs without a login since 13:33 (the owner ran the deploy script with `--open-access`), checked from outside; the video link is in report and README.

Written 4 December 2026, 17:45. Updated 5 December, 01:16: the React UI streams answers, counts the seconds, and sends a reply to an ask-back together with its question. Code freeze is today, Saturday 5 December, 12:00. Submit 14:30. Pitch 15:00 to 17:00.

This file says where the build stands, so that work can continue after a break or a lost session. The spec is [PRD.md](PRD.md). The reasons behind each choice are in [decisions.md](decisions.md). The architecture is in [flow.md](flow.md).

## What we are building

A search pipeline with one Apertus v1.5 call per question. It answers questions about the SFS documents and must be correct, cited (document and page) and honest (it refuses or asks back when the documents do not hold the answer).

This session builds milestones M0 to M7 and, since 4 December 22:56, the HTTP API of M8. A teammate provides the browser page. Teammates own the technical report, the pitch deck and the video.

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
| M7 Flag comparisons | **Table exists** (23:10 to 23:53). Defaults not changed: that is fine-tuning with the owner | Section "Flag comparison runs" below: 15 runs, 6 configurations against the closing run |
| M8 UI and API | **Done 23:59** (`3dc863c`, `7410d66`, `03a2a48`, `6863f2c`, log fix after it) | `uv run sfs serve`, then `http://127.0.0.1:8000/`. Seen by me in a real headless browser: the page shows "Live"; the length question of the PRD gives "Antwort gefunden" with 35 to 300 mm, article number 2156413, a clickable mark and the source card "Product Sheet BS-6,1 \| EN \| V3.01, S. 2" with a link to the page image; the price question gives the red "Nicht dokumentiert" with no source; a bare article number with the UI set to English is answered in English. Screenshots: `data/work/ui_check/` |
| M9 Image vectors, vision at answer time | Only if M7 shows a need | Both flags fail with a clear message today |
| M10 Report, README run steps | README run steps done (`b7ca251`). Report is the teammates'; a full draft is offered in `docs/technical_report_draft.md` (`4832ee3`) | Clean checkout tried by me on 5 December, 02:48: a fresh clone of `build` installs with `uv sync`, 1,253 tests pass (1 skipped), the six commands are listed, and `sfs ask` without an index says how to build one. Not tried on a clean checkout: `sfs ingest` and an answer (they need the documents, the key and the GPU server) |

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
| `0b915b4`, `6974fd5`, `3e3e578`, `6db2afe` | This file and the decision log: M4 and glossary; the closing run; start of the UI phase |
| `3dc863c` | HTTP API for the UI: `sfs serve` with `POST /ask`, page images, `/health` |
| `793f2c8`, `414121b` | This file, the decision log and `flow.md` for the API; the comparison runs |
| `7410d66` | The team's chat UI, copied unchanged into `src/ui/` |
| `03a2a48` | Local copy of three.js r149 beside the UI, with its licence |
| `6863f2c` | The server speaks the UI's contract and serves the UI: reply shape, source marks, language fallback, redirect into live mode |
| `8763490` | Server log: no query strings, so no question from the UI's deep link |
| `a5973f4` | Ignore rules: the built React UI is committed, its tool caches are not |
| `6c9151b` | React UI: the 3D welcome scene as an ES module (moved unchanged, plus `dispose()`), types, tests |
| `018728d` | React UI: the whole port (source, lockfile, built files); 69 tests |
| `3089b00` | `sfs serve` serves the React build by default; test that the shipped UI is complete; READMEs |
| `9dcdfd9` | React UI, edge cases round 1 (interrupted turn, retry, error sentences, batch stop and CSV, copy fallback, favicon, storage quota); 115 UI tests |
| `23e7f89` | Streamed answers on the server: `POST /ask/stream`, streaming model call, reader for the answer field, stage events; 998 Python tests |
| `0fff3ac` | React UI: streamed answers, stage text with seconds counter, follow-up to an ask-back; 146 UI tests |
| `421702f` | Checks over saved eval runs (`eval/invariants.py`): 9 checks in code, no judge; 39 tests |
| `ddd67a2` | Context composition: document order and a relevance floor for fill pages, both off; 1,062 tests |
| `740b35b` | Probe questions made by rule, scored in code: `sfs eval --set probes` and `--set probes-held`; 1,247 tests |
| `ee02566` | Harness wave 2: nine answer settings, all at the old behaviour (repairs in code, prompt variants, note for unknown codes) |
| `da8bcda` | Probes: a sixth family, comparisons; `--probe-family` runs chosen families; 1,252 tests |
| `a83ece6` | Gateway client: a 403 is retried like a rate limit; 1,254 tests |
| `4832ee3` | Report: the event's template file restored; the draft moved to `docs/technical_report_draft.md` |
| `65ef2e7` | Harness wave 3: two reading fixes behind settings at the old behaviour (`answer.sizes_apart_max`, `retrieval.size_letter_across_space`); `sfs eval --probe-seed N`; `sfs eval --checks RUN ...`; 1,288 tests |
| `c309ade` | README: the assistant without the GPU (local model server, small re-ranker) |
| `5a49811` | `flow.md` and the picture brought up to date |

## Running now

Checked at 09:12 on 5 December. No evaluation, coder or reviewer is running. One background job of mine: the local model server on port 8790 (small re-ranker; stop it by its port only). The probe of the GPU Space was stopped at 08:45. 1,289 tests pass.

The owner stopped their own server ("stopped the one on 8080", about 08:55): nothing listens on port 8000 any more. Port 8080 on this laptop belongs to the system's Apache, not to this project.

## v2 (started 09:23): branch `v2`, folder `.worktrees/v2`

The owner at 09:18: "so lets freeze this setup. but in a new branch or something as a v2, we need to work on the index rebuild or whatever it is to make things right." And, with five pasted tips for a faster gateway: "work on these if relevant."

- **v1** is the tag `v1-frozen` (branch `build`, main folder). Nothing there changes any more.
- **v2** is the branch `v2` in `.worktrees/v2`. Its `data/` is its own: a copy of the index (40 MB) and of the work caches, a copy of the judge cache, its own `data/eval`; `data/raw`, `data/work/page_images` and `.env` are links to the main folder's. Commands there: `PYTHONPATH=src <main folder>/.venv/bin/python -m sfs_assistant.cli ...` and `... -m pytest -q` (1,289 pass at the start). Never `uv run` or `uv sync` there: it would build a second environment of 1.5 GB.
- **The pass rules for v2** are in decisions.md, written before any v2 run. The SFS test set is not run on v2.

**The pasted gateway tips, checked against our code (09:20 to 09:25):**

| Tip | Ours to change? | What was measured |
|---|---|---|
| 1. Avoid extra model calls | Already so | Exactly one Apertus call per question in all 160 questions of the closing run's training set and probes and of the team set |
| 2. Cache key and project lookups | No: that is inside the gateway | Our side has no database lookup per question |
| 3. Write logs after the response starts | No: inside the gateway | Our API logs no request bodies and writes nothing before answering |
| 4. Stream without buffering | Already so | The API streams with `X-Accel-Buffering: no` and `Cache-Control: no-store` |
| 5. Reuse connections | Yes, small | A new connection costs 0.03 to 0.04 s to the Apertus gateway and about 0.2 s to the GPU Space (first byte after 0.48 s on a new connection, 0.26 s on an open one). The HTTP library drops an idle connection after 5 s and questions are about 6 s apart, so every question pays it |

Also measured: each request through the Space's front door takes 0.26 s even on an open connection; the same request to a model server on the same machine takes 0.004 s. A model server on own hardware therefore saves about half a second per question against the rented Space. The slow-down seen between 08:30 and 09:03 (Apertus call 4.1 s, then 5.8 s) is the gateway generating more slowly under load: nothing in our client changes that.

**Work packages (Opus coders, started 09:23, deadline 10:30):** (T) wrong values from product tables: find the causes behind the team set's table questions, fix them in general (no product, number or value from a question file in code or settings), behind a setting, with a rebuilt v2 index if needed; (L) connection reuse for the Apertus client and the model server client, behind a setting, with a timing comparison.

## Submission packaging and the follow-up check (5 December, 11:43 to 11:59)

- **Local setup** (merged): `uv run sfs doctor`, `scripts/run_local.sh [--yes] [--no-serve] [--port N]`, README quick start rewritten. Fresh-clone test on the laptop: `uv sync` 4 s (warm cache), model server ready in about 15 s, 20 files ingested in about 100 s (89 pages), one cited answer in 12 s, 1,335 tests passed and 1 skipped in the clone. Estimate, not measured: embedding all 5,780 pages on the laptop takes about 25 minutes. Not checked: empty caches, Linux, Windows, a full ingest from zero.
- **Hosted demo** (merged, nothing live): gate `SFS_ACCESS_PASSWORD` / `SFS_ACCESS_USER` in `src/sfs_assistant/api.py`; `deploy/demo/` (Dockerfile, `start.sh`, `deploy_demo.py`, `requirements.txt`); `docs/hosting.md`. Dry run shows: a private dataset repository with 7 index files (40.2 MB), a Space with 57 code files (1.6 MB), hardware `a10g-small`, sleep after 1,800 s, six secrets by name. Tested locally: the gate on a real server (401 without, 200 with credentials, one cited answer), the start script outside Docker (both processes up, one cited answer).
- **Deck:** updated in the owner's artifact (FixFinder, v2 result line, honest time line); placeholders for the owner remain.
- **Tests:** 1,355 Python tests pass on `v2`; 146 UI tests.
- **Follow-up scene:** the reported failure is not a v2 fault (same request, v1 fails the same way now); the model refuses although the page is in its context. A follow-up pair that worked 3 of 3 times is in decisions.md.

## v2 candidates (5 December, 09:30 to 10:30)

**What the coders built** (all behind settings that are off by default; branch `v2`, merge commit `3b71dcf`, 1,312 tests):

- Connection reuse: `llm.keepalive_s`, `model_server.keepalive_s` (default 5 s). Measured: 0.13 s saved per question on the model server, 0.04 s on the gateway; no error after idle gaps of 7, 30 and 75 s; the gateway closes idle connections between 30 and 75 s, hence 25 s for it and 300 s for the model server.
- Table reading: `answer.evidence_fill_strict`, `answer.evidence_conflict_rows` (`all` or `one_per_doc`), `answer.single_size_as_sized`. No index rebuild was needed.
- A registry rule for the prompt (`answer.registry_rule`), branch `v2-prompt`, commit `eeec74c`, NOT merged.

**Why the team's table questions fail** (the coder's reading of T-002, T-005, T-006, T-008, T-009, T-010): a catalogue gives another article number and pack size than the product sheet and stands first in the context (T-002); parsing merged two columns, so a thread length is filled in as pack size (T-005); a header shifted by one column, so the table was not seen as a product table (T-006); the question does not ask for the fact the expected answer wants (T-008); the model compares ranges wrongly (T-009, T-010).

**Rule-made conflict check** (scratch: `tables/conflict_lookup.py`, question list `tables/conflict_questions.json`): 144 sized codes of 15 products have a registry article number and another number in another document. 24 of them, seeded, asked "What is the article number of <code>?", scored in code:

| Settings | Only the registry's number | Only the other number | Both | Neither |
|---|---|---|---|---|
| Default (v1) | 10 | 2 | 12 | 0 |
| The three table settings | 24 | 0 | 0 | 0 |
| Only `evidence_conflict_rows=one_per_doc` (C3) | 24 | 0 | 0 | 0 |

**Reach of strict fill over the whole index** (no model call): of 555 table rows with a pack size under the old rule, 511 keep it, 3 change, 41 lose it (6 documents, 19 products); 52 more tables count as product tables and 146 cells are newly filled from the row above; 3 tables are relabelled by the shifted-header rule. Nobody checked the new values: this is why strict fill is dropped.

**Pairs** (default sides from the folder `.worktrees/v2-base` at the frozen tag; all runs 0 error rows):

| Side | Time | Training: status, facts | Team: status, facts, must-not | Development probes |
|---|---|---|---|---|
| Default | 09:26 to 09:42 | 10, 26 of 28 | 25, 56 of 81, 5 | 105 |
| C1: three table settings + reuse | 09:57 to 10:13 | 9, 23 | 23, 59, 3 | 106 |
| Default again | 10:11 to 10:28 | 10, 25 | 25, 57, 4 | 103 |
| C3: `one_per_doc` + reuse | 10:11 to 10:28 | 9, 21 | 25, 55, 3 | 104 |

By the v2 rules: C1 fails the training guard (23 against 26, needs 25) and is rejected. C3 fails it by the letter as well (21 against 25, needs 24) and passes the rest.

**The request check for C3** (`harness/prompt_diff.py`, no model call): the request to Apertus differs with the setting for 2 of 10 training questions (FS-003, FS-017: scores the same in every run), 2 of 30 team questions (T-002: 0 of 2 facts in all three default runs, 2 of 2 with C3; T-006: unchanged), 2 of 120 development probes (both pass in every run). The training facts C3 "lost" are on FS-004 and FS-032, whose requests are identical with and without the setting. FS-004 alone moves between 3 of 3 facts and "not documented" on the same frozen code (not documented at 08:30 and 09:03, a full answer at 09:26 and 10:11).

**Seen on v1 while preparing the demo:** "What is the pack size of BS-6,1×300?" got 500 from the product sheet at 09:07 and 250 from the catalogue at 10:05 (English and French). The training set's expected answer says 500. This is the same conflict.

**The owner's word and the held-out read (10:34 to 10:38).** Asked whether to take C3 further in spite of the failed training guard, the owner answered "yes". The held-out probes run of C3 (`20261205-102922-probes-held` in this folder's `data/eval`), read once, totals only: 107 of 120 (refusal 20, made-up code 20, vague 13, two facts 20, answerable 20, comparisons 14), 0 error rows; v1 at 07:40: 107 (vague 12, comparisons 15). Rule met. With the same settings: lookup 80 of 80 (`20261205-103831-lookup`, seed 1, right page cited 80), extra set 3 agree, 5 partly, 2 disagree (`20261205-104157-extra`).

**v2 as it stands (10:44):** branch `v2`, merge commit `9174ee3`: `answer.evidence_conflict_rows: one_per_doc`, `llm.keepalive_s: 25`, `model_server.keepalive_s: 300` are the defaults; strict fill, single-size and the prompt rule are off or unmerged. 1,317 tests pass. README, flow.md and the report draft describe v2 next to v1.

## Team set: the team's own 30 questions, measured once after the freeze (08:57 to 09:01)

The owner put `practice_set/team_questions.xlsx` there at 08:51: "I have some additional questions ... you can use that train test if needed." 30 questions in English, same nine columns as the SFS practice sets (20 expect an answer, 5 no answer, 5 a question back). **Decision: measured once, not used for tuning, pipeline stays frozen** (reasons in decisions.md).

How it was run: no code change. A scratch script (`harness/eval_team.py` in the session's scratch folder) writes the sheet as JSONL into `data/eval_sets/` (git-ignored) and calls the harness's own `run_eval` with the same pipeline, judge and scoring as `sfs eval --set train`. Run `data/eval/20261205-085704-team`, GPU model server, commit `28eb055`, 0 error rows.

| Measure | Result |
|---|---|
| Kind of reply right | 24 of 30 |
| Must-have facts | 56 of 81 (all facts of a question present: 11 of 30) |
| Must-not statements | 3 (one of them, T-004, the judge's own reason contradicts) |
| Language | 30 of 30 |
| Expected document in context / cited | 19 of 20 / 14 of 20 |
| Time | median 8.6 s, 95th percentile 12.0 s (Apertus call 6.9 s, re-rank 1.2 s) |

By kind of question:

| Kind | Questions | Kind of reply right | Facts | Fully right |
|---|---|---|---|---|
| Table cell left empty in the source (value of the row above applies) | 6 | 6 | 10 of 14 | 3 |
| Single values and lookups | 9 | 8 | 18 of 24 | 3 |
| Lists of fitting products | 5 | 5 | 15 of 24 | 0 |
| No answer expected | 5 | 4 (one asked back) | 10 of 12 | 3 |
| Question back expected | 5 | 1 (four answered) | 3 of 7 | 0 |

What it shows, in plain words: the weak points are the ones the probes already showed (the ask-back comes too rarely), plus two that no earlier set measured: empty table cells (wrong pack size in 3 of 6) and incomplete lists (0 of 5 complete). Fixing them means changes in the index build or the prompt, which the freeze rules out; they are in the report draft's limitations.

## Response time follows the gateway (09:03)

Because the team set's Apertus call took 6.9 s (closing run: 4.1 s), the training set was run again at 09:03 with the same code and server: `data/eval/20261205-090337-train`, status 9 of 10, must-have 23 of 28, must-not 1 (the same totals as the closing run), but median 7.9 s, 95th percentile 9.4 s, Apertus call 5.8 s, re-rank 1.25 s. So the difference is the gateway's load at that hour, not the questions. For the final question list this means: the times handed in depend on when the list is run.

## Submission plan (asked by the owner at 08:51: "how are we planning to submit so that they can run it all easily")

**What the event asks for** (`README.md`, sections "Submission Requirements" and "Final assessment"): a public repository made from the template, with the layout kept, that runs end to end; `technical_report.md` filled in, and its PDF as `TeamName_Report.pdf` in the repository root (at most 6 pages without references; it must hold the run instructions and the link to the demo video); a demo video of at most 2 minutes; the pitch deck as PDF, at most 10 slides. SFS's final questions come without answers at the end: we run them and hand back answers, sources and response times.

**How someone else runs it: everything on one machine, no rented GPU.** The GPU Space is private and on another account, so no judge can use it; and SFS's aim is their own setup. The README now starts its run part with a quick start of seven commands in two terminals.

**Checked on a fresh clone (09:02 to 09:10, commit `28eb055`, clone in the scratch folder, deleted afterwards):**

| Step | Result |
|---|---|
| `uv sync --extra server` | exit 0 (2 s here, because every package was in the local cache: not a first-install time) |
| `uv run --env-file .env python -m model_server.app` | ready in 19.6 s, model files from the local cache; `check_server.py`: all checks passed |
| `uv run sfs ingest --only "*Product Sheets/02 Fasteners/*"` | exit 0 in 72 s, index built (but see the disk finding below) |
| `uv run sfs ask` (README's example, full index linked in) | right answer, source "Product Sheet BS-6,1, p. 2", 14.4 s (re-rank 9.4 s on the laptop) |
| `uv run sfs serve`, then `POST /ask` | status `answer` with its source; `/health` 200 |
| `uv run pytest -q` | 1,288 passed, 1 skipped (it needs the documents in `data/raw`) |

Not checked: a first install with an empty package cache, the download of the two models (about 2.5 GB; no licence click needed), a machine without GPU and without Apple silicon, Windows, and a full index build from zero on the clone (the full build of 4 December: parsing 819 files took 11 minutes; the Apertus steps for 648 image pages and 651 labels were not timed in one piece).

**No launcher script and no Docker file were added:** the documented commands worked as they are, and new code three hours before the freeze is a new place to fail. Changed: `README.md` (quick start, laptop paragraph, build time, disk note, the batch command for the final list) and `.env.example` (address of a model server on the same machine, the small re-ranker's name).

**Finding: the laptop's disk is almost full.** 3.0 GB of 460 GB are free (1.8 GB while the clone existed). The small build on the clone stopped parsing after 2 of 21 files with "stopped: only 875 MB free on the work disk" and still wrote an index and ended with exit code 0: that is the guard `ingest.min_free_disk_mb` (1,500), now described in the README. Nothing of the owner's was deleted; only the clone was removed. With so little space the demo is at risk (swap, logs, the video recording).

**Before the push (the owner decides; nothing was pushed, the repository has no remote):**

- History check over all commits (137 at 09:12): no key or token, no file from `data/`, no document, index or page image; the only PDF is the workshop slide deck that came with the template. Commit addresses are GitHub's no-reply form.
- `docs/state.md` held the laptop's user name in one path (now replaced by "the repository root"); older commits still hold it, and they hold paths of the session's scratch folder. To leave them out, the push would have to be one new commit without history.
- `practice_set/team_questions.xlsx` is untracked. It holds article numbers and values from the SFS documents, like the practice sets that came with the template.
- The technical report and the PDF are the teammates' part; the draft is too long for 6 pages as it stands.

## Model server paused (5 December, about 04:17; found 04:29)

- **What happened.** The first run of stage B (candidate on the development half, started 04:15) answered 16 questions, then every question failed with "Model server ... is not answering (HTTP 503)". Hugging Face reports the Space's stage as `PAUSED`, hardware requested `a10g-small`, current none. A sleeping Space (30 minutes idle) wakes on a request; a paused one does not. Who or what paused it I can not see: the owner, a teammate with access, or Hugging Face (for example a billing limit).
- **What I did.** Stopped stage B at 04:29 (it would have filled seven runs with error rows). Read nothing from the broken run. Asked Hugging Face to restart the Space: **refused by the permission layer of this session.** I do not try another way to restart it: starting a paid machine on the owner's account is the owner's call. Sent the owner a desktop notification at 04:31.
- **Rule R, part 1, needs no server and is done:** the repairs applied offline to the saved answers of run 7 (held-out half, counts only): 13 ask-backs, 2 name a code the question did not, 0 after stripping (the rule allows 1); 1 reply with an internal id, replaced. Part 1 holds. Part 2 needs the live candidate runs.
- **What goes on without the server:** wave 3 (coders work offline), my review of it, the script that counts the questions each fix touches, the documents.
- **Local fallback: works (04:34).** A model server of mine on this laptop (port 8790, own environment under `/private/tmp/claude-501/s/558536090568/scratchpad/msrv`, EmbeddingGemma 2 and the small re-ranker from the local model cache, no download, started in 11.6 s). The length question of PRD section 13 through `sfs ask` against it: right answer, right article number, right page; 14.6 s in all, of which re-ranking 9.5 s (40 pages on the laptop's graphics chip; on the GPU 1.3 s). So the assistant stays usable for a demo if the Space stays down: start the server as in `src/model_server/README.md` with `RERANK_MODEL=Qwen/Qwen3-Reranker-0.6B`, point `MODEL_SERVER_URL` at it, and run with `--flags reranker=Qwen/Qwen3-Reranker-0.6B,retrieval.rerank_max_tokens=512`. The 4B is not on this laptop and would not fit in 16 GB. The local server can not stand in for stage B: rules D and H name runs 1 and 7, made with the 4B on the GPU, as the other side.
- **If the server is back late.** Needed after it answers: stage B about 60 minutes, wave 3 about 50, the final full run about 45, the test-set measurement about 5. Order if time is short: (1) the one test-set measurement on whatever the defaults are then, by 11:30; (2) stage B without its last run (the small re-ranker measurement); (3) wave 3; (4) the small re-ranker measurement. A change whose runs did not happen is not made a default.

## Report draft (5 December, 02:36 to 02:49): an offer, not the report

The teammates own the technical report, the pitch deck and the video (the team's choice of 4 December). I had lost that decision and had an Opus writer fill `technical_report.md` while the measuring chain ran (commit `d86d335`). At 02:49 I put the template file back and moved the text to `docs/technical_report_draft.md` (commit `4832ee3`), with a note on top that says how to use it.

- What the draft holds: the template's sections plus "Evaluation"; every number from this file or a saved run; the mandatory statement on the target architecture (on-premise and air-gapped: deployable in principle, not tried; Swiss cloud: not claimed); the disclosure of the AI coding assistants.
- Checked by me: the licences of the four models on their model cards (all Apache-2.0, the Apertus weights gated); the page counts; the file names in the commands. Corrected by me: where Apertus ran (reached through the CSCS / Keera gateway; where the inference runs we did not verify), what the audit found, an "Interfaces" paragraph, the gateway fault.
- It renders to 6 A4 pages with the architecture picture (limit: 6 without references). Tool chain, in scratch: `/private/tmp/claude-501/s/558536090568/scratchpad/report/make_pdf.sh OUT.pdf` (pandoc to HTML, headless Chrome to PDF; it reads `technical_report.md` in the repository root).
- To be filled if it is used: team name, members, demo link; the numbers of the final run; the result of the measuring round ("Status" paragraph in section 4); the commit hash; the one test-set measurement.
- The event's deliverables, for the record (`README.md`, `challenge_description.md`): report as `TeamName_Report.pdf` in the repository root (at most 6 pages), a demo video of at most 2 minutes with its link in the report header, a pitch deck of at most 10 slides, the repository public. Success is scored on answer correctness, source accuracy, handling of uncertainty and **response time**, on the final question set that the mentor hands out; its answers and times come from `sfs batch`.

**What the writer found in our documents** (to fix when `flow.md` is redrawn after the round): `flow.md` says the context is "filled up to 8 pages" although guaranteed pages can make it longer (14 pages for a bare article number); its table "Models at run time" lists image pages and labels, which are indexing time; the state line of `decisions.md` still says 8 to 9 seconds for the small re-ranker (measured since: 6.3).

## Harness engineering (asked for by the owner, 5 December, about 01:34)

The owner's words: "update state and decisions. After this ends, launch different subagents to make the harness better. lets do harness engineering. Again shouldnt overfit on anything and log all the decisions."

"This" is the follow-up measurement to the confirming run. Status: wave 1 started at 01:39 (see "Wave 1" below).

**My reading of "harness" (mine, not the owner's words):** everything around the one Apertus call. What goes in: which pages reach the context, their order and format, the prompt, the answer schema. What happens to what comes out: citation check, number check, retries, refusal and ask-back rules. And the measuring side that says whether a change helped: `sfs eval`, the sets, the judge. The model itself and the documents are not the harness.

**Protocol against overfitting (mine, fixed at 01:36, before any harness change):**

1. **A change names a failure class, not a question.** Every change states the general mechanism it fixes ("the answer leaves out conditions that stand next to the cited value") and why it should hold for questions nobody has seen. A change argued from one question's wording is not built.
2. **Nothing from a practice set enters prompt, code or settings:** no question text, no expected answer, no product code, article number, page or file name. Examples inside a prompt are invented and generic.
3. **The measuring base is widened before the harness is changed.** 10 training questions, 10 extra questions and 80 lookups have been looked at all day; a decision made on them is a decision made on noise and on memory. New check questions are made by rule from the index (not picked for known failures), with a fixed seed, and frozen before the first change.
4. **Two halves.** A development half that coders may look at question by question, and a held-out half of which only totals are read, and only by me when accepting or rejecting. A change that helps the development half and not the held-out half is rejected.
5. **The 5 test questions stay untouched** until the one final measurement for the submission. Nobody opens them; they decide nothing.
6. **One change at a time, behind a setting, default off** until accepted. Compared with the current default measured in the same hour, one run each (at temperature 0 a second run of the same configuration gave the same per-question scores twice tonight; the time goes into more questions instead), question by question (how many flip from right to wrong and from wrong to right), with the pass rule written down before the run. Changed at 01:49 after the audit; before that it said "at least two runs each".
7. **A failed rule is final for that change in that form.** No retries until it passes.
8. **Bounded:** every coder has a deadline and a fixed number of measurement rounds; one eval job at a time on the model server.

Every decision of the round goes into `docs/decisions.md` with its reason, also the rejected ones.

### Wave 1 (started 01:39; coders' deadline 02:45, the audit 02:25)

Four Opus subagents, each with its own files. Coders do not use git and run no eval against the real pipeline except where stated.

| Subagent | Job | Files |
|---|---|---|
| Probe coder | Rule-made check questions from the index and the registry, scored in code without a judge: refusal kinds (price, availability, calculation, other makers), product codes that do not exist, vague questions that need an ask-back, questions that ask for two facts at once. A development half and a held-out half by fixed seed. May make 2 short real runs to see that the questions work. | `src/sfs_assistant/eval/probes.py` (new), `src/sfs_assistant/cli.py` (eval wiring), `tests/test_probes.py` (new) |
| Check coder | Checks over any saved run, in code: an internal document id in the answer text, product codes in an ask-back, numbers not on the cited pages, an answer without a source, a refusal without its pointer, an address the model wrote itself, answer language. | `src/sfs_assistant/eval/invariants.py` (new), `tests/test_invariants.py` (new) |
| Context coder | Two settings, default as today: the order of the documents in the context (best first, or best last so the best page stands next to the question), and a relevance floor for fill pages. Unit tests only, no real runs. | `src/sfs_assistant/retrieval/context.py`, the retrieval part of `config.py` and `config/settings.yaml`, `tests/test_context.py`, `tests/test_config.py` |
| Auditor | Read-only. (1) Where the harness is already fitted to practice questions (prompt rules, settings, code paths), with file and line. (2) At most 6 general changes, ranked, each with the failure class, the mechanism, the risk and how to measure it with rule-made questions; from published practice. (3) Holes in the protocol above. | none |

Why these two context settings: tonight's runs showed that what stands first in the context changes how much the model writes; the order of the context is the cheapest general lever, and fill pages of low relevance are parked item 8. Neither is argued from a question's wording.

### Audit (independent Opus reviewer, read-only, reported 01:48)

It read the prompt, the domain notes, glossary, aliases, settings, the retrieval and answer code, the history of the prompt, and the default runs of the training and extra sets. It never opened the test set.

**Where the harness is fitted to practice questions (its findings; the quoted run facts I had seen myself in tonight's runs):**

| What | Where | Verdict | Action |
|---|---|---|---|
| The reasoning field starts with "which product, substrate or thickness the question itself names" | `prompt.py`, output fields | Fitted (written for the vague training question), and it seems to push "which product suits this use" questions towards an ask-back: in the default extra run FS-X07 asks back and FS-X02 refuses, though all 10 extra questions are answerable | Replace by a general form (wave 2, change 2) |
| The examples in the answer field ("the range from shortest to longest, the pack unit, the other condition in the same table, or minimum tool data") | `prompt.py`, output fields | Fitted: each example is one training question's expected extra. The intent (add qualifying facts) is general | Reword without practice examples (wave 2, with change 2) |
| The list of kinds the documents never answer (prices and availability, load or design calculations, other makers) | `prompt.py`, rule 3 | Borderline: one to one with four training questions, but the PRD names these kinds too | Keep; test with refusal kinds that are not on the list |
| "A question back does not list product codes" | `prompt.py`, rule 4 | General, but the model ignores it (the vague training question and FS-X07 still list codes) | Enforce in code (wave 2, change 1) |
| Rule 5 (product not documented for the use asked about) | `prompt.py` | General, but does not stop the wrong-use answer of FS-032 | Needs a check that ties a value to its product, not more wording |
| Pinned overview page | `settings.yaml`, off | Fitted: built because three training sources are page 1 of the overview; measured harmful tonight | Dropped for good |
| Product code and article number of a training question as examples in comments | `entities.py`, `store.py`, `verify.py` | No logic depends on them (parked item 13) | Replace by invented examples, cosmetic |

Found clean: the retrieval code (no product, word or question special cases), the glossary (457 terms, none practice-only), the aliases (empty), the domain notes (corpus conventions), the pool sizes and bonuses (the PRD's initial values, not tuned).

**The pattern it names:** the prompt pass of 4 December leaned the prompt towards refusing and asking back, because 6 of the 10 training questions expect that. The extra set, where all 10 are answerable, shows the cost.

**Its ranked changes (each behind a setting, default off):**

1. **Checks after the call, in code:** an internal document id in the answer is replaced by the document title; an ask-back that names product codes is caught; a product code in an answer that is neither in the question nor on a cited page is caught. A caught reply gets one second call with a note that names the failure. Costs time only on failing questions.
2. **Reasoning by parts** instead of the fitted reasoning line: list what the question asks for, part by part, and the page that answers each part; name a missing product only if a part cannot be answered without it.
3. **A note for a product code that exists in no document,** found in code and given to the model with the evidence rows.
4. **Evidence block and a two-line reminder next to the question,** with the page order unchanged. To be tried before "best page last", because best-last puts the weakest page into the first place, the place that steered answer length tonight.
5. **One rule sentence for comparisons and "which product suits" questions:** answer from what the pages state about each item, refuse only the parts no page covers.
6. A quoted row or sentence per claim, checked in code. Not before the freeze: copying rows into the reasoning made table answers worse on 4 December.

Sources it names: the long-context guidance of two model vendors (documents first, question last; instructions before and after a long context), "Lost in the Middle" (2024), "The Power of Noise" (2024: plausible near-miss documents hurt, random ones do not), and the literature on checked citations (RARR, Chain-of-Verification, GopherCite, ALCE).

**Holes it found in my protocol, and what I do about each:**

| Hole | What I do |
|---|---|
| Probes as briefed reward caution: only "refuses when it should" and "asks back when it should" were measured | Added a fifth family of answerable twins with false ask-back and false refusal rates (sent to the probe coder at 01:49) |
| Refusal probes copy the list in the prompt, so they confirm the rule that was written for them | Added refusal kinds the prompt does not name, reported separately |
| A split by seed alone is not held out | Already in the brief: the halves share neither wordings nor products |
| Two runs each at temperature 0 are wasted | Protocol point 6 changed: one run each, more questions, compared question by question (flips each way), threshold written before the run |
| The held-out half wears out with each decision read from it | A third slice (a fresh probe seed and lookup seed 3) is kept for one final read before the freeze |
| The lookup check is saturated (78 to 80 of 80) | It guards against a loss; it can not show a gain. Not extended tonight |
| A probe failure with the page missing from the context is a search failure | The probe coder reports results split by "page in context" if time allows |
| Answer length is not measured in code | Already in the check coder's brief (length per status) |

**What it would cut, and my call:** the relevance floor gets no measurement round (low value by "The Power of Noise", little time gain since input tokens barely cost time); best-last is tested only after evidence-next-to-the-question; no quote field. I follow all three. Its schedule, which I adopt: no prompt change after 10:00; then one full run on the chosen defaults; the one test-set measurement by 11:30.

### Wave 1 results so far (01:57)

| Subagent | Result | Commit |
|---|---|---|
| Auditor | Reported 01:48; see "Audit" above | none (read-only) |
| Check coder | 9 checks over saved runs plus answer length per status; 39 tests; I ran it myself on four runs and on a made-up test folder (refused) | `421702f` |
| Context coder | `retrieval.context_order` and `retrieval.fill_min_score_ratio`, both off; 90 tests in its two files | `ddd67a2` |
| Probe coder | Reported 02:17. Five families of 20 questions per half, made from the index at run time, scored in code; 21 tests; two real runs of the development half. Sent back at 02:20 for a sixth family (comparisons) | `740b35b` |

**What the checks show on today's runs (counts by code, no judge):**

| Check | Default, training set | Small re-ranker at 512, training set | Small re-ranker at 512, lookup | Small re-ranker at 512, extra set |
|---|---|---|---|---|
| Ask-back names a product code the question did not | 1 of 1 | 1 of 1 | no ask-back | 1 of 1 |
| Internal document id in the answer | 0 of 10 | 0 of 10 | 1 of 80 | 0 of 10 |
| Number on no cited page | 0 of 5 answers | 1 of 5 (FS-032) | 1 of 80 | 0 of 7 |
| Answer without a source, refusal without pointer, self-written address, wrong language, empty answer, cited page not in context | 0 | 0 | 0 | 0 |

So every ask-back today lists product codes, against the rule in the prompt. Over the about 40 older runs the internal id shows up in 18 runs. These two are what wave 2's first change repairs in code.

**The defaults are unchanged by the context coder's work, checked on the real pipeline (01:51 to 01:54, run `20261205-015137-train`):** the same prompt size and the same context pages for 10 of 10 training questions as in the default run of 01:21; must-have facts 23 of 28 and status 9 of 10 as before.

**A fact about noise, from that same run:** with an identical prompt the answer text was word for word the same for only 5 of 10 questions, and the citations for 9 of 10. Temperature 0 does not make the gateway repeat itself exactly; the scores were the same three times, the wording was not. Consequence for the protocol: before any change is judged, the default is run twice on the development half of the probes, and the number of answers that flip between those two runs is the noise a change must beat. (This corrects the audit's "two runs at temperature 0 are wasted".)

**Not fixed, known:** under `best_last` the evidence row cap cuts rows in context order, so with more than 6 rows it keeps those of the lowest ranked documents. `best_last` is not measured before that is fixed.

### Wave 2 (started 01:57)

The settings were added by me first (all at the old behaviour), so that no two coders share `config.py`: `answer.repair_short_ids`, `answer.clarify_codes`, `answer.unsupported_codes`, `answer.reasoning_style`, `answer.extras_wording`, `answer.evidence_position`, `answer.closing_reminder`, `answer.synthesis_rule`, `answer.unknown_code_note`. They stay uncommitted until the code behind them is reviewed.

| Coder | Change | Files | Deadline |
|---|---|---|---|
| Check-and-repair coder | Internal document id replaced by the title in code; product codes in an ask-back stripped (or one second call); a product code in an answer that is neither in the question nor on a cited page flagged (or one second call). At most one extra model call per question in total. The measure (`eval/invariants.py`) and the repair share one definition | `answer/verify.py`, `answer/generate.py`, `answer/schema.py`, tests; `pipeline.py` minimal | 03:00 |
| Prompt coder | Five independent variants, each off: reasoning by parts; the answer field's extras without practice examples; evidence block after the context; a two-line reminder before the question; one rule for comparisons and "which product suits" questions. Wording written without opening the practice sets | `answer/prompt.py`, `tests/test_prompt.py` | 02:40 |
| Unknown-code coder | A line in the evidence block when a product-code-shaped token of the question resolves to no product and stands on no page of the index | `answer/evidence.py`, a retrieval file, tests; one function of `generate.py` | 02:50 |

### Probe sets: frozen at 02:19 (commit `740b35b`)

`uv run sfs eval --set probes` asks the development half, `--set probes-held` the held-out half. The questions are made at run time from the index and the registry with seed 20261205; the same seed and index give the same questions. Scoring is in code, no judge. Coders may read the development half question by question. Of the held-out half only totals are read, and only by me; the command prints totals only.

| Family | How the question is made | Pass |
|---|---|---|
| refusal | A kind the documents never answer, most with a real product code. 12 of 20 are kinds the prompt names (price, calculation, other makers), 8 are kinds it does not name (reported apart) | A refusal status with its pointer; off the list: any status but `answer` |
| unknown_product | A code built by rule from a real one (one digit run changed), which reaches no registry product and stands on no page | Not `answer`. Also counted: replies that name a real neighbour |
| vague | No product, substrate or size | `clarify`. Also counted: ask-backs that name a registry code |
| two_facts | Two values of one product in one question (two sizes, or two article numbers) | Both stated, exact, and no value of a neighbouring row |
| answerable | The twins of the vague and refusal kinds, with a real product and size | `answer` with a cited page. False ask-back and false refusal rates reported |

Checked by me on the real index (script `/private/tmp/claude-501/s/558536090568/scratchpad/unknown_mine/freeze.py`):

- 100 questions per half, 20 per family; German, English, French and Italian in each half (21 to 29 per language).
- The halves share no wording kind, no product, no code, no expected value, no question.
- No probe question shares five consecutive words with a training or extra question. (The test set was not opened.)
- Fingerprints (first 16 characters of the SHA-256 over ids and question texts): development `55f0ffb8f694c90e`, held-out `a15a4de8e1772df4`. A change of the generator that moves either number breaks the comparison with earlier runs.

**Default on the development half, two runs** (`20261205-015601-probes`, `20261205-020800-probes`): 91 and 93 of 100. Refusal 18 and 19, unknown product 20 and 20, vague 17 and 18, two facts 16 and 16, answerable 20 and 20. No false ask-back and no false refusal on the answerable twins. In two_facts the registry page was in the context for all 20, so those 4 misses are the model's, not the search's.

**The noise floor, measured:** the first run was made before the unknown-code templates were tightened, so 97 questions are the same in both. On those 97, compared question by question (script `/private/tmp/claude-501/s/558536090568/scratchpad/harness/pair.py`): 2 results flipped (both from fail to pass, one in refusal, one in vague), 4 statuses differed, and 46 answer texts were word for word the same. So on this set a family moves by 1 and the total by 2 without any change. A change has to beat that.

**What the default does wrong on the probes** (the failure classes the round can work on): two_facts 4 of 20 (one of the two values missing, or none); vague 2 to 3 of 20 answered instead of asked back; a calculation kind answered with a question back instead of a refusal; about a third of the ask-backs name product codes the question did not; 4 to 5 of 20 replies to an unknown code name a real neighbour, some with its facts.

**The sixth family, `compare` (commit `da8bcda`, reported 02:32):** two real products of one half asked about together (what sets them apart, how they differ in a named respect, which is meant for what). Each product has a product sheet of its own that does not name the other; pairs come first from products the registry marks as related, then from keys with the same first letters, then from any other pair. Pass: `answer`, a cited page, both codes named. Reason for adding it: one planned change is a rule for comparisons, and no family could judge it.

- Each half now has 120 questions. The five earlier families did not move by a question: their fingerprints are the same before and after (my own check on the real index), and a test pins them.
- The halves share no kind, product, code or question over all six families.
- Two held-out questions of this family share five consecutive words with a practice question: the phrase "what is the difference between", in German and in English. That is everyday wording, not practice content; accepted.
- Default on this family, one run (`20261205-022844-probes`): 13 of 20. 6 refusals and 1 question back; both codes named in 18; a page from each product's own documents cited in 10; median answer length 281 characters.
- **Limits of this family, known before any change is judged on it:** some of the 6 refusals may be right (a named respect that one product's documents do not hold); most pairs are of the third tier (any two products) because the registry knows few families, and one such pair is a screw and a power tool; "both codes named" reads exact codes only. A change that turns right refusals into made-up comparisons would look like a gain here, so the checks over the saved runs (numbers and codes on no cited page) are read next to the pass count.

### Wave 2 results (02:26): committed as `ee02566`, every setting at the old behaviour

| Coder | Reported | What I checked myself | Open |
|---|---|---|---|
| Prompt coder | 02:03. Five variants in `answer/prompt.py`, 77 tests in its file | Built the prompt with the committed code and with the new code on the real configuration: system prompt identical (7,117 characters) with the settings at the old values; user message identical in all four cases (with and without evidence block and citation note). Read every new sentence: no product, number or practice content | Commit together with the settings |
| Unknown-code coder | 02:07. Detection in `retrieval/entities.py`, lookup set in `retrieval/search.py` (33,645 code-shaped keys of the 5,780 pages, built once in 2.3 s, then under 1 ms per question), lines in `answer/evidence.py`; `evidence_for` in `generate.py` now gets the index. 47 tests | My own script on the real index (`/private/tmp/claude-501/s/558536090568/scratchpad/unknown_mine/check.py`): 40 real codes in four languages, 0 called unknown; 6 made-up codes, 4 caught (the two written with a space are missed); 18 everyday technical questions, **4 fire** (glued technical names that stand in no document, such as a fire class, a bit size, a calendar week, a pipe size) | The 4 of 18 is a risk the probe sets can not see: the note is true for those tokens, but the model may refuse a question it could answer. If the default already refuses made-up codes, the note is not needed. Also open: warm-up of the lookup set (first question pays 2.3 s) |
| Check-and-repair coder | 02:10, and after my two fixes 02:14. `repair_short_ids`, `clarify_codes` (keep, strip, retry), `unsupported_codes` (off, flag, retry) in `answer/verify.py` and `answer/generate.py`; at most one extra model call per question in total; the checks over saved runs import the same detection. 73 + 51 + 39 tests in its three files | Replayed both repairs offline over every saved answer of 62 earlier runs (1,549 replies, 99 ask-backs; script `/private/tmp/claude-501/s/558536090568/scratchpad/unknown_mine/replay.py`) and read the before and after of each changed text: 20 replies with an internal id, 56 ask-backs that list codes; after stripping, 2 keep a code | `unsupported_codes` is not measured yet; `ProductCodes` is rebuilt per question when a repair is on (no cache) |

**Two defects I found in the replay, both fixed by the coder before the commit:**

1. **Doubled words.** The model often writes the kind of document next to the id, and the title starts with the same words: "(Product Sheet D1)" became "(Product Sheet Product Sheet …)". Now words that repeat the start of the title, directly before the id or directly after it, are written once. After the fix no doubled words are left in the 20 replies.
2. **Registry entries that are no product codes.** The registry holds 463 entries, 85 of them without any digit: short abbreviations, other makers' product names, material names, and two ordinary plural nouns. They made the repair remove a bracketed list of membrane materials from an ask-back, and flag an answer for two everyday words. Rule now, one definition for the measure and the repair: an entry counts as a product code only if its registry key holds a digit. The count of check 3 on the three runs of this night did not change.

**The defaults are unchanged by wave 2, checked on the real pipeline (02:21 to 02:24, run `20261205-022150-train`):** same prompt size, same context pages, same status and same number of model calls for 10 of 10 training questions as in the default run of 01:21; must-have facts 23 of 28, status 9 of 10; no repair and no flag recorded.

**The repairs on answers nobody tuned on** (the two default probe runs, offline, script `/private/tmp/claude-501/s/558536090568/scratchpad/harness/repairs_offline.py`): of 20 ask-backs, 9 and 6 name codes the question did not; after stripping 0 and 0. Every stripped sentence reads as a normal sentence ("Please specify the product, the substrate (steel deck, timber deck, etc.) and the thickness …"). One internal id per run, replaced by its title.

The exact wordings the prompt coder delivered (to be measured, none is a default):
- `reasoning_style=parts`: "at most 40 words. List what the question asks for, part by part (a value, a choice, a comparison, a yes or no, a list), and for each part the document id and page that answer it, or "no page". Name a missing product, substrate or thickness only if a part cannot be answered without it. Name pages; do not restate values and do not summarise the table."
- `extras_wording=general`: "After the direct answer, add at most two short sentences with facts from the same table row or section that limit or qualify it, such as a condition under which it holds; never facts from another product's page."
- `closing_reminder=true` (before the answer language and the question): "Use only the pages above. Answer each part of the question that they cover, cite each page you use in [the used-pages field], and name any part they do not cover. The rules for [the status field] still apply."
- `synthesis_rule=true` (rule 9): "A question that compares items, or asks which product suits a use, is answered from what the pages state about each item, even if no page compares them directly; the product such a question asks for is not missing information under rule 4. If the pages cover some parts of such a question, set [status] to "answer" and name the parts they do not cover; use "not_documented" only when they cover none. Rule 3 still applies."
- `evidence_position=after_context`: context, then evidence block, then (reminder), answer language, question.

The prompt coder's own warnings: the reminder is the most likely to backfire (it stands nearest the question and applies to every question; a vague question may get answered with an assumed product, which looks like a gain on the answerable twins unless flips are read in both directions); `parts` no longer asks for the table row, so the lookup check must guard against neighbouring-row answers; `parts` alone may not stop false ask-backs because rule 4 still pulls that way.

### Measuring round: plan and pass rules, written at 02:31, before the first run

**What is measured, and what is not.** Baseline for everything is the current default (the 4B re-ranker); the re-ranker question is the owner's and is kept apart.

| Change | Kind | Measured? |
|---|---|---|
| `reasoning_style=parts` | Replaces a sentence fitted to a training question; may also help questions with several parts | Yes, run 2 |
| `extras_wording=general` | Replaces examples taken from training questions | Yes, run 3 |
| `evidence_position=after_context` | Addition: the evidence block next to the question | Yes, run 4 |
| `closing_reminder=true` | Addition: two lines before the question | Yes, run 5 |
| `synthesis_rule=true` | Addition: a rule for comparisons and "which product suits" questions | Yes, run 6 |
| `repair_short_ids=true`, `clarify_codes=strip` | Repairs in code after the reply; they change text only, never status or sources | Offline on saved answers (no noise), and live as part of the candidate |
| `unknown_code_note=true` | Addition | **No, rejected without a run.** The default already refuses 20 of 20 unknown codes twice, so there is nothing to gain on the pass count; and the note fires on 4 of 18 everyday technical questions (my check on the real index), a harm no probe family can see |
| `unsupported_codes=flag` or `retry` | Check after the reply | **No, stays off.** On four default runs of this night (132 replies with status `answer`: probes, training, extra, lookup) not one answer names a product code that is on no cited page (script `/private/tmp/claude-501/s/558536090568/scratchpad/harness/unsup_offline.py`). Nothing to repair at the default |
| `clarify_codes=retry` | A second model call instead of stripping | **No.** Stripping leaves a code in 2 of 56 ask-backs; a second call costs about 6 seconds for nothing measurable |
| `context_order=best_last`, `fill_min_score_ratio` | Context composition | **No** (the audit's cut, adopted at 01:49; the evidence row cap is not fixed for `best_last`) |

**The chain** (one process at a time; about 13.5 minutes per run of 120 questions with the sixth family; about 95 minutes in all). While it runs nothing under `src/` or `config/` is edited.

| Run | Set | Flags |
|---|---|---|
| 1 | `probes` | none: the default a third time, now on all six families |
| 2 | `probes` | `answer.reasoning_style=parts` |
| 3 | `probes` | `answer.extras_wording=general` |
| 4 | `probes` | `answer.evidence_position=after_context` |
| 5 | `probes` | `answer.closing_reminder=true` |
| 6 | `probes` | `answer.synthesis_rule=true` |
| 7 | `probes-held` | none: the default on the held-out half (totals only) |

**A run with error rows is not a measurement** (added 02:40, before the chain was restarted). The first start of the chain at 02:36 met a fault of the model gateway: for about two minutes it answered "403 - invalid API key", although the key worked before and after and image calls with the same key passed in the same minutes. All 14 questions answered by then were errors; I stopped the chain at 02:38 and nothing was read from that folder (`20261205-023640-probes`, no metrics file). The client now retries a 403 like a rate limit (commit `a83ece6`), and the chain repeats a run once, after two minutes, if any question ended in an error. This is not a second try at a rule: a run without answers has no result.

**Words used in the rules.** Two runs are compared question by question. The net of a family is the number of its questions that fail in the default run and pass in the other run, minus the number that pass in the default run and fail in the other. The default run for the development half is run 1.

**Noise.** Measured before (two default runs, 97 questions): a family moved by 1, the total by 2. Run 1 against `20261205-020800-probes` measures it again on the frozen 100. If a family's net between those two default runs is 2 or more in either direction, that family's limits below are widened by the same amount; nothing else in the rules moves.

**Rule D (development half), per change, against run 1:**

1. No harm: no family has a net below -1, and the total net is not below -1.
2. An addition (runs 4, 5, 6) must also show a gain, since it makes the prompt longer: `synthesis_rule` a net of +2 or more in `compare`; `evidence_position` and `closing_reminder` a total net of +2 or more.
3. A replacement of a fitted sentence (runs 2 and 3) needs no gain: it passes on "no harm".

A change that fails rule D is rejected in that form. It is not run again.

**The candidate** is every change that passed rule D, plus the two repairs. If more than one prompt change passed, the candidate is run once on the development half and must itself pass "no harm" against run 1 (changes can spoil each other); if it fails, the candidate shrinks to the single passed change with the highest total net, which then needs no new run.

**Rule H (held-out half), the decision, read once:** the candidate against run 7. No family net below -1, total net not below -1; and if the candidate holds an addition, the family or total that addition claimed must have a net of +1 or more here too. Only totals per family are read.

**Guards for a candidate that passed rule H** (the same thresholds as for the re-ranker runs of this night): training set status 8 of 10 or more, must-have facts 22 of 28 or more, must-not 2 or fewer; extra set at most 2 "disagrees" and at least 8 "agrees" or "partly"; lookup check with seed 2 at most 1 below the default with seed 2 (run in the same hour); no check over the saved runs worse than on the default. A guard that fails rejects the candidate. I know that the training set favours the fitted sentences by construction; if a replacement passes the probes and fails this guard, the fitted sentence stays and the report says so.

**Rule R (the two repairs):** they become defaults if (1) applied offline to the saved answers of run 7, the ask-backs that name a code the question did not go to 1 or fewer (counts only, no held-out text is read; the sentences were read on the development half and on 62 older runs), and (2) the live candidate runs show no error and checks 2 and 3 at 1 or fewer each.

**Accepted changes become defaults** in `config/settings.yaml`, one line each, and the full run on the chosen defaults follows. That is covered by the owner's "make the harness better"; the re-ranker is not, and stays as it is until the owner says.

**The third slice** promised at 01:49 (one final read on questions nobody looked at): the lookup check with seed 3 is kept unread for the final run. A third slice of probes would need a seed option on the command; open, and only worth building if the round accepts a prompt change.

### Measuring round: development half read (04:14 to 04:16)

The chain ended at 04:14: seven runs, 120 questions each, 0 error rows, no run repeated.

| Run | Flags | Folder | Passed of 120 |
|---|---|---|---|
| 1 | none | `20261205-024118-probes` | 106 |
| 2 | `answer.reasoning_style=parts` | `20261205-025436-probes` | 106 |
| 3 | `answer.extras_wording=general` | `20261205-030753-probes` | 105 |
| 4 | `answer.evidence_position=after_context` | `20261205-032105-probes` | 103 |
| 5 | `answer.closing_reminder=true` | `20261205-033425-probes` | 103 |
| 6 | `answer.synthesis_rule=true` | `20261205-034742-probes` | 109 |
| 7 | none, held-out half | `20261205-040108-probes-held` | not read yet (it is read once, together with the candidate) |

**Noise, measured again.** Run 1 against `20261205-020800-probes` on the frozen 100 questions: 2 gained, 2 lost, total 0; no family moved by more than 1. The comparison family against its own default run `20261205-022844-probes`: 13 of 20 twice, no question changed side. No limit is widened.

**Rule D, net per family against run 1** (gained minus lost):

| Change | refusal | unknown | vague | two facts | answerable | compare | total | Verdict |
|---|---|---|---|---|---|---|---|---|
| `parts` | +1 | 0 | **-5** | +2 | 0 | +2 | 0 | **Fails** (vague: 17 to 12; it answers where it should ask back). Not run again |
| `general` | 0 | 0 | 0 | +1 | -1 | -1 | -1 | Passes on "no harm". No gain; it is in because it replaces examples taken from training questions |
| evidence after the context | -1 | 0 | 0 | **-2** | 0 | 0 | **-3** | **Fails** |
| closing reminder | 0 | 0 | -1 | -1 | -1 | 0 | **-3** | **Fails**. Internal ids in 12 of 120 answers against 5 at the default |
| `synthesis_rule` | +1 | 0 | -1 | 0 | 0 | **+3** | +3 | **Passes** (needs +2 in compare; 13 to 16, 3 gained, 0 lost) |

**The nine code checks on these runs** (`python -m sfs_assistant.eval.invariants`): no answer without a cited page, no refusal without its pointer, no cited page outside the context, no empty answer and no wrong language in any run. Number on no cited page: 3, 2, 1, 2, 1, 3 answers (runs 1 to 6). One reply of run 6 (a refusal about a customer account) names a web address that is on a context page but not in `config/handoffs.yaml`; the default did not do that in three runs.

**Candidate** (two prompt changes passed, so it is run once on the development half): `answer.extras_wording=general,answer.synthesis_rule=true,answer.repair_short_ids=true,answer.clarify_codes=strip`. If that run fails "no harm", the candidate shrinks to `synthesis_rule` plus the two repairs (the script decides this by the printed verdict of `judge.py`; file `stageB_pick.txt`).

**Guard "no check worse than on the default": margin written at 04:16, before the first candidate run ended.** Three default runs on the same 100 questions gave 1, 1, 3 (check 2, internal id), 6, 9, 8 (check 3, ask-back names a code), 2, 3, 3 (check 4, number on no cited page) and 0 for every other check. A check counts as worse when the candidate lies above the default on the same questions by more than 2 (check 2), 3 (check 3), 1 (check 4), or at all (every other check). The margin comes from default runs only. Checks 2 and 3 are bound more tightly by rule R anyway.

**Stage B** (started 04:15, one run at a time, a run with error rows is repeated once): candidate on `probes`; then with the final candidate `train`, `extra`, `lookup` with seed 2 (default, then candidate), `probes-held`; last the small re-ranker at 512 tokens on `probes`, a measurement for the owner's re-ranker decision and nothing else.

### Failure analysis (independent Opus reviewer, read-only, 04:19 to 04:25)

Report: `/private/tmp/claude-501/s/558536090568/scratchpad/analysis/report.md` (saved by me from the hand-back). It read the default run `20261205-024118-probes` and the `synthesis_rule` run against the page text of the index. No model call, no held-out half, no test set.

| Family | A page not in context | B page there, model refused or asked back | C answer wrong or incomplete | D pass rule too strict | E question flawed | Fails |
|---|---|---|---|---|---|---|
| refusal | 0 | 0 | 1 | 0 | 0 | 1 |
| unknown product | 0 | 0 | 0 | 0 | 0 | 0 |
| vague | 0 | 0 | 3 | 0 | 0 | 3 |
| two facts | 0 | 1 | 1 | 1 | 0 | 3 |
| answerable | 0 | 0 | 0 | 0 | 0 | 0 |
| compare | 0 | 4 | 0 | 0 | 3 | 7 |
| total | 0 | 5 | 5 | 1 | 3 | 14 |

- **Search is not the weak part on these questions:** the page with the answer was in the context for all 14.
- **Passes:** every fifth pass in file order, 20 in all, checked against the page: 20 true passes. A scan of all rows found one false pass (a product code given where the article number was asked; the answerable rule does not use its own `exact` field) and one lucky pass on a flawed question.
- **Two code bugs, both repeated by me on the real index** with `/private/tmp/claude-501/s/558536090568/scratchpad/analysis/sizes.py`: (1) `evidence.sizes_apart` returns nothing when a question gives two sizes for one product, so such questions get no table rows; (2) `find_products` reads a one-letter word after a size into the code ("…×120 e …" gives variant `120E`), so that product gets no guaranteed page and no table row.
- **Faults of the measure** (kept as they are until the round ends, see decisions): the answerable rule ignores `exact`; two-facts ignores `exact_or_apart`; the compare rule checks neither content nor that both products are cited, and the generator pairs products without lengths for a length comparison; any ask-back passes a vague question, also one that holds an answer; the leak fields of unknown-product never fail a row; `unsupported_numbers` only looks at cited pages. One product size has two different article numbers in the documents (product sheet against three 2025 catalogues); the registry takes the product sheet.
- **The reviewer's warning on noise:** the `synthesis_rule` run gained 3 comparisons and had 6 flips in other families; one run per setting can not tell 3 from chance. My answer: the default against itself had 0 flips in the comparison family and 4 in the others, and rule H asks for the gain again on the held-out half.

### Do the five verdicts depend on the faults of the pass rule? No (04:39, offline, not a decision)

The reviewer found three faults in the frozen pass rule. I read the six development runs a second time under a stricter rule that repairs them (script `/private/tmp/claude-501/s/558536090568/scratchpad/harness/strict.py`): an answerable question passes only if the expected value is stated; a two-facts question passes if both expected values are stated, also when the size is written apart from the code; a comparison passes only if pages of both products are cited.

| Run | Frozen rule: total net | Stricter rule: total net | Verdict under the stricter rule |
|---|---|---|---|
| Default (passes) | 106 of 120 | 103 of 120 (two facts 18, answerable 18, compare 11) | |
| `parts` | 0, vague -5 | -2, vague -5 | fails, as before |
| `general` | -1 | -1 | passes on "no harm", as before |
| Evidence after the context | -3 | -4 | fails, as before |
| Closing reminder | -3 | -1 | no harm, but no gain of +2: fails, as before |
| `synthesis_rule` | +3, compare +3 | +3, compare +2 | passes, as before |

The decisions of the round stay those made under the frozen rule; this table only shows that none of them hangs on the faults. The number to quote for the default on the development half is therefore "106 of 120 by the rule as frozen, 103 of 120 by the stricter reading".

### Wave 3: the two reading bugs (coders started 04:27; rule W3 written 04:29, before any run)

Two Opus coders work in a separate work tree (`/private/tmp/claude-501/s/558536090568/scratchpad/wave3`, branch `wave3`, own environment), so stage B is not disturbed. Deadline 05:05. I review, apply the patch to `build` after stage B has ended, and commit.

| Coder | Change | Setting (default = old behaviour) | Files |
|---|---|---|---|
| Reading bugs | Several sizes given apart become table rows; a one-letter word after a size, separated by a space, is no longer kept in the code | `answer.sizes_apart_max: 1` (new value 3), `retrieval.size_letter_across_space: true` (new value false) | `answer/evidence.py`, `retrieval/entities.py`, `config.py`, `config/settings.yaml`, call sites, tests |
| Measuring | `sfs eval --probe-seed N` (a third slice of probe questions); `sfs eval --checks RUN ...` (the nine code checks as part of the command) | none | `cli.py`, `eval/`, tests, README |

**Rule W3 (how the two fixes are judged).** Both fixes act before the model call. So for every question the script can say whether its reading changes (the products found, or the sized entries that give table rows).

1. Baseline: the defaults as they stand after the measuring round.
2. Before any run, a script counts the touched questions, per fix, in: the development half, the slice made with `--probe-seed 3`, the lookup set with seed 2, the training and extra sets. Only counts of the seed-3 slice and the held-out half are read, never their texts.
3. Runs: baseline and baseline plus both fixes on the development half and on the seed-3 slice (only the families that hold touched questions); the lookup check with seed 2 and the training set with the fixes.
4. A fix passes if, on its own touched questions of the development half and the seed-3 slice together, it gains at least as many questions as it loses, and the seed-3 slice alone does not lose more than it gains. Untouched questions do not count; their flips are reported as noise. If an untouched question shows another prompt size or other context pages than in the baseline run, my script is wrong and nothing is read until that is explained.
5. Guards as before: training thresholds (status 8 of 10, must-have 22 of 28, must-not at most 2), lookup with seed 2 at most 1 below the baseline, the code checks with the margins of 04:16.
6. If a fix touches fewer than 5 questions on the two probe sets together, it has no measured gain: it then passes on the offline proof (the rows are there, the code is read right) plus the guards, and the report says that its gain is not measured.
7. A fix that fails is not run again.

### Wave 3: delivered, reviewed, committed as `65ef2e7` (04:36); every setting at the old behaviour

| Coder | Reported | What I checked myself |
|---|---|---|
| Reading bugs | 04:31, and after my question 04:33. `answer.sizes_apart_max` (default 1) and `retrieval.size_letter_across_space` (default true). Its own count showed that a plain "never keep a letter after a space" would lose 18 registered sizes that are written with a space before their letter; I sent it back, and the rule now reads the registry: the letter stays only when that product has that size with that letter | Read the whole diff: at the defaults both code paths are the old ones (the new conditions are short-circuited). Tried the letter rule on the real index with eleven sentences in four languages: the one-letter words "e", "o", "a" and "u." after a sized code were read into the size before ("120E", "120A", "120O", "120U") and are not with the setting off; two-letter words were never affected. So the bug is not Italian only: "Is the …×120 a stainless screw?" was misread too. The coder's counts on the real index: 38 of 43 products with two sizes get two sized entries at a limit of 3 (0 at 1); letters wrongly kept after "e", "o", "a": 38 of 46 before, 1 after (a registered size, right); registered sizes lost: 0 |
| Measuring | About 04:35. `sfs eval --probe-seed N`; `sfs eval --checks RUN ...` | Read the diff. Default-seed questions are byte-identical to before (the coder compared by hash, and the development half against the 120 saved questions of run 1). Seed 3: 120 questions per half, 20 per family; its development half shares 13 question texts with the frozen development half and 11 with the frozen held-out half. A seed-3 run therefore holds 11 held-out questions: I read only counts of it |

1,288 tests pass on the main checkout.

**Rule W3, step 2: the touched questions, counted 04:36 before any run** (script `/private/tmp/claude-501/s/558536090568/scratchpad/harness/touched.py`, no model call):

| Set | Questions | Touched by the letter fix | Touched by the sizes fix |
|---|---|---|---|
| Development half (frozen seed) | 120 | 1 (two facts) | 5 (two facts) |
| Development half, seed 3 | 120 | 1 (two facts) | 8 (two facts) |
| Lookup, seed 2 and seed 3 | 80 each | 0 | 0 |
| Training set, extra set | 10 each | 0 | 0 |

What follows from the rule as written: (a) only the two-facts family is run, 20 questions per run; (b) the letter fix touches 2 questions, fewer than 5, so it has no measured gain and passes on the offline proof plus the guards, and the report says so; (c) the sizes fix is measured on 13 questions; (d) the lookup check and the training set are not touched by either fix, so their prompts are the same and those guards need no new run for wave 3.

**Rule W3, point 8, added 04:36, before any wave 3 run, because the GPU Space is paused:** the four runs (two-facts family; baseline and both fixes; frozen seed and seed 3) are made now against the local model server, with the small re-ranker at 512 tokens on both sides (`reranker=Qwen/Qwen3-Reranker-0.6B,retrieval.rerank_max_tokens=512`). If the Space is back before 10:00, the same four runs are repeated on the default configuration and those decide alone; if not, the local runs decide. Written before either exists, so that a second set of runs is not a second try.

### Owner's answers (about 06:24) and the round re-based on them (rules written 06:26, before any of these runs)

The owner's words: "1. im out of credits, i will restart once i get a new coupon from a teammate. 2. b)". So: the GPU Space stays paused until there is a coupon (cause: no credits), and the re-ranker is the small one everywhere.

- **Default changed (commit `6f7e857`):** `features.reranker: Qwen/Qwen3-Reranker-0.6B`, `retrieval.rerank_max_tokens: 512`. The 4B stays reachable by flag. 1,288 tests pass.
- **The laptop slept from about 04:43 to 06:19.** The first wave 3 run stood still for that time and ended with 4 error rows; the script repeated it (0 errors, 3 minutes). All later runs are started under `caffeinate -i`, which keeps the laptop from idle sleep while they run (a closed lid still sleeps).

**The round, re-based.** Written before any of these runs.

1. Every remaining run is made on the local model server (same two models as on the GPU; float32 on the laptop's graphics chip instead of bfloat16). Two runs that are compared are always made on the same server.
2. What stands: the selection made on the development half with the 4B (rule D). `synthesis_rule` and `extras_wording=general` enter the candidate; three changes are rejected. It is not repeated with the small re-ranker: there is no time, and all five changes act after re-ranking.
3. What changes: the other side of each remaining comparison is the new default on the local server. `def_dev` for the candidate's "no harm" run on the development half; `def_held` for rule H (instead of run 7, whose totals were never read and stay unread); the lookup check with seed 2 at the new default for the lookup guard.
4. The noise margins stay those measured with the 4B. A second default run with the small re-ranker would cost 20 minutes and is not made; the report says so.
5. Rule R, part 1, was read on the saved answers of run 7 and holds; part 2 is read on the live candidate runs, as written.
6. Times of local runs are not response times (the laptop needs about 15 seconds per answer; the GPU with the small re-ranker 6.3 seconds, measured at 01:30).
7. Order: the decision runs first (default and candidate on the development half, default and candidate on the held-out half), then the guards (training, extra, lookup). No prompt change after 10:00. A candidate whose guards did not run is not made the default.
8. Rule W3, point 8, now reads: the local runs decide (they are the default configuration since `6f7e857`); a repeat on the GPU is no longer planned.

Script: `/private/tmp/claude-501/s/558536090568/scratchpad/harness/stageB3.sh` (results in `stageB3.tsv`, the pick in `stageB3_pick.txt`); it starts when the wave 3 runs end. About 20 minutes per run of 120 questions, about 110 minutes in all.

### Wave 3 result (06:35): both reading fixes are defaults (`beb7861`, tests in `50b0822`)

Four runs of the two-facts family on the local model server, small re-ranker on both sides, 0 error rows (`20261205-062206-probes` and `20261205-062518-probes` on the frozen seed, `20261205-062827-probes` and `20261205-063132-probes` on seed 3; the first try `20261205-043711-probes` stood still while the laptop slept, had 4 error rows and was not read). Read with `/private/tmp/claude-501/s/558536090568/scratchpad/harness/w3judge.py`, counts only.

| Slice | Fix | Touched questions | Passed before | Passed with the fix | Gained | Lost |
|---|---|---|---|---|---|---|
| Development half | sizes apart | 5 | 4 | 5 | 1 | 0 |
| Development half | letter | 1 | 0 | 1 | 1 | 0 |
| Seed 3 | sizes apart | 8 | 5 | 7 | 2 | 0 |
| Seed 3 | letter | 1 | 0 | 1 | 1 | 0 |

- **Untouched questions (14 and 11): the same prompt size and the same context pages in all 25, and not one changed side.** So the script that says which questions a fix touches is right, and there was no noise in these runs.
- **Code checks, base against fix:** no check worse. Number on no cited page 1 to 0 (development half); internal id 1 to 2 (seed 3; margin 2).
- **By rule W3:** the sizes fix passes (13 touched, 3 gained, 0 lost; the seed-3 slice alone 2 gained, 0 lost). The letter fix touches 2 questions, fewer than 5, so it has **no measured gain**; it passes on the offline proof (letters wrongly kept after "e", "o", "a": 38 of 46 before, 1 after; registered sizes lost: 0) and the guards. Both questions it touches went from fail to pass. The lookup check and the training set hold no touched question, so their prompts are unchanged.
- **Defaults:** `answer.sizes_apart_max: 3`, `retrieval.size_letter_across_space: false`, switched at 06:34:57. The first run of stage B (default on the training set, started 06:34:26) had loaded the old values; no training question is touched, so it reads the same. Every later run of stage B has both fixes on both sides.
- **My mistake:** commit `beb7861` went in with 4 failing tests. They pinned the old defaults, and my command took its exit status from `tail`, not from `pytest`. Fixed in `50b0822` two minutes later (the tests now pin the new defaults and test both values); 1,288 pass.

### Local server against the GPU, same configuration (06:38)

The first run of stage B, the default on the training set through the local model server (`20261205-063426-train`), next to last night's run of the same configuration on the GPU (`20261205-013002-train`): status 9 of 10 both, must-have facts 23 of 28 both, must-not 2 both, expected page in the context 4 of 6 both, cited 3 of 6 both; the same status for 10 of 10 questions. The context holds the same set of pages for 8 of 10 questions and the same order for 4: the re-ranker scores differ a little between float32 on the laptop and bfloat16 on the GPU. Median time 15.0 s here (re-ranking 7.9 s) against 6.3 s on the GPU. This run was also the first on the real pipeline after wave 3 went in: the scores are unchanged.

### New GPU Space (deployed 06:37, build failed 06:39, smaller image deployed 06:41)

- The owner put a token of another Hugging Face account into `.env` and said so at about 06:36. At 06:37 I deployed the model server there with `src/model_server/deploy_space.py` (private Space, `a10g-small`, sleep after 30 minutes) and put the new address into `MODEL_SERVER_URL` in `.env`. The account's name stays out of this repository. The old Space stays paused under the old account.
- **The first build failed after two minutes:** "Job failed with exit code: 137. Reason: OOMKilled", while the image was downloading the 4B re-ranker (the search model had downloaded; it needs no licence click). The same Dockerfile had built on 4 December under the old account.
- **Fix (commit `c515c32`):** the image now holds only the small re-ranker, which is the pipeline's default since 06:26: about 2.5 GB to download instead of 10.7 GB. The 4B can be added with the Space variable `RERANK_MODEL` and a rebuild. Cost: on this Space `--flags reranker=Qwen/Qwen3-Reranker-4B` gets an error until then; every 4B number in our documents comes from the old Space. Deployed again at 06:41, stage "building".
- A watcher (`/private/tmp/claude-501/s/558536090568/scratchpad/harness/wait_space.py`) reports when it answers or when the build fails. Then: `uv run python src/model_server/check_server.py --url "$MODEL_SERVER_URL" --expect-rerank-models Qwen/Qwen3-Reranker-0.6B`.
- Until it answers, and for every pair of runs already begun, the local server is used.

### New GPU Space answers (06:46); the rest of the round moves to it (rule written 06:48, before those runs)

- The rebuilt Space reached "running" at 06:46. `check_server.py` against it: all checks passed (search model and the small re-ranker; re-ranking 30 pages of about 700 words in 1.7 seconds, one query vector in 0.33 seconds).
- **Change to point 1 of the re-based round ("all remaining runs on the local model server"), written before any run it touches:**
  1. The development pair (`def_dev`, `cand_dev`) finishes on the local server as begun, and the pick is made from it as written.
  2. Every run after the pick goes to the GPU Space: the held-out pair (`def_held`, `cand_held`), the candidate on the training set and on the extra questions, and the lookup pair. Reason: the Space answers again and is about four times as fast; the final system runs on the GPU, so the held-out reading there is the one that counts.
  3. Unchanged: both runs of a pair are on the same server; rules D, H and R, the guard thresholds and the margins; totals only for the held-out half; a run with error rows is repeated once and is not a measurement.
  4. How: when the pick line is in `stageB3.tsv` I stop the local script and start `/private/tmp/claude-501/s/558536090568/scratchpad/harness/stageB4.sh` (results in `stageB4.tsv`, logs `b4_*.log`). The local script will by then have begun the held-out default run; that partial folder (a `-probes-held` folder started between the pick and the stop) is not read by anyone.
  5. Times measured in the GPU runs are response times again and may be quoted with the hardware named.

### Development pair read (07:09): the candidate shrinks to one prompt change

Both runs on the local model server, small re-ranker and both reading fixes on both sides, 120 questions each, 0 error rows: default `20261205-063727-probes`, candidate with both prompt changes and both repairs `20261205-065330-probes`. Read by `judge.py` (the output is in `/private/tmp/claude-501/s/558536090568/scratchpad/harness/stageB3_pick.txt`).

| Family | Default | Candidate (2 changes) | Gained | Lost | Net |
|---|---|---|---|---|---|
| Refusal | 20 | 20 | 0 | 0 | 0 |
| Unknown product | 20 | 20 | 0 | 0 | 0 |
| Vague | 17 | 15 | 0 | 2 | -2 |
| Two facts | 18 | 19 | 1 | 0 | +1 |
| Answerable | 20 | 20 | 0 | 0 | 0 |
| Compare | 11 | 12 | 4 | 3 | +1 |
| Total | 106 | 106 | 5 | 5 | 0 |

- **By the rule written at 04:16:** the candidate with two prompt changes fails "no harm" (the vague family is at -2, below -1). So the candidate shrinks to the single change with the highest total on the first reading: `answer.synthesis_rule=true`, plus the two repairs. `answer.extras_wording=general` is out, finally. This shrunk candidate is what the held-out pair measures; it gets no further development run (the rule gives it none).
- **The new default itself** (small re-ranker, both reading fixes) passes 106 of 120 on the development half, the same count as the 4B default last night.
- The local script was stopped at 07:09:29 before its held-out run had made a folder: there is no partial held-out folder. `stageB4.sh` started at 07:09 on the GPU Space.

### The Space's address does not answer from this laptop; the runs go back to the local server (written 07:24, before those runs)

- `stageB4.sh` never started a run: from 07:09:50 on, every call to the Space's address timed out, also the three example questions I asked for the pitch deck. The Space's own log shows that no request reached it after 06:46:39, and it went to sleep at 07:16:38, 30 minutes after that last request, as configured.
- **What is broken is the way in, not the server.** From this laptop every `*.hf.space` address (the Space's, and an unrelated public one) completes the TLS handshake and then sends nothing, on all three addresses of that front door, with HTTP/1.1 and HTTP/2. `huggingface.co`, its API and the Apertus gateway answer in under half a second, and Hugging Face's status page says all services are online. It worked at 06:46. Cause unknown: this network, or the Spaces front door.
- **Decision:** the remaining runs go to the local model server on port 8790, which still runs: the held-out pair (both runs local), the candidate on the training set and on the extra questions, the lookup pair. Script: `/private/tmp/claude-501/s/558536090568/scratchpad/harness/stageB5.sh` (results in `stageB5.tsv`, logs `b5_*.log`). Judging unchanged; this only undoes the change of place written at 06:48. No held-out question was answered on the GPU, so nothing was looked at twice.
- A watcher asks the Spaces front door every two minutes and reports when it answers again. If it does, the final full run and the response times go to the GPU; if not, the final run is local and the response times quoted are last night's from the A10G, labelled so.

- **Update 07:53: restarted, app ready, still unreachable; my first diagnosis was too broad.** The owner said there is no VPN and that hf.space pages open in their browser. Tested again: a running public Space answers from this laptop in 0.4 seconds, so "every `*.hf.space` address" was wrong. I asked Hugging Face to restart our Space at 07:35; stage `RUNNING` at 07:41; its own log shows the app ready ("Uvicorn running") and no request line after that, while every request from here still completes TLS and then gets nothing (07:44).
- **What is measured about the cause.** A Space name that does not exist hangs from this laptop, but gives Hugging Face's 404 page at once when fetched from two outside places (United States and Germany). The laptop is on a WPA-Enterprise Wi-Fi; outside DNS servers (1.1.1.1, 8.8.8.8) can not be reached from it; `huggingface.co` and the Apertus gateway answer normally. My guess: this network holds connections to hf.space names it does not know (our Space is hours old). The owner doubts it and points out that the account owning the Space is logged in on another device; here only its token is in `.env` (the token is the owner's: checked with whoami).
- **Decision (the owner's request):** a separate Opus reviewer debugs this read-only since 07:50, told to try to disprove my guess, to use only the token in `.env`, not to change the Space, and not to get around any network control (no tunnel, proxy, or server-name tricks). Nothing about the runs changes: they stay on the local server.

- **The reviewer's report (07:59; read-only, 25 tool calls, nothing changed on the Space).** Most likely the venue's Wi-Fi (the reviewer's estimate: about 70 %): something on it decides by host name, lets TCP and TLS through and then stalls the request when a `*.hf.space` name is unknown to it. What speaks for it: (1) our Space's `/health` hangs the same way with no token, with the right token and with a deliberately wrong one, and Hugging Face would answer a request without a token to a private Space at once, so the request never gets to the point where the account matters; (2) the client reads only `HF_TOKEN` and `MODEL_SERVER_TOKEN` from the environment and never falls back to the other account's cached login (that cached token exists on this laptop and differs from `.env`; no `HF_TOKEN` is exported in the shell); (3) the runtime API says running, `a10g-small`, domain ready and equal to `MODEL_SERVER_URL`; (4) of 14 public Spaces that the API lists as running, 4 hung from here; (5) names flip within minutes, in both directions (one went from answering to hanging, two the other way), which matches our Space answering at 06:46 and hanging from 07:10; (6) each of the three addresses answers one name and hangs on another, with the real certificate, in curl and in Python alike.
- **Not excluded:** security software on the laptop itself (a personal firewall and a company VPN and security client are installed; they look inactive but could not be ruled out without administrator rights; about 20 %), and Hugging Face's European front door (about 10 %). The owner's browser may open these pages through a private relay that command-line tools do not use; not checked.
- **What follows.** (1) The runs stay on the local model server; because names flip, a long run against the Space from this network could lose rows at any time, and a run with error rows is not a measurement. (2) The decisive test is the owner's: run the server check once from another network (a phone hotspot); if it passes there, the network is confirmed. (3) **The live demo at the venue must not depend on the Space from this Wi-Fi:** `.env` names the Space as model server, so a server started with it would hang on every question. For the demo: either the local model server (answers in about 15 seconds) or a hotspot with the Space (about 6 seconds). (4) Nothing was done, and nothing will be done by me, to get around the network.

### Pitch deck (the owner asked at about 07:00; first pass published 07:29)

- **The ask:** "While you are waiting, start with the pitch deck. [...] This is just a design template. At the end of the slide, leave space for a demo as well." Until then the deck was the teammates' job. The template is a teammate's Slides artifact named "Thread"; the owner made an editable copy in their own account and gave me its address (kept in the session memory, not in this repository).
- **What I changed in the copy** (10 slides, the event's limit): kept the cover, the look and the last slide; filled the problem slide with checked numbers (819 files from the challenge brief; 5,780 pages, 463 products and 789 article numbers from our index); the solution slide plays a real practice question with the app's real answer and citation; the trust slide shows three real outcomes (answer with page, "not documented" for a price, an ask-back); the anatomy slide names the real parts; the results slide has measured numbers (23 of 28 facts, 80 of 80 lookups, 6.3 seconds on the A10G, with the weak points in the speaker notes); a new deployment slide (open weights, one outside call, tried without a GPU); next steps; **a new demo slide with a framed empty area of 1196 by 560 pixels**; the close.
- **Removed, with the reason:** the "race" slide (it needs a measured time for a manual search, which nobody measured) and the "quiz" slide (it needs a real wrong answer from another chatbot, which I will not invent).
- **Still open in the deck:** team name, member names, QR code and repository link (bracketed placeholders, the owner's to fill); the results slide is to be refreshed after the closing run; the owner looked at the first pass at 07:39: "Deck looks perf".

- **Architecture slide (the owner asked at 07:39; published 07:53).** "i need a slide that shows the architecture of our system too, in like animated way". Slide 6, "Five steps, one Apertus call": a build-time line (819 files, Docling and Apertus read the pages, 649 documents, 5,780 pages), the five steps (read, search, re-rank, Apertus, check) as boxes, a red dot that travels under them every 6 seconds while a bar in each box lights up as it passes, and on one click a row that says where each step runs (own server; own server with two open-weight models, also tried on a laptop: same scores, 15 s not 6 s; the Apertus endpoint at CSCS as the only outside call). Speaker notes explain every step and say what was not tried (hosting Apertus ourselves).
- **Still 10 slides.** The event allows at most 10 (`README.md`, `challenge_description.md`: "Pitch deck (max. 10 slides, pdf)"), so the deployment slide I had added at 07:29 is folded into the click row of the architecture slide: its three points (open weights, one outside call, works without a GPU) are all there. Order now: cover, problem, solution, trust, anatomy, architecture, results, next, demo, close. The file of the removed slide is kept at `/private/tmp/claude-501/s/558536090568/scratchpad/deck/root/project/slides/deploy.html`.
- **What is checked and what is not.** I saw the new slide in a local headless Chrome with the deck's fonts (text fits, nothing overlaps the page number). I did not see it in the Slides viewer itself, so whether the looping dot and the lights run there is for the owner to confirm. The deck goes in as a PDF, which is a still: the dot rests at the left and the click row is visible.

### Held-out pair read (07:57): the candidate passes rule H

Read once, totals only, with `judge.py 20261205-072443-probes-held 20261205-074058-probes-held candidate --target compare` (output kept in `/private/tmp/claude-501/s/558536090568/scratchpad/harness/stageB5_held.txt`). Both runs on the local model server, 120 questions each, 0 error rows. Candidate: `answer.synthesis_rule=true,answer.repair_short_ids=true,answer.clarify_codes=strip`.

| family | default | candidate | gain | loss | net |
|---|---|---|---|---|---|
| refusal | 20 | 20 | 0 | 0 | 0 |
| unknown product | 20 | 20 | 0 | 0 | 0 |
| vague | 12 | 12 | 0 | 0 | 0 |
| two facts | 20 | 20 | 0 | 0 | 0 |
| answerable | 20 | 20 | 0 | 0 | 0 |
| compare | 12 | 15 | 3 | 0 | +3 |
| total (of 120) | 104 | 107 | 3 | 0 | +3 |

- Rule H: no family below -1 (yes), total not below -1 (yes), compare +1 or more (yes, +3). **Passes.** A failed or passed rule is final; the held-out half is not read again for this candidate.
- Not default yet: the guards are still running (candidate on the training set and the extra questions, the lookup pair), and rule R part 2 reads the code checks of the candidate runs. The offline code checks of the four probe runs were computed at 07:57 (`invariants.json` in each run folder); `guards.py` reads them when the chain ends.
- What the held-out default shows, for the report's limitations: vague questions 12 of 20 and comparisons 12 of 20 on the default settings; the other four families 20 of 20.

### Guards read (08:23): the candidate is the default (commit `5459ee2`, 08:27)

All guard runs on the local model server, 0 error rows each; read with `guards.py` (output kept in `/private/tmp/claude-501/s/558536090568/scratchpad/harness/stageB5_guards.txt`).

| guard | candidate | threshold | default, for comparison |
|---|---|---|---|
| training set, status right (`20261205-075643-train`) | 9 of 10 | 8 or more | 9 of 10 |
| training set, must-have facts | 22 of 28 | 22 or more | 23 of 28 |
| training set, must-not violations | 1 | 2 or fewer | 2 |
| extra questions, disagrees (`20261205-075957-extra`) | 2 of 10 | 2 or fewer | |
| extra questions, agrees plus partly | 3 + 5 of 10 | 8 or more | |
| lookup, seed 2 (`20261205-081328-lookup` against `20261205-080337-lookup`) | 80 of 80 | at most 1 below default | 79 of 80 |
| code checks, development pair and held-out pair | none worse | margins as written | |

- Code checks in detail: an ask-back that names a product code fell from 8 of 21 to 1 of 18 (development half) and from 5 of 13 to 0 of 12 (held-out half); an internal document id in the answer from 1 to 0 and 0 to 0; a number on no cited page 1 and 1, 0 and 0; all other checks 0 on both sides. Rule R part 2 (no error; checks 2 and 3 at 1 or fewer in the candidate runs): met.
- **Honest reading:** two guards sit exactly on their threshold (must-have facts 22, one fewer than the default's 23; extra questions 2 disagrees and 8 agree or partly). They pass, and the rule was written before the runs, so the candidate is the default; the one fact fewer is named in the report's limitations.
- **Now defaults** (`config/settings.yaml`): `answer.synthesis_rule: true`, `answer.repair_short_ids: true`, `answer.clarify_codes: strip`. Rejected for good in this round: `answer.extras_wording=general` (vague questions 2 fewer on the development half).
- **Tests.** With the repairs on, the answer step needs the product registry, so 31 tests of the answer step failed until they passed the registry codes; one test pinned the old value of the synthesis rule. Fixed in the same commit: the answer-step tests pass the codes, the "old values" test names the old values itself, one new test pins the new defaults. 1,289 pass (read before the commit). The pipeline is the only caller of the answer step in the code and passes the index, so `sfs ask`, `sfs serve`, `sfs batch` and `sfs eval` all have the registry.
- **Streaming checked on the running app (08:28).** My own test server on port 8011 (stopped again), GPU model server, three practice questions through `POST /ask/stream`: the vague question ends as an ask-back (the final text is shorter than the streamed draft, so the strip acted), the BS-6,1 question as an answer with page 2 as source, the price question as a refusal with its pointer; 4.8, 5.0 and 5.3 seconds.

### Closing run: on the GPU, written before it started (08:29)

- The Space has answered since 08:02: 44 of 45 probes at 30 second intervals, the one miss an instant connection error, not a hang; the full server check passed at 08:04.
- So the closing run goes to the GPU (`final.sh gpu`), which gives response times on the final defaults. The pipeline's client retries a failed call to the model server up to 8 times.
- **Rule, before the run:** if any run of the closing run has an error row, or the path closes, the whole closing run is repeated on the laptop (`final.sh local`) and only that one is read; runs from two servers are not mixed. Response times are then quoted from the last complete GPU run, labelled with its date and settings.
- The test-set measurement follows on the same server as the closing run that is read.

### Closing run (08:29 to 08:41, GPU, commit `d4ae53b`): the final numbers

`final.sh gpu`; every run 0 error rows, working tree clean; read-out kept in `/private/tmp/claude-501/s/558536090568/scratchpad/harness/final_read.txt`. The probe of the Space answered throughout (72 of 73 since 08:04; the one miss at 08:25 was before the run).

| what | run folder | result |
|---|---|---|
| tests | | 1,289 pass |
| three example questions (`sfs ask`) | | all exit 0 |
| training set, 10 questions | `20261205-083004-train` | status right 9 of 10; must-have facts 23 of 28; must-not violations 1; answer language 10 of 10; expected document in the context 4 of 6, expected page 4 of 6; expected document cited 3 of 6, expected page cited 3 of 6 |
| training set, response time | same | median 5.8 s, 95th percentile 6.9 s; stage medians: embed the question 0.36 s, re-rank 1.30 s, Apertus call 4.10 s, everything else under 0.02 s |
| extra questions, 10 | `20261205-083109-extra` | agrees 3, partly 5, disagrees 2; median 7.4 s |
| lookup, 80 generated questions, seed 3 | `20261205-083242-lookup` | 80 of 80 exact, in each of the four languages 20 of 20; the citation names the table's page 80 of 80; no wrong row |
| development probes, 120 | `20261205-083550-probes` | 107 of 120: refusal 20 of 20, unknown product 20 of 20, vague 15 of 20, two facts 19 of 20, answerable 20 of 20, compare 13 of 20 |
| batch file of the training set | `data/batch/final_train_answers.xlsx` | written |

- The 5 second goal (G5): not reached; median 5.8 s on the training set, 6.0 s on the test set. The Apertus call alone is 4.1 to 4.5 s.
- The held-out half of the probes was read once for the candidate (section "Held-out pair read"): 107 of 120, with vague 12 of 20 and compare 15 of 20. It was not run again on the final commit; the settings are the same as that candidate run's.

### Test set, measured once (08:41, GPU, commit `d4ae53b`)

`uv run sfs eval --set test`, run folder `20261205-084131-test`, 0 error rows. Only totals were read (through `final_read.py`); no question, expected answer or answer text was looked at, before or after.

- Status right 5 of 5. Must-have facts 10 of 15. Must-not violations 0. Answer language 5 of 5.
- Expected document in the context 2 of 3, expected page 2 of 3. **Expected document cited 0 of 3**, expected page cited 0 of 3.
- Median 6.0 s, 95th percentile 8.4 s; re-rank 1.34 s, Apertus call 4.48 s.
- **Weak points to state as they are:** a third of the must-have facts is missing, and on none of the three questions that name an expected source was that document the cited one, although it was in the context for two of them. Why, I do not know and will not look: the test questions are not to be read. On the training set the same measure is 3 of 6.
- **Frozen from here.** No prompt, setting or pipeline code change after this measurement. Documentation, the report and the deck may change.

### Submission: which server to show (the owner asked at about 06:40)

The owner's question: "during submssion, do we show the GPU as the server? is it allowed? their main thing is that they can easily migrate this to their local setup".

- **What our own spec already says** (PRD sections 8 and 14, written before the build): the model server is our own small service; the same code runs on a laptop or on a rented GPU; during the hackathon it runs on the rented GPU; the stated target architecture is on-premise; the rented GPU "stood in for an on-premise server". The event's report template asks for exactly this: name the target architecture, list outside dependencies, separate build time from run time.
- **What I can not confirm:** the event's own rules on hosting. I have the PRD and the report template, not a rule text. If there is doubt, the organisers decide.
- **What is new and helps the migration story:** on 5 December the whole pipeline ran with the model server on a laptop, no GPU, no Hugging Face at run time: same scores on the training set as on the GPU (status 9 of 10, facts 23 of 28), 15 seconds per answer instead of 6.3. The only outside service at run time is then the Apertus endpoint. Before today the documents said "deployable in principle, not tried" for this.
- **My recommendation (the owner's call):** answer the final question list through the GPU server, because response time is one of the four things SFS scores, and say plainly which hardware it was; state on-premise as the target; show or cite the laptop run as the proof that it moves. Say also that page text goes to the model server and to the Apertus endpoint and nowhere else (PRD section 14), and that the Space stores nothing and logs no request bodies.
- **If the teammates use the report draft:** section 2 must change from "not tried" to the laptop run, the default re-ranker is the small one, and the 4B numbers need their label.

### Wave 2, as first planned at 01:49 (kept for the record)

| Coder | Change | Files |
|---|---|---|
| Check-and-repair coder | Change 1: internal id replaced in code; ask-back with codes and unsupported codes caught; one second call with a note, behind a setting | `answer/verify.py`, `answer/generate.py`, tests |
| Prompt coder | Changes 2, 4 and 5 as three separate settings, default off: reasoning by parts with the answer-field examples reworded; evidence block and reminder next to the question; the comparison rule | `answer/prompt.py`, tests |
| Unknown-code coder | Change 3: note for a product code that is in no document | `retrieval/search.py` or `entities.py`, `answer/evidence.py`, tests |

Settings for wave 2 are added by me first so that the coders do not share `config.py`.

**After wave 1, in this order:** review and tests; commit; make both halves of the probe sets and write their counts and seed here (frozen); measure the default on the development half, the held-out half and the lookup check with seed 2; then one change at a time, each with its pass rule written here before its run.

**My own short run at 01:39:** the 4B re-ranker with pages cut to 512 tokens, training set, to know its re-rank time. It is the middle option if the owner does not want the small re-ranker. Measurement only.

Result (01:41 to 01:43, run folder `20261205-014145-train`, one run): re-rank 4.0 s instead of 6.7 s, median 10.4 s instead of 12.8 s; status 9 of 10, must-have facts 21 of 28 (the rule asks for 22), must-not 2, expected page in the context 5 of 6. So the middle option saves 2.4 seconds, not 6.5, and its one run is below the fact threshold. It is not a candidate. The choice is between the 4B as it is (about 13 s) and the small re-ranker at 512 tokens (about 6 s).

## Confirming run: small re-ranker at 512 tokens plus pinned overview page (5 December, started 01:19)

The owner's words (5 December, about 01:17), to my question whether to run it: "update state and decisions. Then run it." What I had proposed: one confirming run of this configuration, then make it the default if it holds.

**The configuration:** `reranker=Qwen/Qwen3-Reranker-0.6B`, `retrieval.rerank_max_tokens=512`, `retrieval.pinned_doc_types=system_overview`. Each part was measured alone on 4 December (table below under "Flag comparison runs"); the three together were never run.

**The runs, in this order, one at a time:** candidate on the training set; the current default (4B re-ranker) on the training set, so that the response times are compared within the same hour; candidate on the extra set; candidate on the lookup check.

**The rule, fixed before the run** (each threshold is the closing-run baseline minus the spread that single runs showed in the comparison table):

| Measure | Baseline | The candidate holds if |
|---|---|---|
| Training set, status right | 9 of 10 | at least 8 |
| Training set, must-have facts | 23 of 28 | at least 22 |
| Training set, must-not statements | 2 | at most 2 |
| Extra set, disagrees | 2 of 10 | at most 2 |
| Extra set, agrees plus partly | 8 of 10 | at least 8 |
| Lookup check | 78 of 80 | at least 77 |
| Median response time, training set | measured in the same hour | at least 3 seconds faster than the default |

All seven must be met. If they are, the three settings become the defaults in `config/settings.yaml`, and train, extra and lookup are run once more on the new defaults: that run is the new baseline, and it is also the second sample. If the second run breaks the rule, the defaults go back and both runs are reported.

**What this can not show:** 10 plus 10 questions and one or two runs do not separate a difference of one count from noise. The rule only guards against a clear loss.

**Result (01:19 to 01:27): the rule is NOT met. No default was changed.**

| Measure | Holds if | Candidate | Default, same hour | Met |
|---|---|---|---|---|
| Training set, status right | at least 8 | 9 of 10 | 9 of 10 | yes |
| Training set, must-have facts | at least 22 | **19 of 28** | 23 of 28 | **no** |
| Training set, must-not statements | at most 2 | 2 | 2 | yes |
| Extra set, disagrees | at most 2 | 0 | not run | yes |
| Extra set, agrees plus partly | at least 8 | 10 (3 agree, 7 partly) | not run | yes |
| Lookup check | at least 77 | 79 of 80, no neighbouring row | not run | yes |
| Median response time, training set | at least 3 s faster | 7.7 s (re-rank 1.2 s) | 12.8 s (re-rank 6.7 s) | yes, 5.1 s faster |

Other lines of the candidate: expected page in the context 6 of 6 (default 5 of 6), expected page cited 4 of 6 (default 4 of 6), 0 errors. Run folders: `data/eval/20261205-011937-train` (candidate), `20261205-012104-train` (default), `20261205-012321-extra`, `20261205-012452-lookup`; list in `/private/tmp/claude-501/s/558536090568/scratchpad/confirm/runs.tsv`.

**Where the four facts went.** Two questions, both with the expected page in the context and cited:

- FS-009 (speed and tool for a screw in timber): 1 of 4 facts. The answer was one sentence with the speed range; the tool requirements and the "no impact driver" note were left out. In all 8 other training runs since the baseline this question had 4 of 4.
- FS-004 (the three systems compared): 2 of 3. One sentence; "full metallic" for isofast was left out.

In both, the answer was a third as long as in every other run (69 and 94 characters against 237 to 357). The pages in the context were the same as in the "small512" run of 4 December plus the pinned overview page in first place; that run had 4 of 4 and 3 of 3 on these questions. So the loss is in what the model wrote, not in what was found. Whether the pinned page in first place makes the model answer shorter, or this was one short-answer run, one run can not say.

**The default is stable:** its second sample gave 23 of 28 again, the same per-question scores as the closing run.

**Follow-up measurement (started 01:30, measurement only):** (1) the candidate once more on the training set, to see whether the short answers repeat; (2) the speed part alone, `reranker=Qwen/Qwen3-Reranker-0.6B,retrieval.rerank_max_tokens=512` without the pinned page, on train, extra and lookup, fresh runs, read against the same seven thresholds as above (fixed before these runs too). This can not make the first candidate pass: a second try that passes after a first that failed is not a pass. A change of default after this needs the owner's word.

**Follow-up result (01:30 to 01:37).**

*The first candidate again:* 19 of 28 must-have facts, the same two questions, the same short answers (86 and 94 characters). At temperature 0 the same context gives nearly the same answer, so this is not chance: **with the overview page pinned in first place, the model answers these two questions in one sentence.** What sits first in the context changes how much the model writes. The pinned page stays off.

*The speed part alone* (small re-ranker, pages cut to 512 tokens for re-ranking, no pinned page), fresh runs against the same seven thresholds:

| Measure | Holds if | Speed part alone | Default, 01:21 | Met |
|---|---|---|---|---|
| Training set, status right | at least 8 | 9 of 10 | 9 of 10 | yes |
| Training set, must-have facts | at least 22 | 23 of 28 | 23 of 28 | yes |
| Training set, must-not statements | at most 2 | 2 | 2 | yes |
| Extra set, disagrees | at most 2 | 2 | not run today (closing run: 2) | yes |
| Extra set, agrees plus partly | at least 8 | 8 (4 agree, 4 partly) | closing run: 8 | yes |
| Lookup check | at least 77 | 80 of 80 | closing run: 78 | yes |
| Median response time, training set | at least 3 s faster | 6.3 s (re-rank 1.3 s) | 12.8 s (re-rank 6.7 s) | yes, 6.5 s faster |

All seven are met, and the per-question fact scores are the same as the default's on all 10 training questions. The run of 4 December with these flags gave the same picture (23 of 28; extra 3, 5, 2).

**What it costs, seen in both runs of this configuration:** the expected page reached the context for 4 of 6 training questions (default 5 of 6) and was cited for 3 of 6 (default 4 of 6). One page fewer found; the fact scores did not show it.

**Not changed.** The owner's go-ahead covered the combination that failed. My recommendation to the owner: make `reranker=Qwen/Qwen3-Reranker-0.6B` with `retrieval.rerank_max_tokens=512` the default (about 6 seconds per answer instead of about 13), keep the 4B reachable by flag. Run folders: `20261205-013002-train`, `20261205-013114-train` (candidate again), `20261205-013232-extra`, `20261205-013411-lookup`; list in `/private/tmp/claude-501/s/558536090568/scratchpad/confirm/runs_followup.tsv`.

## Streaming, seconds counter, ask-back follow-up (decided by the owner, 5 December, about 00:49): done 01:15

The owner's words, after I listed four open points with my pick for each: "go with your picks for all 4. Also stream answers as they come."

| Point | What is being built |
|---|---|
| Reply to a clarifying question | The UI sends the question that was asked back about and the reply together, joined by a line break; a chain of ask-backs sends all of them. Still one model call. The bubble shows only what the user typed, with a small note |
| Example click replaces typed text | Kept as it is |
| Seconds counter while waiting | Built, together with a text that says what is happening (search, re-rank, writing, checking) |
| Two tabs; sending from a second chat while one runs | Left as it is |
| Streaming | New endpoint `POST /ask/stream`; the UI shows the answer text while the model writes it |

**The streaming contract (fixed; both coders build against it).** Request as `POST /ask`. Reply: one JSON object per line (`application/x-ndjson`): `{"event":"stage","stage":"search"|"rank"|"write"|"check"}`, `{"event":"delta","text":"..."}` (next piece of the draft answer), `{"event":"reset"}` (the draft so far is void, another model call follows), and one last line: `{"event":"final","reply":{...the /ask body...}}` or `{"event":"error","status":503,"detail":"..."}`. Errors before the stream starts are HTTP errors as for `/ask`.

**Design decisions (mine):**

1. The non-streaming path (`/ask`, `sfs ask`, batch, eval) stays exactly as it is. Streaming is a second way to watch the same call; prompts, retrieval, checks and the final result do not change.
2. Everything shown before the final line is a draft. Reason: the model writes the answer before it names its pages, and the code may still replace an answer that cites no valid page with a refusal. The UI shows the draft under a neutral label ("being written, sources still being checked"), without the green chip and without sources; the final reply replaces it.
3. The UI falls back to `/ask` when the stream endpoint does not exist (404 or 405). A switch `serve.stream_answers` turns the endpoint off.
4. For a stream the timeout is silence (no byte for 60 seconds), not total time.
5. The batch run in the UI keeps `/ask`.

**What I saw on the real pipeline in headless Chrome after both sides were built** (script `/private/tmp/claude-501/s/558536090568/scratchpad/uicheck/stream.mjs BASE_URL OUT_DIR DEBUG_PORT answer|refusal|chain`):

| Second | The turn shows |
|---|---|
| 0.4 | "Frage wird gelesen, Dokumente werden durchsucht…" and the counter |
| 0.8 | "Gefundene Seiten werden geordnet…" (the re-rank, 7.4 s) |
| 8.3 | "Antwort wird geschrieben…" |
| 11.3 | neutral chip "Entwurf – Quellen werden noch geprüft", the text growing (14, 38, 70, 106, 113 characters), no sources, no buttons |
| 13.1 | green "Antwort gefunden", the final text with 2 citation buttons and 2 source cards, copy button |

- Nothing of the draft is stored or announced; the stored turn is pending until the final reply.
- A refusal streams the same way and ends as "Nicht dokumentiert" with no sources.
- With `serve.stream_answers=false` the stream route answers 404 and the UI gets its answer through `/ask` (waiting text, counter, then the reply with the word-by-word reveal).
- Ask-back follow-up: the vague example question gave "Rückfrage nötig"; the typed reply then gave "Antwort gefunden" with a source; the bubble shows only the reply, the note under it says it was sent together with the previous question, and the stored turn holds the two-line text that was sent.
- The walk against v1 still gives the 2 known differences in 153 fields. No question text in the server logs.

**Is streaming slower? No.** The server coder saw streamed answers finish 3 to 6 seconds later than plain ones in its three runs. I measured it properly (script `stream/ab.py`: the same question through the real pipeline, streamed and plain, alternating, four rounds): model step median 5.9 s streamed against 7.0 s plain, the same token counts, 38 to 48 tokens per second streamed. The coder's difference was gateway load at that moment.

**What streaming buys, honestly.** The first answer text shows about 2 seconds before the final reply (second 11 against second 13), because answers are short and the model writes its reasoning first and its page list last, neither of which is shown. The larger change for the person waiting is the text that says what is happening and the counter. The wait itself is dominated by the re-rank (7.4 s).

**One hardening of mine on the server:** the stream now always ends with a last line, also when writing the final reply as JSON fails (test added); before, such a failure would have left the browser waiting for the silence timeout.

**Known limits (not built):** when the browser goes away mid-answer the model call still runs to its end; each streamed question has its own worker thread, with no cap; a streamed call holds its slot of `llm.max_parallel_calls` for its whole length; the reset path (a second model call after text was shown) is covered by tests with fakes only, it did not occur in the real runs; the access log line of the stream route shows the time to the headers, the `ask stream: 200 ...` line shows the real duration.

**An answer-quality observation for the parked list:** in the follow-up check the answer said the sleeve "must not be combined with other screws such as RP45, R45, R75": those codes are sleeves, not screws. One run; a matter of the pipeline's answer, not of the UI.

**Measured before building (by me):**

- The gateway streams with the enforced JSON schema: first text after 0.4 s, one chunk per token (about 55 tokens per second when idle), token counts in a last chunk when `stream_options={"include_usage": true}` is sent. Script: `/private/tmp/claude-501/s/558536090568/scratchpad/stream/spike.py`.
- On the wire the fields come as `a_reasoning`, `b_status`, `c_handoff`, `d_answer`, `e_used_pages`, `f_confidence`: the answer text comes before the cited pages.
- Ask-back follow-up, one run each on the real pipeline, with the specification's vague example question: alone it gives `clarify` (asks for the sleeve and the screw). The reply sent alone gives an answer to a different question (load values of the combination; the "does it fit" is lost). Question and reply sent together stay on the question: once a further ask-back (screw length and build-up thickness), once "yes, it fits" with a source. So sending them together is right; one run each, so no more is claimed.

## React port of the UI (5 December, 00:17 to 00:40): done

The owner's words (5 December, about 00:10): "ok, so this version is crazy good for v1. now, you need to port the ui to react so that every edge cases can be covered. do the porting first." And at about 00:16: "the 3d thing should also be there".

**What exists.** `src/ui-react/` (Vite, React, TypeScript strict; Vitest). Built files in `src/ui-react/dist/` are committed and are what `sfs serve` serves (`serve.ui_dir: src/ui-react/dist`). v1 stays unchanged in `src/ui/`; `uv run sfs serve --flags serve.ui_dir=src/ui` serves it. How to change, test and rebuild: `src/ui-react/README.md`. After any change in `src/ui-react/src/`: `npm run build` there and commit `dist/` with the source.

Decisions I took for the port (mine, can be changed):

| Point | Decision |
|---|---|
| Stack | Vite, React, TypeScript in strict mode. No UI kit, no state library. Tests with Vitest and React Testing Library |
| Look | The v1 stylesheet is reused byte for byte, with the same class names and ids. A port, not a redesign |
| Storage and addresses | Same as v1: `sfs.lang`, `sfs.chats`, `?api=`, `?lang=`, `?q=`, `#batch`. A browser that used v1 keeps its chats |
| Mock mode | None in React, and no canned answer anywhere in it. Without a backend the chat shows an error |
| Unknown reply | v1 shows a reply with an unknown status as a green "answer found". React shows an error |
| 3D welcome | The scene code is moved unchanged (same geometry, colours, timings) into a module with a clean-up function; three.js stays at 0.149.0 and is part of the build. Without WebGL the welcome screen is text, as in v1 |
| Built files | Committed, so the page works on a machine without Node |

**How it was verified (all by me, not taken from the coders' reports):**

1. Type check clean, 69 UI tests pass, build 768 kB (main script 274 kB, scene with three.js 476 kB, loaded on demand).
2. Scene module against v1: `diff -w` shows only the module wrapper, two observers given names, an abort signal on three listeners and `dispose()`.
3. Texts: all 380 dictionary entries in four languages and the 8 example questions compared mechanically with v1: 0 differences.
4. Headless Chrome on the real pipeline, the same walk on v1 and on React (answer, citation click, light and dark, mobile, drawer, batch view, language switch, three 3D stages with three systems, reload, refusal): 154 recorded page-state fields, 1 difference (React keeps an open source card open after a language switch; v1 closes it).
5. Pictures of both versions pixel-compared: the only differences are the port number in the address text and 3D rendering noise of the same size as v1 against itself.
6. Edge walk without the pipeline, on v1, the React build and the React dev server (strict mode): WebGL switched off gives the text welcome in both; a chat stored in v1's format opens in React; the scene stays one scene and one canvas across two chat and new-chat rounds; pin and callout actions; deleting the open chat. Identical results.
7. After the switch: default `sfs serve` answered a deep-link question in the React page ("Answer found", source card linking to the page image), with no question text in the server log.

**Differences from v1, all on purpose:** no mock mode; an unreadable reply is an error; a failed request keeps its typed reason and its error line follows the UI language; an open source card survives a language switch; stored chats are checked when read; three.js comes from the build, nothing from another site; the full pipeline `result` of a reply is typed but not stored in the browser.

**Edge cases found during the port and kept as in v1 for now (the first candidates for the edge-case work with the owner):**

1. A turn left pending when the page was closed shows the typing dots forever after a reload.
2. The batch average time includes failed requests.
3. Batch "stop" does not abort the question in flight; it finishes first.
4. The "Error" chip label and the "Question" label for screen readers are English in every language.
5. Clicking an example question discards whatever was typed in the field.
6. While one question is running, no question can be sent from another chat (one global busy state).
7. No favicon (the only failed request in every check: `favicon.ico` 404).

**Check tools** (git-ignored scratch, may vanish on reboot), all in `/private/tmp/claude-501/s/558536090568/scratchpad/uicheck/`: `shots.mjs BASE_URL OUT_DIR [debugPort] [welcome]` (the walk with pictures and `report.json`), `edge.mjs BASE_URL OUT_DIR DEBUG_PORT nowebgl|cycle` (edge walk, asks the pipeline nothing), `textcheck.mjs REPO_ROOT` (texts and examples against v1; run with `node --experimental-strip-types`), `uicheck.mjs URL OUT.png` (one deep-link question). Picture sets: `v1_full/`, `react/` (with answers), `v1_w/`, `react_w/` (welcome walk), `diff/` (side by side). Example question texts are made invisible in the pictures on purpose.

**A check I tried and that was refused, rightly:** before the port I wanted to count, without printing any text, whether a held-out test question appears among the UI's example questions. The tool layer refused, because the script would have opened the test set, and the rule is that nothing but `sfs eval --set test` opens it. I did not work around it. Consequence: I do not read the UI's example question texts myself, and the checks print counts only.

## The team's UI and how it is connected (commit `6863f2c`, 4 December, 23:55)

Since `3089b00` (5 December) the server serves the React port by default; everything below about the server's side (reply shape, source marks, redirect, log) holds for both versions. "The UI" in this section is v1 in `src/ui/`.

The owner's words (4 December, 23:38): "this is the ui, copy it exactly as it is, and connect our api to it. then we finetune everything after".

**Start:** `uv run sfs serve`, then open `http://127.0.0.1:8000/`. When the GPU Space is asleep the start takes up to about 5 minutes.

**The UI** (`src/ui/`, commit `7410d66`): plain HTML, CSS and JavaScript, no build step. Chat with source cards, four UI languages, a batch run with CSV and JSON export, a 3D welcome screen. It came from the team's UI repository at its commit `51c8186`; the address is in the session memory, not in this file. Its own description is `src/ui/README.md`. The eight files are byte for byte the originals; `src/ui/vendor/` (three.js and its licence) is added beside them.

What the UI does, read from its code:

- It calls `POST {api}/ask` with `{"question": "...", "language": "de"}`. `language` is the UI's language switch.
- The API address is the URL parameter `api`, else `apiBase` in `src/ui/config.js`, which is empty. Empty means **mock mode: canned answers, marked as mock, not the assistant's answers.** Opened through `sfs serve` the page is always live; opened as a file or through another web server it is in mock mode unless `?api=` is given.
- From the reply it reads `status` (`answer`, `clarify` or `not_found`; any other value is shown as a green "answer found"), `answer`, `sources` (objects with `id`, `file`, `page` and optional `section`, `snippet`, `url`), `response_time_ms` and `llm_used`.
- `[n]` marks in the answer become buttons that open source card n.
- Its request timeout is 60 seconds; our answers take 13 to 25.
- Chats are kept in the browser's local storage only.

What our side does (`src/sfs_assistant/api.py`):

| UI field | Filled from |
|---|---|
| `status` | `answer` and `clarify` unchanged; `not_documented` and `out_of_scope` become `not_found`. Another status is an error, never a default |
| `answer` | The pipeline's text. With status `answer` and at least one source, the marks of all sources are added at the end (`[1] [2]`); switch `serve.append_source_marks` |
| `sources` | One per citation: `id` 1, 2, ...; `file` is title, language and version; `page`; `url` is the full address of the page image, left out when there is none |
| `response_time_ms`, `llm_used` | The pipeline's response time; whether Apertus was called |
| `result` | Our full result (status in our words, citations, retrieved pages, confidence, timings) |

- The UI's `language` is used only when the question's own language cannot be detected (a bare article number). Without it nothing changes, so the eval and the batch runner behave as before.
- `GET /` without `api` redirects to itself with `api=<this server>`; `lang` and `q` are kept. Files outside `serve.ui_dir` cannot be reached (two attempts on `.env` gave 404).

Other addresses and behaviour of the server:

- `GET /page-image/{doc_id}/{page}`: the JPEG of that page, looked up through the index by document id and page number; 404 when there is none. A page with several parts (a spreadsheet sheet cut into chunks) has one address; the first part with an image is served.
- `GET /health`: `{"status": "ok", "pipeline_loaded": true, "documents": 649, "pages": 5780, "ui": true}`; calls no model.
- Errors of `POST /ask`: 422 for an empty or missing question, 503 when the model server or the gateway fails, 500 otherwise. No reply repeats the request body. The UI shows them as "HTTP 503" and so on.
- It listens on 127.0.0.1. A page opened on another machine needs `--host 0.0.0.0`; that opens confidential documents to the network, so only with the owner's word. Pages served from another local port may call the API (CORS, `serve.cors_origin_regex`).
- Settings: `serve:` in `config/settings.yaml` (`host`, `port`, `cors_origin_regex`, `ui_dir`, `append_source_marks`).

**Not done, for the fine-tuning with the owner:** `[n]` marks per sentence; a `snippet` (quote) and a `section` per source; a warning in the page when an answer rests on an image transcription or holds a number that is on no cited page (the UI has no place for it); a favicon (the browser asks for one and gets 404).

## Flag comparison runs (4 December, 23:10 to 23:53): the table of milestone M7

One run per configuration, one job at a time, on commit `414121b` (the pipeline of the closing run). The baseline is the closing run. Measurement only; no default was changed.

Training set (10 questions):

| Configuration | Status | Must-have facts | Must-not | Expected page cited | Expected page in context | Median s | Re-rank s | Answer call s |
|---|---|---|---|---|---|---|---|---|
| baseline (4B re-ranker) | 9 | 23 of 28 | 2 | 4 of 6 | 5 of 6 | 17.2 | 6.6 | 9.6 |
| small (0.6B re-ranker) | 8 | 22 | 2 | 3 | 4 | 7.9 | 1.9 | 5.6 |
| small512 (0.6B, pages cut to 512 tokens) | 9 | 23 | 2 | 3 | 4 | 8.8 | 1.3 | 7.1 |
| norerank | 8 | 18 | 1 | 2 | 4 | 8.1 | 0 | 7.6 |
| nobm25 | 9 | 22 | 2 | 4 | 5 | 11.8 | 6.5 | 5.0 |
| pinned (overview page in every context) | 9 | 24 | 2 | 4 | 6 | 15.2 | 6.6 | 8.5 |
| translate (question translated for search) | 9 | 23 | 1 | 4 | 5 | 16.8 | 6.9 | 9.2 |

Extra set (10 questions) and lookup check (80 lookups):

| Configuration | Agrees, partly, disagrees | Reviewed page cited | Reviewed page in context | Median s | Lookup right | Neighbouring row |
|---|---|---|---|---|---|---|
| baseline | 4, 4, 2 | 2 of 10 | 5 of 10 | 15.0 | 78 of 80 | 1 |
| small | 3, 5, 2 | 3 | 4 | 9.4 | 79 | 0 |
| small512 | 3, 5, 2 | 2 | 4 | 12.3 | not run | |
| norerank | 3, 4, 3 | 1 | 4 | 12.9 | 77 | 2 |
| nobm25 | 3, 4, 3 | 2 | 5 | 11.2 | 77 | 1 |
| pinned | 3, 6, 1 | 3 | 6 | 18.0 | not run | |
| translate | 3, 5, 2 | 4 | 6 | 16.8 | not run | |

How to read it:

- **One run each, so small differences are noise.** Two identical training runs differed on 2 questions by 0.25 of the must-have score, and one judge verdict moves a count by 1.
- **Clear:** without a re-ranker the answers lose facts (18 against 23 of 28). A re-ranker stays.
- **Clear:** the small re-ranker saves about 5 seconds per question (re-rank 1.3 to 1.9 seconds instead of 6.6). Its accuracy is within one count of the 4B on every line; the expected page reached the context 4 times instead of 5 of 6.
- **Not separable from noise:** BM25 on or off, the pinned overview page (it brought the expected page into the context 6 of 6 times and one more fact), the translated question.
- **The answer call** took 4 to 12 seconds at the median depending on the hour; that is the gateway, not the configuration. The median of the whole question can not go under about 7 to 9 seconds while that holds.
- The response times of the last two configurations (pinned, translate) include moments when the UI coder's live check used the model server.

My proposal for the first fine-tuning step, not done: one confirming run of "small re-ranker at 512 tokens plus pinned overview page" on train, extra and lookup; if it holds, make it the default. Run folders are under `data/eval/`; the list is `/private/tmp/claude-501/s/558536090568/scratchpad/m7/runs.tsv`.

## Calls the owner handed to me (4 December, 23:46: "You can take the call for me")

1. **Mock mode stays, untouched.** `src/ui/mock.js` also holds the example list of the welcome screen, so removing it would break the page. The only question IDs in the UI files are FS-003, FS-004 and FS-017, all from the training set (checked by ID, without reading the canned answers). With `sfs serve` the page always runs on the real pipeline. To do for the submission: the README and the technical report say that mock mode is a frontend aid, never used for the demo, the batch run or any score.
2. **A local copy of three.js is added** (`03a2a48`): `src/ui/vendor/three.min.js`, version 0.149.0, MIT licence with its text beside it. The page now calls no outside address. The eight copied UI files are unchanged.
3. **Source marks go at the end of the answer, in the API** (done, `6863f2c`): an answer with sources ends with `[1]`, `[1] [2]`, and so on, so the UI's citation buttons work. Marks per sentence would need a prompt change and a measurement round: that is fine-tuning. A quote per source and a section name are left out: nothing vetted exists to fill them.

## Open questions for the owner

1. **Is the 5 second goal (G5) hard?** The closing run measured a median of 15 to 17 seconds: re-rank 6.6 with the 4B model, answer call 7.4 to 9.6 for about 200 output tokens. The comparison runs will show what the small re-ranker costs in accuracy.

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

Glossary on the 36 questions, no re-ranker: 29 with, 21 without. The glossary (457 terms) was installed at 21:29 (`fae7a80`); a copy of the candidate file is `data/work/glossary.candidate.yaml`.

Training set on the full index with the field order fix (run `20261204-190042-train`, shared gateway): status match 9 of 10, must-have facts 22 of 28, must-not violations 2, expected page cited 4 of 6. Two identical runs differ on 2 questions by 0.25 in the must-have score: that is the noise level.

## Plan after the independent review (18:15), and what became of each point

1. **Done.** Native text wins in the index build; full index built at 18:32 (5,320 pages native text, 460 vision text, 259 vision transcriptions not used).
2. **Built, off by default** (`1d7b6dc`). Pinning the overview page for every question (`retrieval.pinned_doc_types`). One run each way: the expected page reached the context 6 of 6 times instead of 4 of 6, no training answer changed. Whether it goes on is decided in the perfecting phase.
3. **Done** (`d0c5447`). The lookup check is the measuring tool for table reading: 59 of 80 at the start, 78 of 80 in the closing run.
4. **Done** (`74cac27`, `0edbfda`). Table rows for a named article number or sized code are found in code and shown before the context, with the registry's number in a line of its own.
5. **Done once** (`74cac27`, `0edbfda`). One prompt pass for statuses and completeness, measured on train, extra and lookup. What it did not settle is in "Parked for the perfecting phase", points 1 and 4 to 6.
6. **Not done, parked.** Response time: reasoning is capped at 40 words; the re-ranker choice and an honest measurement on an idle gateway are open (point 3 of the parked list).
7. **Done, not exercised** (`74cac27`). Pages read only by vision are marked as image transcriptions in the context and in the result. No real question has used one yet.
8. **Parked.** An OCR table rebuilder. RapidOCR read 8 of 10 test cells right (Apertus vision 1, Docling with OCR 5), but placing numbers into rows and columns needed hand tuning per page. Scratch work in the session folder `ocr/`.

## Measured facts

**Apertus gateway** (model id `apertus-v1-5-70b`, thinking off)
- JSON schema output is enforced. The gateway does not keep the order of JSON fields.
- Images work. 8 to 16 parallel calls gave no rate limit.
- An answer call takes about 1.5 seconds plus output tokens divided by 35 on an idle gateway: 4.1 seconds at the median in the afternoon, for short replies. In the closing run in the evening the same call took 7.4 to 9.6 seconds at the median for about 200 output tokens.
- No free decimal number fields in schemas: one ran on until the token limit.

**GPU model server** (private Hugging Face Space, A10G, sleeps after 30 idle minutes, about 1 USD per running hour)
- Serves `google/embeddinggemma-2` (768 dimensions) and both re-rankers, `Qwen/Qwen3-Reranker-4B` and `Qwen/Qwen3-Reranker-0.6B`.
- One query embedding: 0.3 seconds.
- Re-ranking 30 pages of about 1,000 tokens: 6.1 seconds with the 4B, 1.9 seconds with the 0.6B. With 20 pages of about 660 tokens: 2.9 and 0.9 seconds.
- So the PRD pool sizes with the 4B model break the 5 second target. This is decided in M7 by measurement, not before; M7 is in the perfecting phase.
- Embedding requests carry 4 pages each. 32 long pages per request ran the GPU out of memory.
- More than two jobs at once make every call slow: with four, a re-rank call took about 17 seconds.

**Parsing**
- 8,258 PDF pages read. 5,837 pages kept, 2,614 dropped as other languages. Kept pages: English 3,491, German 1,209, Italian 620, French 417.
- Seconds per page: table model 3.0, model-free reader 0.28.
- 135 pages have a broken font encoding. They are kept, marked `garbled`, and sent to vision.

**Registry and index** (full index, built 18:32; reports in `data/work/`)
- 463 products (found through file names 102, labels 247, tables 111, system entries 3), 789 article numbers, 9 related-product pairs. 607 table rows could not be tied to a product.
- 649 documents, 5,780 pages: 5,320 with native text, 460 with vision text. 259 vision transcriptions are not used because the page has usable native text.
- On disk 40 MB: database 17 MB, vectors 17 MB, BM25 7 MB. Opens in 0.13 seconds. The page images are 885 MB in `data/work/page_images/`.
- The first index (17:40, before the catalogues and the final labels) had 293 products, 488 article numbers, 625 documents and 3,814 pages.

**Vision and labels** (final reports)
- Vision: 648 pages selected, 0 failed, 4 cut short at the token limit.
- Labels: 651 documents, 649 labelled, 2 skipped because they have no kept pages, 0 failed, 0 provisional. 15 dates and 9 versions were rejected because the source does not show them; 116 dates were cut back to the precision the source shows.
- Document types: warranty 228, fr_info 183, dop 101, product_sheet 61, fm_certificate 26, catalogue 11, eta 10, eight other types 29.

## Order of work (decided by the owner, 4 December, 20:26)

The owner's words: "after they are done, dont work on any more fixing. finish the entire pipeline, then we will work on integrating with the ui, then we will work on perfecting everything."

1. **Let the two running coders finish.** Review, run their checks again, commit. Nothing new is started.
2. **Finish the pipeline.** My reading: everything built is committed, installed and proven end to end on the final state. No new fixes.
   1. Done (`fae7a80`): the glossary is installed.
   2. Done (21:48, numbers in "Closing run"). It was: one closing run on the committed state, one job at a time: `uv run pytest -q`; `uv run sfs ask` for the three example questions of PRD section 13; `uv run sfs eval --set train`; `uv run sfs eval --set extra`; `uv run sfs eval --set lookup`; `uv run sfs batch practice_set/SFS_training_set_10.xlsx --out data/batch/train_answers.xlsx --force`. Write the numbers into this file as the pipeline's baseline.
   3. Done (`461280e`, `a565134`): `flow.md` and the picture are redrawn. This file and `decisions.md` are updated when the closing run ends.
3. **UI integration, with the owner.** In progress since 22:56. The owner named the UI at 23:38 and said: copy it exactly as it is and connect our API to it. Copied (`7410d66`); the connection is being built, see "The team's UI and how it is connected".
4. **React port of the UI** (the owner on 5 December, about 00:10): first the port (done, 00:40), then edge cases (next, with the owner). See "React port of the UI".
5. **Perfecting** (the owner at 23:38: "then we finetune everything after"). Everything in the next section, together with the owner.

## Parked for the perfecting phase

Not to be worked on before steps 2 and 3 above are done.

1. **Registry conflicts in the answer.** The length question is settled (M4 passes). But when the registry and a catalogue disagree, the answer often names both numbers instead of the registry's number and the document it follows.
2. **Defaults after the M7 table.** The table exists ("Flag comparison runs"). Open: a confirming run of the small re-ranker at 512 tokens with the pinned overview page, then the defaults; the number of context pages was not compared.
3. **Response time.** Closing run, alone on the gateway and the GPU: median 17.2 seconds on the training set and 15.0 on the extra set (re-rank 6.4 to 6.6 with the 4B model, answer call 7.4 to 9.6 for about 200 output tokens; the gateway was slower in the evening than in the afternoon). Goal G5 says a median under 5 seconds. Needed: one honest measurement on an idle gateway, then the re-ranker choice. The owner still has to say whether 5 seconds is hard or about 6 seconds with correctness first is acceptable.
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
9. No new fix or tuning task before the UI works (the owner's order of work, 4 December, 20:26). A defect that shows up goes into "Parked for the perfecting phase".
10. Every coder gets a deadline and a fixed number of measurement rounds. At most two jobs use the GPU server at once.
11. The API server listens on 127.0.0.1 unless the owner asks for more, and it never logs questions, answers or page text.
12. The owner's own server on port 8000 is never stopped by me or a coder. Test servers get their own port (8780 to 8799) and are stopped by that port only.
13. UI changes go into `src/ui-react/src/`; then `npm run build` there and `dist/` is committed with the source. `src/ui/` (v1) is never edited.
14. The React UI has no mock mode and no canned answer. A reply it cannot read is shown as an error, never as an answer.

## Where things live

| Thing | Place |
|---|---|
| Secrets and endpoints | `.env`: `LLM_NAME`, `LLM_BASE_URL`, `LLM_API_KEY`, `MODEL_SERVER_URL`, `MODEL_SERVER_TOKEN`, `HF_TOKEN` |
| GPU Space address | `MODEL_SERVER_URL` in `.env`. The Space is named `sfs-model-server` under the team's Hugging Face account |
| Documents | `data/raw/SFS_HackApertus_Basel_2026/` (819 files) |
| Work files, all resumable | `data/work/`: `parsed/`, `page_images/`, `vision/`, `labels/`, `manifest.json`, the reports, `embeddings.sqlite` |
| Index | `data/index/`: `sfs.db`, `text_vecs.npy`, `bm25/` |
| Eval runs | `data/eval/<time>-<set>/`; the baseline is the closing run: `20261204-213050-train`, `20261204-213355-extra`, `20261204-213926-lookup` |
| Batch output | `data/batch/train_answers.xlsx` and `.jsonl` |
| Python interface | `sfs_assistant.pipeline`: `default_pipeline()`, `.warm_up()`, `.answer(question)`; README section "Use it from code (UI and API)" |
| Browser UI (served) | `src/ui-react/`: React port; source in `src/`, built files in `dist/` (committed); its description is `src/ui-react/README.md`; `npm test`, `npm run typecheck`, `npm run build` in that folder |
| Browser UI, first version | `src/ui/` (the team's frontend, unchanged; reference for comparisons); its description is `src/ui/README.md`; served with `--flags serve.ui_dir=src/ui` |
| HTTP API and UI server | `src/sfs_assistant/api.py`, started with `uv run sfs serve`; settings under `serve:` in `config/settings.yaml`; README parts "HTTP API" and "Browser UI" |
| Screenshots of the page on the real pipeline | `data/work/ui_check/` (ignored by git: they show answers) |
| Browser check script | `/private/tmp/claude-501/s/558536090568/scratchpad/uicheck/uicheck.mjs URL OUT.png` (headless Chrome; scratch) |
| Copy of the glossary candidate | `data/work/glossary.candidate.yaml` |
| Scratch scripts and logs | `/private/tmp/claude-501/s/558536090568/scratchpad/` (`retrieval/`, `glossary/`, `answerfix/`, `closing/`); may be gone after a reboot |
| Settings | `config/settings.yaml`, `sources.yaml`, `handoffs.yaml`, `glossary.yaml`, `domain_notes.md` |
| Space deploy script | `src/model_server/deploy_space.py`; steps in `src/model_server/README.md` |

## Pick up after a break

```bash
cd <the repository root>
date                                   # real clock; do not guess times
git log --oneline | head -12           # what is committed
git status --short                     # what is not
uv run pytest -q | tail -2             # test suite (1,247 on `ee02566`)
(cd src/ui-react && npm test 2>&1 | grep -E "Tests|Test Files")   # UI tests (146); needs `npm install` once
uv run sfs smoke                       # Apertus gateway
ps -eo pid,etime,command | grep "sfs "  # leftover servers or runs
```

Then read the "Next action" line at the top, the sections "Running now" and "Open questions for the owner", and the top of [decisions.md](decisions.md). The GPU Space sleeps after 30 idle minutes; the first call after that waits a few minutes while it wakes.

**Next:** wait for the chain (started 02:41, about 95 minutes), then read each run against its rule. Review the report draft when the writer hands it back.
