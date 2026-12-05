# Decisions

**Next action:** (15:38) the final test is handed in (`results/SFS_final_answers_Saarlanders.json` on the default branch; first push 15:31, template format 15:38). The owner posts "done" with the file's link in the organisers' channel. Left today: the pitch. After the event: delete the demo and its index store (`deploy/demo/deploy_demo.py --delete --yes-delete`), the model server's Space and all SFS data.

**State:** (15:32, 5 Dec) v2 is the submission; the repository is public since about 13:40 and holds everything up to the final test answers. The hosted demo runs without a login since 13:33. Submission form sent by the owner with video link and ZIP (deck and report). Final test: 25 questions answered once at 15:28, file in `results/`. The answer pipeline is frozen and stays frozen.

Each line is one decision and its reason. Newest group first. Five lines per group at most.

## Final test: the file in the organisers' template format (5 Dec, 15:38)

1. The owner passed on the organisers' channel message: fill the answer template and save it as `results/SFS_final_answers_<team-name>.json`. The template was in the organisers' repository for 8 minutes (14:17 to 14:25) and then removed for "free output format"; it has `team`, `repo` and per answer `id`, `answer`, `sources` as `document` and `page`, `response_time_s`. Our file name already matched.
2. Decision: one file that fits both, the template's fields plus `question`, `started_at`, `answered_at` of the newer README. Changed against the first push: `repo` in the header, each source as file name, page and citation text (before: citation text only).
3. No question was asked again. `scripts/final_test.py --from-run` rewrites the file from the 15:28 run; checked: answers, times, timestamps and status are identical, the citation texts are identical, all 11 cited pages resolve to exactly one document of the index. A new run of the script writes this format directly from the citations.
4. Rejected: running the 25 questions again to get the new format (a second attempt at the final test); an XML file next to the JSON (the organisers ask for one of the two).
5. Document file names of the SFS dataset now stand in a public file (10 names). They are what the template asks for ("document file name + page"); no document text is in the file. 1,362 Python tests pass.

## Final test of SFS: 25 questions, one run, handed in (5 Dec, 15:32)

1. The organisers published 25 questions without answers at 14:17 and asked for id, question, answer, `started_at` and `answered_at` per question, pushed to `results/` of the team repository. `sfs batch` writes no timestamps, so `scripts/final_test.py` was added: it answers every question once through the same call as `sfs batch` (`answer_one` on `Pipeline.answer`) and adds the two timestamps. No change to the answer pipeline. Written by the orchestrator, not by a coder, because of the time; two tests cover it.
2. One run at 15:28 on commit `b9e2000`, in file order, 2 minutes 24 seconds. 25 answers, no error: 8 answers with sources, 12 "not in the documentation", 4 questions back, 1 out of scope. Median 5.4 s, longest 12.4 s (the first question). Languages: 16 German, 7 English, 1 French, 1 Italian; each answered in its language.
3. Handed in as it came out: `results/SFS_final_answers_Saarlanders.json` and `.xlsx` with a note on the fields, commit `c1eb78d`, checked on the public repository (same checksum as the local file). Nothing edited, nothing asked a second time.
4. Rejected: asking weak answers again or changing anything after reading them. Weak ones seen and left: FS-037 answers a sleeve question with a diameter only; FS-002 appends a pointer to the wind load service to a refusal; FS-011 is right in form but rated low. They are the system's honest output, and a change now would be tuning on the final test.
5. The golden answers are not known to us; how many of the 12 refusals are right cannot be said. By their wording, seven of the twelve ask for price, stock, regional availability, carton weight or order quantity (five) or ask us to confirm a claim (two); the other five are technical questions where a wrong refusal is possible. 1,359 Python tests pass after the runner and its two tests were added.

## Submission pieces, and a slow endpoint at the deadline (5 Dec, 14:30)

1. For the submission form: title and description written (problem in SFS's words, solution, how it works with "nothing mocked", four more weeks); the README names the template and the AI tools, as the form asks; the ZIP with deck PDF (10 pages, no placeholder) and report PDF lies in the git-ignored `data/submission/`. The owner made the repository public at about 13:40. The video opens without login and runs 117 s.
2. Deck: slide 9 reads "Ready for the demo?" in place of the placeholder (the owner's wish); the owner removed the QR placeholder on slide 10 themselves.
3. The owner reported a stuck timer in the UI (14:20). Not reproduced: the chat view's counter ticked every second for 60 s. Found instead: at 14:23 to 14:27 the Apertus call took 117.5 s (search, re-rank and checks together 0.9 s); at 14:28 it took 8.5 s and at 14:30 4.0 s. No code changed.
4. Known and left as it is: the UI gives up after 60 s, in chat and batch view; the server waits 60 s per try with 3 more tries. For the final question list the terminal command is therefore the safer way, and the demo uses pre-asked answers.

## Demo open, video link in (5 Dec, 13:34)

1. The owner ran the deploy script with `--open-access` at about 13:28. The rebuilt container took over at 13:33. Checked from outside without any login: the page loads, the health line shows 649 documents and 5,780 pages, a product question gets its cited answer (10.5 s, the first after the start), a price question gets "not documented" (7.9 s), the streaming route answers.
2. The owner gave the video link. It is in the report's Demo field and in the README; the PDF is remade. No placeholder is left in either file.
3. The file with the old login (`data/demo_access.txt`, git-ignored) has no use any more; it is deleted with the other data after the event.

## Practice set and slides out, demo address in, login to go (5 Dec, 13:23)

1. The owner (about 13:15): the practice set and the slides shall not be in the repository. Both folders are removed from the repository's files and ignored; the local copies stay, because `sfs eval` reads them. README and report say that they come with the event's template. The template's own list of fixed paths does not name the two folders.
2. Not done: taking them out of the earlier history. They entered with the first commit (the import of the event's public template), so they stay readable there. Reason: a rewrite changes every commit id, and the documents cite commit ids. The owner can still ask for it.
3. The owner: the hosted demo's address shall be included. It is now in README (top and run section) and in the report (header and section 7). This replaces the earlier rule to keep the address out of tracked files. The README's team name placeholder is filled.
4. The owner: no user and password for the demo. Prepared, not switched: the start script still refuses an empty password unless `SFS_OPEN_ACCESS=1` is set on purpose, and the deploy script has `--open-access`, which sets that switch and removes the password secret. The switch on the live demo was refused to this session by the permission system; not worked around; the owner runs the command.
5. What open access means, told to the owner: everyone who has the address (it is in the public repository) can ask questions; each one is a call on the team's Apertus key; answers carry content of SFS documents. The index store stays private and the demo is deleted after the event.
6. The deploy script no longer prints a password that came from the shell (the flaw noted at 12:09).
7. The report PDF is remade: 5 pages plus 3 lines of references on a sixth.

## Pitch preparation (5 Dec, 12:32)

1. The owner asked for help with the pitch. Made: a run sheet as a private page in the owner's account (a 7-minute script cut to end at 6:40, a demo plan, answers to 14 likely questions, lines to avoid, a list of things to do before 15:00, a rehearsal timer). Its numbers are the report's. The deck was not changed.
2. Demo plan: the app on the laptop (it shows the page picture), first answer asked before going on stage, two questions typed live, the video as fallback after 15 seconds without an answer. Reason: one live answer takes 6 to 10 seconds and the demo has 85.
3. The four demo inputs were asked on the hosted version between 12:26 and 12:31: answer with the product sheet's page, "not documented" for a price, a question back for a vague question, and the answer after its follow-up. The follow-up to the sleeve question of slide 4 stays out of the demo: it fails in both versions (see the section on the follow-up scene).
4. Found while reading the deck against the report, told to the owner, not changed by me: slides 5 and 6 name CSCS as the place of the Apertus endpoint, which the report says we did not verify; a speaker note on slide 4 says the app shows a "prototype, verify" line, which the app no longer has; a speaker note on slide 5 says only Apertus is called outside, while run-time calls go to two addresses.
5. The batch command for the final question list of SFS was run on two own questions from the main folder: the Excel file holds answer, sources, status, confidence and response time; 6.1 and 5.7 seconds.

## Hosted demo checked from outside (5 Dec, 12:12)

1. First build and start took 5.5 minutes (12:05 to 12:10:52). The health page reports the loaded pipeline with 649 documents and 5,780 pages.
2. Checked with plain requests: the health page is open; the start page and `/ask` give 401 without login and with a wrong password; with the login the page loads and one question gets a cited answer in 11.3 s (the first one after the start), a later one through the UI in 6.1 s.
3. Checked in a headless browser, which the coder could not do: without login the browser gets the login challenge; with it the UI loads, a typed question is answered with one source card, no blocked or mixed-content request. The streaming route delivers its 42 lines spread over 8 seconds through the host's proxy, so the draft answer appears while it is written.
4. As decided, the hosted demo shows no page images: sources come with document and page, without the link to the picture of the page.
5. The deck carries the team's name, the four members (three lines on slides 1 and 10, because one line is too long at that font size) and the repository's address. Left for the owner: the QR code (no tool for it on this machine) and the demo area on slide 9.

## Hosting live, repository pushed (5 Dec, 12:09)

1. The owner said yes to hosting at about 12:03, knowing that it stores SFS page text and vectors at Hugging Face; it must run from 14:20. Created at 12:05: a private dataset repository with the index (7 files, 40 MB) and a Space with a public address, the app behind a password, on the same GPU type as the model server.
2. The Space sleeps after 6 idle hours, not 30 minutes. Reason: a jury member must not wait minutes for a wake-up during the afternoon; the cost is bounded because it still sleeps overnight. My choice; the owner did not name a duration.
3. The password was made on the laptop and lies in a git-ignored file with owner-only rights (`data/demo_access.txt`); address and password go into the submission form, never into the repository. The deploy script printed the password to the terminal although it came from the shell: a flaw of the script's message, noted, not fixed today.
4. The Space got the account's write token as its secret for fetching the index. Reason: no read-only token exists yet; the coder recommended one (`HF_INDEX_TOKEN`). Open for the owner.
5. The report now names the team (Saarlanders, four members), discloses the hosted demo's data store, and lies as `Saarlanders_Report.pdf` in the root, as the event's rules ask (5 pages).
6. Push: the owner said "push, full history". Before it, the whole history was searched: none of the values of `.env`, no token-shaped string, no data file, no `.env`, only noreply e-mail addresses. The repository was created from the event's template under the owner's GitHub account, private first; the history went to its `main` (the template's single generated commit was replaced) with the tag `v1-frozen`; checked on the remote: 186 files, none under `data/`, the report PDF present.
7. Making the repository public was refused to this session by the permission system. Not worked around. The owner does it (the event's rules require a public repository).

## Follow-up scene of the video: not a v2 fault (5 Dec, 11:59)

1. Reported by the owner: in the video's follow-up scene ("Passt die Tülle auf unsere Schraube?", then "Tülle RP48, Schraube BS-4,8") v1 had answered from Product Sheet BS-4,8 page 3; on v2 the reply was a question back or "not documented".
2. Checked before touching anything: the UI code that joins the reply to the first question is unchanged since v1; the request to Apertus for this text is byte for byte the same under v1's and v2's settings; the frozen v1 code, asked at the same minute, fails the same way (v1: 0 of 9 answered, v2: 0 of 9, three wordings). So nothing is reverted.
3. The cause is the model's reading: the right pages are in the context (the sleeve's own sheet lists the screw under "Products to combine with"), its reasoning even says so, and then it lets the catalogue, which lists another sleeve for that screw, decide for a refusal. The morning's answer was the endpoint's other reply to the same request.
4. Not fixed. Reason: it would be a prompt change, the pipeline is frozen, and nothing could be measured before submission. It goes into the limitations as a wrong refusal seen in the demo.
5. Kept-open connections were tested as a suspect and cleared: calls after 40, 100 and 200 idle seconds to the helper-model server took 0.3 to 1.0 s with no retry, the same as with v1's setting.
6. For the video, a follow-up that worked 3 of 3 times on v2: "Welche Artikelnummer hat unsere Schraube?" (question back, 3 of 3), then "BS-6,1×300" (answer with the article number, Product Sheet BS-6,1 page 2 cited, 3 of 3). Given to the owner; the video is theirs.

## Submission packaging: three agents (5 Dec, 11:59)

1. Deck (the owner's Slides artifact): app name FixFinder on every slide, the results slide's time line now says "goal under 5 s, not met", the footer line carries the v2 result (24 of 24, v1: 10 of 24) in place of two older figures, speaker notes corrected (6.3 s was wrong). Still 10 slides. Placeholders left for the owner: team name and names (slides 1 and 10), demo area (9), QR and repository account (10).
2. Local setup: `sfs doctor` (ten checks, one line each with the fix; exit code 0 only when a question can be answered), `scripts/run_local.sh` (one command from clone to UI; macOS and Linux), `sfs ingest` now ends with exit code 3 and a clear line when a guard stopped it early. Proven on a fresh clone: 20 files to a cited answer in about two minutes. Neither helper model is gated at Hugging Face.
3. Found by that test and fixed in the script: without `RERANK_MODEL` in `.env` the model server loads the 4B re-ranker (about 8 GB, GPU only). The script now sets the 0.6B. Reason: a judge's laptop would hang on that download.
4. Hosted demo, prepared only: an access gate in the API (HTTP Basic, on only when `SFS_ACCESS_PASSWORD` is set; `/health` stays open), one container with model server and assistant (no document parser inside; proven that answering does not import it), the index fetched at start from a private dataset repository, page images left out, a deploy script whose default is a dry run. Reason for stopping there: storing SFS-derived text at a third party and opening a public address are the owner's decisions.
5. Not tested for the hosted demo: the image build (no Docker daemon on the laptop), the index download in the container, the browser's password prompt behind the Space's proxy.
6. The freeze of 12:00 holds for the answer pipeline. These additions are packaging and went in between 11:43 and 11:59 at the owner's request.

## Main folder on v2, report cut to the page limit (5 Dec, 11:24)

1. The main folder was moved to v2 at 11:20 on the owner's word ("also switch"), by fast-forward. Checked there: the new defaults load, 1,317 tests pass, the owner's server on port 8000 was left running (it serves v1 until they restart it). The "new UI commit" the owner mentioned is `c88c80a`, already merged.
2. The team's question file is not published (owner: "dont push the question file"). It is now ignored by git (`/practice_set/team_questions.*`); the report says that the file is not in the repository.
3. The report is `technical_report.md` in the repository root, the template's file, with the picture link `docs/flow.svg`. The long draft `docs/technical_report_draft.md` is removed; git history keeps it, and its detail is in `state.md` and here. Reason: one report in the tree, in the place the template gives it.
4. Cut from about 4,700 to about 2,900 words: 5 pages as A4 PDF at 10 pt (limit 6). Taken out at the owner's wish for a clean report: commit hashes, clock times, licence names of models and code (the template's own licence line stays), setting names where the sentence works without them, internal milestone names, the tables of single runs merged into one.
5. Kept on purpose: the test-set numbers with the note that they are version 1's, every limitation with a number, the disclosure of AI coding assistants and of the old UI's canned demo answers, the lookup and probe seeds and the tag name (the template asks for seeds and the exact commit; the tag names it without a hash).
6. Still placeholders in the report's header: team name, members, video link. Reason: only the owner has them. The PDF is made again when they are in.

## Product page on request: asked, started, dropped (5 Dec, 11:14)

1. The owner asked at about 11:05 whether the UI can show a picture of the product when the question asks for one. Found: the index stores an image of every page (5,644) and the server serves them, but no cut-out product pictures; asked to show a picture, the assistant answers "not documented" and cites nothing, because the model reads text only.
2. Two coders were started in side folders to attach the product's data-sheet page to such answers (trigger words in the settings, the request to the model untouched) and to show it in the UI. Reason for starting before the owner's answer: 50 minutes to the freeze; nothing was to be merged without their word.
3. The owner declined at about 11:11 ("nah lets not ship it then"). Both coders were stopped; their unfinished, untested work is kept as marked commits on the branches `v2-pic-be` and `v2-pic-ui`, not merged, and the work folders are removed. Reason for keeping: it costs nothing and is a start if the idea returns after the event.
4. Not built either: showing the cited page as a picture in the source cards. Reason: it was not asked for, and the freeze is near.
5. Seen while checking the main folder: `build` got one UI commit after the tag (`c88c80a`, app renamed to FixFinder, made by the owner in another session). It touches only `src/ui-react` and is merged into `v2` (`750b9da`, 1,317 Python tests pass, the UI files are the same as on `build`). The tag `v1-frozen` stays where it was.

## v2 adopted after the held-out read (5 Dec, 10:44)

1. The owner agreed at 10:34 ("yes") to take C3 to the held-out read in spite of the failed training guard. Reason given to them: the two questions behind the failure get the same request with and without the setting; the decision was theirs because the rule said a failed rule is final.
2. Held-out probes, read once, totals only: 107 of 120 (v1: 107; vague 13 against 12, comparisons 14 against 15). The rule (total at least 106, no family more than 1 lower) is met. C3's settings are v2's defaults (merge `9174ee3`).
3. v2's other numbers with the same settings: lookup 80 of 80, extra 3 agree, 5 partly, 2 disagree, conflict check 24 of 24. No v2 closing run on top. Reason: these runs are the measurement; a test pins that the defaults equal the flags.
4. The test set is not run on v2, and the report says that its numbers are v1's. Reason: v2 rule 4 of 09:23. Offered to the owner and not done without their word: a count, without model call and without showing the questions, of how many test questions get a different request in v2.
5. The main folder is not moved to v2 by me while the owner records the demo video on it. Reason: their server runs from that folder; the switch is a fast-forward that takes seconds once they say so.

## v2 candidates read (5 Dec, 10:30)

1. C1 (three table settings plus connection reuse) is rejected. Reason: training must-have 23 of 28 against the hour's default of 26, the rule needs 25; a failed rule is final. Also against it: the stricter fill rule takes the pack size from 41 table rows and fills 146 cells that nobody checked.
2. C2 (C1 plus a registry rule in the prompt) was stopped unread and is rejected. Reason: it contains C1. The rule stays in branch `v2-prompt`, unmerged.
3. C3 was written down at 10:11, before its start: only `answer.evidence_conflict_rows=one_per_doc`, plus connection reuse. Reason: a rule-made check of 24 questions on products whose catalogue and product sheet give different article numbers went from 10 right to 24 right with the table settings, and with this one setting alone it is again 24 of 24.
4. C3 fails the training guard by the letter (21 of 28 against 25, needs 24) and passes the others (probes 104 against 103; team set no kind more than 1 lower, the aimed-at question from 0 of 2 to 2 of 2). It is not adopted by me. Reason: "a failed rule is final" was written so that I cannot argue a result away.
5. What I put to the owner instead: a check without any model call shows that the request to Apertus is byte for byte the same with and without the setting for the two training questions that lost facts (and for 8 of 10 training, 28 of 30 team, 118 of 120 probe questions). The loss is the gateway answering the same request differently. Whether that outweighs the letter of the rule is the owner's decision.

## v2 measuring: what the morning showed about noise (5 Dec, 10:30)

1. The gateway does not repeat itself at temperature 0: of 10 training answers, 4 to 5 are word for word the same between two runs of the same code. One training question flips between a full answer (3 of 3 facts) and "not documented" (0 of 3) on the same request.
2. Training totals on identical frozen code this morning: must-have 23, 23, 26, 25 of 28; status 9, 9, 10, 10. A guard of "not more than 1 lower" on this set is narrower than its own noise. It stays as written for today; the lesson goes into the report.
3. New instrument: `prompt_diff.py` (scratch) records the request for each question with and without a setting and calls no model. It splits a set into questions a change can affect and questions it cannot. Reason: on a noisy gateway this is the only clean way to see what a narrow change does.
4. A fresh default side is run at the same time as each candidate from a separate folder at the frozen tag. Reason: the Apertus call went from 4 s to 12 s during the morning, and an hour-old default is a different gateway.
5. The team's table questions are answered wrongly for four different reasons (catalogue against product sheet, merged columns from parsing, a header shifted by one column, the model comparing ranges wrongly). Only the first has a fix that could be measured today.

## v2: pass rules, written before any v2 run (5 Dec, 09:23)

1. Every change sits behind a setting that is off until its pair is read. A pair is the change against v2's default on the same server in the same hour: training set (status at least 9 of 10; must-have facts not more than 1 below the default of that hour), lookup (not more than 1 below), development probes (no family more than 1 lower, total not more than 1 lower), team set (the kind of question the change aims at higher, no kind more than 1 question lower).
2. The team set is a development set from now on. Reason: its results were read question by question at 09:05, so it can no longer count as unseen for v2.
3. A change that passes its pair is read once on the held-out probes, totals only: no family more than 1 lower and the total not more than 1 lower than v1's 107.
4. The SFS test set is not run on v2. Reason: it was measured once, on v1; choosing between v1 and v2 by it would be tuning on it. If v2 is submitted, the report says that the test-set number belongs to v1.
5. A change that has not passed by 11:15 is not adopted today, and a failed rule is final. Reason: code freeze at 12:00; the owner asked not to end in an endless loop.

## v1 frozen as a tag; v2 on its own branch and folder (5 Dec, 09:23)

1. The owner's decision (09:18): "so lets freeze this setup. but in a new branch or something as a v2, we need to work on the index rebuild or whatever it is to make things right." v1 is the tag `v1-frozen` (branch `build`); v2 is the branch `v2`.
2. v2 lives in its own folder, `.worktrees/v2` inside the repository (ignored by git), with its own copy of the index and of the work caches. Reason: the main folder stays on the frozen code and index, so the owner's demo and the video cannot be hit by half-finished work.
3. v2 runs with the main folder's Python environment (`PYTHONPATH=src`), not with a second one. Reason: a second environment takes about 1.5 GB and the disk has under 5 GB free.
4. v2's first target is wrong values from product tables (team set: 3 of 6 fully right where the source leaves a cell empty). Lists of fitting products and the rare ask-back are not started. Reason: two and a half hours to the freeze; one change measured properly is worth more than three unmeasured.
5. Of the five gateway tips the owner pasted, only connection reuse concerns our code, and it is small (measured below in state.md); it is the second v2 change. Tips 1 to 3 are for whoever runs the gateway. Streaming without buffering was already in place.

## Submission: how others run it (5 Dec, 09:13)

1. The path for judges and for SFS is everything on one machine: `uv sync --extra server`, `.env`, the model server started from this project, `sfs ingest`, `sfs serve`. Reason: the GPU Space is private and on another account, so nobody else can reach it; SFS's aim is their own setup.
2. No launcher script and no Docker file. Reason: the documented commands worked unchanged on a fresh clone (two terminals, seven commands); new code three hours before the freeze is a new place to fail.
3. `.env.example` now holds the address of a model server on the same machine and the small re-ranker's name. Reason: a copy of it then needs only the three LLM values and a token; the token stays empty because a default secret in an example file ends up in use.
4. The index build's stop at low disk space (it ends with exit code 0 and a partial index) is described in the README and not changed. Reason: the pipeline is frozen; found because the laptop has 3 GB free.
5. Nothing was pushed, the team's question file was not committed, and no history was rewritten. Reason: a public push cannot be taken back; these are the owner's decisions (state.md lists what the history check found).

## Team set measured once; the pipeline stays frozen (5 Dec, 09:01)

1. The team's 30 questions are a third measurement, run once, and are not used for tuning. Reason: they came after the freeze; a change now would make the test-set number stale; three hours are too few to prove a change against the measured noise; the owner's rule against overfitting.
2. The harness was not changed for them: a scratch script writes the sheet in the practice-set format and calls the same `run_eval`. Reason: frozen code; same judge and scoring, so the numbers compare.
3. Results go into the report as measured: status 24 of 30, facts 56 of 81, median 8.6 s. Weak kinds: a question back in 1 of 5, empty table cells right in 3 of 6, complete lists in 0 of 5.
4. The two new weak points (empty cells, lists) are not fixed. Reason: the first needs a change in the index build and a new index, the second a prompt change; both would undo every measurement of this morning.
5. Response times are reported with the gateway's share: the same training set took 5.8 s at 08:30 and 7.9 s at 09:03 with the same code. Reason: the closing run's number alone would promise more than the final list will show.

## Closing run read; test set measured once; pipeline frozen (5 Dec, 08:42)

1. The closing run on the GPU is the one that counts: every run 0 error rows, commit `d4ae53b`, clean tree. Training set: status 9 of 10, facts 23 of 28, median 5.8 s. Lookup 80 of 80. Development probes 107 of 120.
2. The test set was measured once, at 08:41, totals only: status 5 of 5, facts 10 of 15, no forbidden statement, expected document cited 0 of 3, median 6.0 s. Reason for "once": the PRD's rule that the test questions are for measuring only.
3. The pipeline is frozen from 08:42: no prompt, setting or pipeline code change. Reason: any change would make the test-set measurement stale, and nothing may be tuned on it.
4. The weak test-set numbers (a third of the facts missing, 0 of 3 expected sources cited) go into the report as measured and are not investigated. Reason: looking at the test questions to explain them is exactly what the rule forbids.
5. The 5 second goal is reported as not reached (5.8 s and 6.0 s). Reason: it is the measured median; the Apertus call alone takes 4.1 to 4.5 s.

## Guards pass: the candidate is the default; closing run on the GPU (5 Dec, 08:29)

1. The synthesis rule and the two repairs are defaults (commit `5459ee2`). Reason: rule H passed on the held-out half and every guard passed; all rules were written before the runs.
2. Two guards sit exactly on their threshold (must-have facts 22 of 28, one fewer than before; extra questions 2 disagrees). They pass and the change stays; the report names the one fact fewer. Reason: moving a threshold after the run, in either direction, would be the trick the owner ruled out.
3. The answer-step tests now pass the registry codes, and one new test pins the defaults. Reason: with the repairs on the answer step needs the registry; 32 tests said so.
4. The closing run goes to the GPU. Reason: the Space answered 44 of 45 probes since 08:02 and the server check passed; only there the times are response times.
5. If a run of it has an error row, the whole closing run is repeated on the laptop and only that one is read. Reason: written before the run; runs from two servers are not mixed.

## GPU Space: the reviewer's finding; runs stay on the laptop (5 Dec, 07:59)

1. Most likely cause: the venue's Wi-Fi stalls requests to hf.space names it does not know (reviewer: about 70 %; security software on the laptop about 20 %; Hugging Face's edge about 10 %). Reason it is not the token or the account: the request hangs the same with no token, the right one and a wrong one.
2. All remaining runs, also the closing run, stay on the local model server unless the owner changes network. Reason: names flip between answering and hanging within minutes here, and a run with error rows is not a measurement.
3. Response times in the report are the A10G times of the night, labelled as such. Reason: local times are not response times.
4. I do nothing to get around the network. Reason: changing network or asking the venue's IT is the owner's decision.
5. The live demo must not depend on the Space from this Wi-Fi: local model server (about 15 seconds an answer) or a hotspot. Reason: `.env` names the Space, and a server started with it would hang on every question.

## Held-out pair read once: the candidate passes rule H (5 Dec, 07:57)

1. Rule H passes: default 104 of 120, candidate 107; comparisons 12 to 15 (gain 3, loss 0); the other five families unchanged; no error rows. Reason it counts: read once, totals only, both runs on the same (local) server.
2. The candidate (synthesis rule plus the two repairs) is not a default yet. Reason: its guards are still running, and a candidate whose guards did not run is not made default.
3. The held-out half is not read again for this candidate. Reason: a rule that was read is final.

## Architecture slide; GPU Space handed to a separate reviewer (5 Dec, 07:53)

1. The deck gets an animated architecture slide as slide 6. Reason: the owner asked for it.
2. The deployment slide is folded into that slide's click row, so the deck stays at 10. Reason: the event allows 10 slides at most (`README.md`); its three points are all in the row.
3. The slide says "one Apertus call", not "one model call". Reason: search and re-ranking use models too.
4. Why requests do not reach the restarted GPU Space is debugged by a separate Opus reviewer, read-only, until 08:15. Reason: the owner asked for it; my first diagnosis ("every hf.space address") was too broad.
5. That reviewer may not get around a network control. Reason: if the Wi-Fi is the cause, changing network is the owner's decision.

## Pitch deck: first pass in the owner's copy of the template (5 Dec, 07:29)

1. I fill the pitch deck now. Reason: the owner asked for it while the runs go; before, it was the teammates' part.
2. Only measured or sourced numbers are on the slides; the weak ones are in the speaker notes of the results slide. Reason: the owner's rule of no tricks; the slide is titled "Measured, not claimed".
3. The "race" and "quiz" slides of the template are removed. Reason: one needs a manual search time nobody measured, the other a wrong answer of another chatbot that I would have to invent.
4. A deployment slide is added. Reason: the owner said the jury's main point is how easily this moves to their own setup; since this morning there is a laptop run to show for it.
5. The demo gets its own slide with an empty frame, second to last. Reason: the owner asked for space for a demo at the end; the closing slide stays up for questions.

## Space address unreachable; runs back on the laptop (5 Dec, 07:24)

1. The remaining runs go to the local model server again. Reason: since 07:09:50 no call to any `*.hf.space` address gets an answer from this laptop (TLS completes, then nothing), although the Space ran and Hugging Face reports no incident; waiting costs more than the hour the local runs take.
2. Nothing in the judging changes, and no held-out question was answered before the switch. Reason: the GPU script never started a run.
3. The final run uses the GPU only if the address answers again. Reason: response times count only from the GPU; if it stays unreachable, the times quoted are last night's from the A10G, with that label.

## Development pair read: the candidate shrinks (5 Dec, 07:09)

1. `answer.extras_wording=general` is rejected. Reason: with it and the synthesis rule together the vague family lost 2 of 20 on the development half, below the "no harm" limit of -1; the total stayed at 106 of 120.
2. The candidate is now the synthesis rule alone plus the two repairs. Reason: the rule written at 04:16 says so for this case; it was the change with the highest total on the first reading.
3. The shrunk candidate goes straight to the held-out pair on the GPU, with no further development run. Reason: the written rule gives it none; a new development run would be a second try.

## New GPU Space answers; the rest of the round moves to it (5 Dec, 06:48)

1. Runs after the pick go to the GPU Space, not the laptop. Reason: the Space answers since 06:46 and passed its check; it is about four times as fast; the final system runs on the GPU.
2. The development pair stays on the laptop, where it began. Reason: both runs of a pair must be on one server.
3. Nothing in the judging changes: rules D, H and R, thresholds, margins, totals only for the held-out half. Reason: only the place of the runs changes, and it is written down before any of those runs starts.
4. The laptop's partial held-out run (begun between the pick and my stop) is not read. Reason: its pair is run on the GPU; reading it would be a second look at the held-out half.

## New Space: smaller image; what to show at submission (5 Dec, 06:42)

1. The Space image holds only the small re-ranker (`c515c32`). Reason: the first build under the new account was killed for memory while it downloaded the 4B; the default pipeline no longer uses the 4B; 2.5 GB instead of 10.7 GB builds and wakes faster.
2. The cost is accepted: the 4B is not reachable on this Space until the variable `RERANK_MODEL` names it and the Space is rebuilt. Reason: every 4B number we quote was measured on the old Space and is labelled so; nothing still to run needs the 4B.
3. Recommended to the owner, not decided by me: answer the final question list through the GPU server and name the hardware; state on-premise as the target; cite the laptop run as proof that it moves. Reason: response time is one of the four things SFS scores (6.3 seconds on the GPU, 15 on the laptop), and the jury looks at sovereign deployment; PRD section 14 already calls the rented GPU a stand-in for an on-premise server.
4. I do not claim to know the event's hosting rules. Reason: I have the PRD and the report template, which ask to state the target architecture and to separate build-time from run-time dependencies; a rule text I have not seen.
5. The laptop run is now evidence, not a claim: same training-set scores as on the GPU. Reason for writing it down: before today the documents said "deployable in principle, not tried".

## Wave 3 decided; new GPU Space (5 Dec, 06:38)

1. The sizes fix is a default (`answer.sizes_apart_max: 3`). Reason: on the 13 questions it touches (development half and the seed-3 slice) 3 were gained and none lost; the 25 untouched questions had the same prompt and the same pages and none changed side.
2. The letter fix is a default (`retrieval.size_letter_across_space: false`) without a measured gain. Reason: it touches only 2 probe questions, fewer than the 5 the rule asks for a measurement; it passes on the offline proof (38 of 46 wrongly kept letters gone, no registered size lost) and the guards. Both touched questions went from fail to pass.
3. Both defaults were switched before the second run of stage B started. Reason: so that every pair of stage B has the fixes on both sides, and the candidate is measured on top of the defaults it will ship with.
4. My commit of the new defaults went in with 4 failing tests and was repaired two minutes later. Reason it happened: the command's exit status came from `tail`, not from `pytest`; the tests pinned the old defaults. From now on the test result is read before the commit, as a step of its own.
5. The model server was deployed as a new Space under another account, with the token the owner put into `.env`. Reason: the old account is out of credits; the owner said to do it. The account's name stays out of the repository; the old Space stays paused.

## Owner: small re-ranker everywhere; no GPU until a coupon (5 Dec, 06:26)

1. The small re-ranker (0.6B, pages cut to 512 tokens) is the default (`6f7e857`). Reason: the owner chose (b); response time is scored on the final question set, and the small one answers in about 6 seconds on the GPU against about 13, with the same fact scores on the training set and 80 of 80 on the lookup check.
2. All remaining runs are made on the local model server. Reason: the owner is out of Hugging Face credits and restarts the Space only when a teammate brings a coupon; the freeze at 12:00 does not wait.
3. The selection made with the 4B on the development half stands; the other side of every remaining comparison is the new default on the local server, also on the held-out half. Reason: a candidate has to be compared with the default it would replace, on the same server; the old held-out default run was never read, so the held-out half is still read once.
4. The noise margins are not measured again for the small re-ranker. Reason: 20 minutes per run on the laptop; said in the report.
5. Runs are started under `caffeinate -i`. Reason: the laptop slept from about 04:43 to 06:19 and a run stood still and failed; this keeps it awake only while my runs go.

## Wave 3 reviewed and committed (5 Dec, 04:41)

1. The letter fix reads the registry instead of dropping every letter after a space. Reason: the coder's own count showed that the plain rule would lose 18 registered sizes that are written with a space before their letter; now a letter stays only when that product has that size with that letter, and 0 are lost.
2. Wave 3 went in as one commit with both settings at the old behaviour (`65ef2e7`). Reason: at the defaults the new conditions are short-circuited, so the code path is the old one; I read the diff and 1,288 tests pass. A default run on the training set is the first run when the GPU is back, to see it on the real pipeline.
3. Only the two-facts family is run for wave 3, and the letter fix gets no measured gain. Reason: counted before any run, the sizes fix touches 13 questions of the two probe slices, the letter fix 2, and neither touches a lookup, training or extra question; rule W3 says a fix with fewer than 5 touched questions passes on the offline proof and the guards, and the report says so.
4. The wave 3 runs are made now on the local model server with the small re-ranker on both sides; if the GPU is back before 10:00 they are repeated on the default configuration and those decide alone. Reason: written before either set of runs exists, so that the second set is not a second try.
5. The five verdicts of the development half were read once more under a stricter pass rule, offline: all five stay. Reason: the reviewer found faults in the frozen rule, and a verdict that hangs on a fault would be worth nothing. The frozen rule still decides.

## Model server paused (5 Dec, 04:32)

1. Stage B was stopped after 16 answers; nothing is read from it and it starts again from its first run. Reason: the GPU Space shows the stage "paused" since about 04:20, so every later question was an error row; a run with error rows is not a measurement.
2. I do not restart the Space. Reason: my one call to restart it was refused by this session's permission layer; a paid machine on the owner's account that someone or something paused is the owner's to start. The owner was notified at 04:31.
3. Work that needs no server goes on: wave 3 in its own work tree, its review, the offline counts, the documents. Reason: the freeze at 12:00 does not move.
4. A local model server with the small re-ranker is tried as a fallback for the demo and for the paired runs of wave 3. It does not replace stage B. Reason: rules D and H name runs made with the 4B on the GPU as the other side; a comparison across two servers and two re-rankers would not be the comparison the rules describe.
5. If the server comes back late, the one test-set measurement comes first, then stage B, then wave 3. A change whose runs did not happen stays off.

## Failure analysis and wave 3 (5 Dec, 04:29)

1. An independent reviewer read the 14 failures of the default run against the page text. Result: none is a search miss (the page was in the context every time); 5 times the model wrote the content but called it a refusal or an ask-back, 5 times the answer was wrong or incomplete, 1 pass rule was too strict, 3 comparison questions were flawed. Reason for the review: a pass count does not say why a question fails.
2. Two code bugs it found are being fixed (wave 3), each behind a setting at the old behaviour: a question that gives two sizes apart from the product gets no table rows; a one-letter word after a size (Italian "e") is read into the product code. Reason: I repeated both on the real index; both are faults of a rule in code, not wording for one question.
3. The pass rules and the question generator stay frozen until the round ends, although the reviewer found faults in them (among 120: one false pass, one lucky pass, one too-strict fail, three flawed questions). Reason: this round compares runs pair by pair under one rule, and the faults hit both sides alike; a rule changed in the middle would be a second measure. Wherever the number is quoted it is 106 of 120 with these faults named (104 to 110 depending on how they are counted).
4. Not taken up: a second model call for refusals that carry content, and a check of every article number against the code it is named with. Reason: the first costs a call of about 6 seconds and can turn true refusals into answers; the second can not be measured before the freeze. Both go into the limitations.
5. Wave 3 is judged only on the questions whose reading the fixes change, found by script before any run (rule W3 in `state.md`). Reason: the fixes act before the model call, so every other question gets the same prompt and its flips are chance.

## Measuring round: development half read (5 Dec, 04:16)

1. No limit is widened. Reason: the default against itself on the frozen 100 questions moved no family by more than 1 and the total by 0; the comparison family gave 13 of 20 twice with no question changing side.
2. `synthesis_rule` passes rule D. Reason: comparisons 13 to 16 of 20 (3 gained, 0 lost), total +3, no family below -1.
3. `extras_wording=general` passes rule D on "no harm" only. Reason: total -1 (4 gained, 5 lost), no family below -1. It brings no gain; it is in because it replaces examples taken from training questions.
4. `reasoning_style=parts`, `evidence_position=after_context` and `closing_reminder` are rejected and not run again. Reason: `parts` loses 5 of the vague questions (it answers instead of asking back; its +2 on two facts and +2 on comparisons do not count against that); evidence after the context: total -3, two facts -2; the reminder: total -3, and internal ids in 12 of 120 answers against 5.
5. The guard "no check worse than on the default" gets a noise margin, written at 04:16, before the first candidate run ended. A check is worse when the candidate lies above the default on the same questions by more than that check moved between default runs: 2 for check 2, 3 for check 3, 1 for check 4; for every other check any rise counts. Reason: three default runs on the same 100 questions gave 1, 1, 3 (check 2), 6, 9, 8 (check 3), 2, 3, 3 (check 4) and 0 everywhere else; without a margin the guard would fail on chance alone. The margin comes from default runs only.

## Report draft: my mistake, corrected (5 Dec, 02:49)

1. I had the technical report written although the team gave the report, the deck and the video to the teammates on 4 December. Reason it happened: that decision was no longer in my working memory; I found it in this file's first group while updating the milestone table.
2. The template file is restored and the draft moved to `docs/technical_report_draft.md`. Reason: the teammates' file must not be changed by this branch; the draft may still save them time.
3. Whether the draft is used is the owner's and the teammates' call. I do not fill the header, make the PDF or touch deck and video unless asked.
4. A clean checkout was tested for the README part of M10, which is ours: install, tests and commands work; ingest and an answer were not tried there. Reason: they need the documents, the key and the GPU server.

## Gateway fault during the first chain start (5 Dec, 02:40)

1. The chain was stopped after 14 questions and restarted at 02:41; nothing was read from the broken run. Reason: the gateway answered "403 - invalid API key" for about two minutes with a key that worked before and after, so every question was an error.
2. The client now retries a 403 like a rate limit. Reason: the fault was partial (image calls and 6 of 8 burst calls passed in the same minutes); with a key that is really wrong the cost is a few seconds before the same error.
3. A run in which any question ended in an error is repeated once. Reason: a run without answers has no result; this is not a second try at a pass rule.
4. I made this three-line change myself instead of briefing a coder. Reason: the chain could not start before it, and a brief would have cost more than the change; two tests cover it.
5. The technical report was drafted by an Opus writer while the chain ran. Reason then: the file is still the event's template and the machine was busy anyway. Corrected ten minutes later, see the group above.

## Measuring round: rules fixed before the runs (5 Dec, 02:31)

1. Five prompt changes get one run each on the development probes; the candidate that comes out is decided on the held-out half, read once. Reason: a decision on questions that were looked at is a decision on memory.
2. A replacement of a fitted sentence only has to do no harm; an addition has to show a gain of 2 questions where it claims one. Reason: the default moves by 1 per family and 2 in total by itself (two default runs, 97 questions compared), and an addition makes the prompt longer for every question.
3. The note for unknown codes is rejected without a run. Reason: the default refuses 20 of 20 unknown codes twice, so there is nothing to gain; the note fires on 4 of 18 everyday technical questions, a harm no probe family can see.
4. The check for unsupported product codes stays off, and the second call for ask-backs is not measured. Reason: 0 of 132 answers on four default runs carry a code that is on no cited page; stripping leaves a code in 2 of 56 ask-backs, so a second call buys nothing.
5. Accepted harness changes become defaults without asking again; the re-ranker does not. Reason: the owner asked for a better harness with every decision logged; the re-ranker was a different question and is still open.

## Wave 2 reviewed and committed (5 Dec, 02:26)

1. All of wave 2 went in as one commit, every setting at the old behaviour. Reason: the nine settings share two files, and a setting without its code would be a stub.
2. Before the commit I replayed both repairs over all 1,549 saved answers and read every changed sentence. Reason: a repair that edits the answer text in code must never produce a broken sentence; the replay found doubled words ("Product Sheet Product Sheet"), fixed before the commit.
3. A registry entry counts as a product code only if it holds a digit. Reason: 85 of 463 entries hold none (abbreviations, material names, two everyday nouns) and made the repair cut a list of materials out of an ask-back. One definition for the measure and the repair.
4. The registry itself is not cleaned now. Reason: a rebuild changes search for every question and could not be measured before the freeze; the digit rule removes the harm where it showed.
5. Wave 2 was committed only after a real run showed the defaults unchanged: same prompt size, pages, status and number of model calls for 10 of 10 training questions.

## Probe sets frozen (5 Dec, 02:19)

1. Two halves of 100 rule-made questions, five families of 20, four languages; the halves share no wording, product, code or value. Reason: the measuring base had to be wider than 20 practice questions, and one half must stay unread.
2. An "answerable" family stands next to the refusal and vague families. Reason: without it every change that makes the model more cautious would look like a gain.
3. A sixth family, comparisons, is added before any change is measured; the five families must stay question for question the same (fingerprints recorded). Reason: one planned change is a rule for comparisons, and no family could judge it.
4. The warranty kind was left out by the coder, and I agree. Reason: the index holds warranty documents, so such a question can be answered truthfully and a pass would be unclear.
5. The lookup-based families lean on about 15 products per half. Known limit, accepted: 20 questions per family mean one question moves a rate by 5 points, which is why the rules count questions, not rates.

## Wave 2 started; what wave 1 showed (5 Dec, 01:57)

1. Wave 2 was started while the probe coder still works. Reason: its files are separate, and every wave 2 change is off by default, so nothing is judged before the probe sets are frozen.
2. The settings for wave 2 were added by me first and stay uncommitted until their code is reviewed. Reason: coders must not share `config.py`, and a committed setting without code would be a stub.
3. The repairs come first among the changes. Reason: the new checks show that every ask-back today lists product codes and that an internal document id reached the answer in 18 of about 40 saved runs; the prompt forbids both and the model does it anyway.
4. The default is run twice on the development probes before anything is compared. Reason: with an identical prompt only 5 of 10 answers came back word for word the same; the number of answers that flip by themselves is the noise a change must beat.
5. `best_last` is not measured yet. Reason: with it the evidence row cap would keep the rows of the lowest ranked documents; that has to be fixed first, and the audit ranks it behind "evidence next to the question" anyway.

## Audit of the harness: what I take from it (5 Dec, 01:49)

1. The probe sets get answerable twins and refusal kinds the prompt does not name. Reason: as briefed they would have rewarded any change that makes the model more cautious, and confirmed the rule written for them.
2. One run per configuration, compared question by question, instead of two runs. Reason: at temperature 0 two runs of the same configuration gave the same scores twice tonight; more questions tell more than repeats.
3. A third slice of probe questions is kept unread until one final check. Reason: every decision read from the held-out half wears it out.
4. The relevance floor gets no measuring round, and "best page last" waits behind "evidence next to the question". Reason: published results say plausible near-miss pages hurt and random fill does not; input tokens barely cost time here; best-last would put the weakest page into the first place, the place that steered answer length tonight.
5. Wave 2 takes the audit's changes 1 to 5; the quote field (6) is not built. Reason: copying rows into the reasoning made table answers worse on 4 December, and there is no time to measure it properly.

## Fitting that is already in the prompt (5 Dec, 01:49)

1. The audit found about six prompt sentences written for single training questions; the retrieval code, glossary, aliases and domain notes are clean. Reason for trusting it: the facts it quotes from runs match what I saw in tonight's runs.
2. Nothing is removed blind. Each fitted sentence is replaced by a general form behind a setting and measured on the probes. Reason: removing a rule without measuring is the same mistake as adding one.
3. The pinned overview page is dropped for good. Reason: it was built because three training sources are one page, and it was measured harmful.
4. Schedule adopted: no prompt change after 10:00, then one full run on the chosen defaults, the one test-set measurement by 11:30. Reason: the numbers for the pitch must come from a frozen state.

## The middle option for speed is dropped (5 Dec, 01:44)

1. The 4B re-ranker with pages cut to 512 tokens is not proposed. Reason: one run gave 2.4 seconds less (10.4 s against 12.8 s) and 21 of 28 facts, under the threshold of 22; the small re-ranker at 512 tokens gives 6.5 seconds less with 23 of 28.

## Harness wave 1 started (5 Dec, 01:39)

1. Four subagents, each with its own files: probe questions, checks over saved runs, context composition settings, an independent audit. Reason: the owner asked for different subagents; these four do not depend on each other.
2. The measuring side comes first (two of the four). Reason: without questions nobody has tuned on, no change can be judged.
3. The first two harness changes are the order of the context and a relevance floor for fill pages, both default off. Reason: tonight's runs showed that what stands first in the context changes how much the model writes; neither change is argued from a question's wording.
4. No prompt wording is changed in wave 1. Reason: prompt wording is where fitting to the 20 known questions happens most easily; it waits for the audit and the probe sets.
5. The auditor also looks for fitting that is already in the harness. Reason: the owner's "again shouldnt overfit on anything" covers what was built yesterday too.

## Follow-up to the confirming run (5 Dec, 01:39)

1. The pinned overview page stays off. Reason: the second run of the same configuration lost the same four facts with the same one-sentence answers; it is an effect of the page in first place, not chance.
2. The speed part alone (small re-ranker at 512 tokens) met all seven thresholds on fresh runs: 6.3 s median against 12.8 s, facts 23 of 28 like the default, lookup 80 of 80. Reason for measuring it: it is two of the three settings the owner had approved for a test.
3. The default is still not changed. Reason: the owner's go-ahead covered the combination that failed; I said I would change nothing if it failed.
4. My recommendation is to switch. Reason: 6.5 seconds less waiting per answer; the cost seen so far is one expected page fewer in the context on the training set (4 of 6 against 5 of 6), with no fact lost.

## Harness engineering: how it will be run (5 Dec, 01:36)

1. The round starts after the follow-up measurement. Reason: the owner's words: "After this ends, launch different subagents to make the harness better. lets do harness engineering."
2. "Harness" is read as everything around the one model call (context, prompt, schema, checks, retries) plus the measuring side. Reason: that is where the system can still improve; the model and the documents are fixed. This reading is mine.
3. The measuring base is widened first, with new rule-made questions split into a development half and a held-out half. Reason: the owner's words "shouldnt overfit on anything"; the 30 questions we have were looked at all day.
4. Every change names a failure class, sits behind a setting, and is accepted only by a rule written before its run, on the held-out half. Reason: the same.
5. The 5 test questions decide nothing and are opened by nobody. Reason: PRD hard rule.

The full protocol (8 points) is in `state.md` under "Harness engineering".

## Confirming run: rule not met, default unchanged (5 Dec, 01:30)

1. No default was changed. Reason: must-have facts on the training set were 19 of 28; the rule fixed before the run needs 22. The other six lines were met (5.1 s faster, lookup 79 of 80, extra set 0 disagree).
2. The loss was in the writing, not the search: two answers were one sentence long with the right page in the context and cited. Reason for saying so: the run tables in `state.md`.
3. A follow-up measurement is running: the same candidate once more, and the speed part alone (small re-ranker at 512 tokens, no pinned page) on all three sets against the same thresholds. Reason: the 5 seconds are the biggest lever on waiting time, and it is worth 8 minutes to know which part cost the facts.
4. A second try of the first candidate can not make it pass. Reason: a rule that allows retries until it passes is no rule.
5. Any change of default after this needs the owner's word. Reason: their go-ahead covered the combination that failed.

## Confirming run for the faster re-ranker (5 Dec, 01:19)

1. The run is started. Reason: the owner's words: "update state and decisions. Then run it."
2. What "it holds" means was fixed before the run: seven thresholds, each the baseline minus the spread of single runs (table in `state.md`). Reason: a rule chosen after seeing the numbers can be made to fit them.
3. The current default runs once more in the same batch. Reason: the gateway's speed changes by the hour, so times from yesterday evening do not compare.
4. If the rule is met, the default changes and the sets run once more on the new default. Reason: that run is the new baseline, and a second sample; if it breaks the rule, the default goes back.

## Streaming built and measured (5 Dec, 01:16)

1. Streaming stays on by default. Reason: measured on the real pipeline, it is not slower (model step median 5.9 s streamed, 7.0 s plain, four alternating rounds).
2. The old path stays as the fallback, with a switch (`serve.stream_answers: false`). Reason: a demo must not depend on the newest part.
3. Streaming changes no prompt, no retrieval, no check and no result. Reason: the eval numbers must still describe what the UI shows.
4. Not changed for speed: the re-rank still takes 7.4 of about 14 seconds. Reason: swapping the re-ranker changes a default that the comparison table only measured once; that needs the owner's word.

## Streaming and the four open points (5 Dec, 00:59)

1. Answers are streamed: the UI shows the text while the model writes it. Reason: the owner's words: "Also stream answers as they come."
2. The streamed text is shown as a draft, under a neutral label, and the checked final reply replaces it. Reason: the model names its pages after the answer, and an answer without a valid page becomes a refusal; a draft must not look like a checked answer.
3. A reply to a clarifying question is sent together with the question it belongs to. Reason: the owner took my pick; measured: sent alone, the reply was answered as a different question.
4. A seconds counter and a text for what is happening are shown while waiting. Reason: the owner took my pick; an answer takes about 15 seconds.
5. Left as they are: an example click replaces typed text; one question at a time; several tabs. Reason: the owner took my picks.

## React UI is the default (5 Dec, 00:40)

1. `sfs serve` serves the React build. Reason: in a browser it gave the same page states (153 of 154 fields) and the same pictures as v1, on the real pipeline.
2. v1 stays in `src/ui/`, unchanged. Reason: it is the team's original and the reference for every later comparison; one flag serves it again.
3. The one behaviour that differs visibly: an open source card stays open after a language switch. Reason: React keeps state; closing it again would be extra code for a worse result.
4. Seven edge cases found during the port are listed in `state.md` and not fixed yet. Reason: the owner's order is port first, then edge cases together.

## 3D stage in the React version (5 Dec, 00:24)

1. The 3D welcome stage is part of the React version. Reason: the owner's words at about 00:16: "the 3d thing should also be there".
2. The scene code is moved, not rewritten: same geometry, colours and timings; only the module form and a clean-up function are new. Reason: it is the part the owner called "crazy good", and a line-by-line comparison can prove a move.
3. The scene stays plain three.js at version 0.149.0 and is not rebuilt with a React 3D library. Reason: a rebuild would be a new scene, with new bugs, hours before the code freeze.

## React port of the UI (5 Dec, 00:15)

1. The UI is ported to React with TypeScript and Vite. Reason: the owner's words: "port the ui to react so that every edge cases can be covered. do the porting first."
2. It is a port, not a redesign: the same stylesheet, class names, storage keys and addresses. Reason: the owner called v1 "crazy good"; and with the same class names one browser check proves both versions.
3. The React UI has no mock mode and no canned answers; a reply with an unknown status is shown as an error. Reason: the PRD forbids hardcoded answers, and v1's default would show a refusal in unknown words as a green answer.
4. The build output is committed. Reason: `sfs serve` must show the page on a machine without Node, such as a judge's.
5. `sfs serve` keeps serving v1 until the React version has been seen next to it in a real browser. Reason: a working demo is never replaced by an unverified one.

## UI connected, comparison table read (4 Dec, 23:57)

1. The web server's own access log is switched off; our own line per request holds method, path without the query string, status and duration. Reason: found in review, the UI's deep link `/?q=...` put the question into the log. The message of commit `6863f2c` says the log holds no question text; for deep links that was wrong.
2. A re-ranker stays. Reason: measured, without one the training answers hold 18 of 28 must-have facts instead of 23.
3. No default is changed from the comparison table yet. Reason: one run per configuration; the differences between the 4B re-ranker, the small one at 512 tokens, the pinned overview page and the translated question are within noise. The small re-ranker saves about 5 seconds per question; a confirming run comes first, with the owner.

## Calls handed to me by the owner (4 Dec, 23:47)

The owner's words: "You can take the call for me".

1. The UI's mock mode stays as it is. Reason: the same file holds the example list of the welcome screen, the owner asked for the UI unchanged, and with our server the page never runs in mock mode. The README and the report must say that mock answers are a frontend aid and are used for no demo and no score.
2. A local copy of three.js (version 0.149.0, MIT) is added beside the UI. Reason: the page then calls no outside address, which fits confidential documents and a demo on unreliable network. The UI's own README names this file for that purpose. Three independent sources gave the same bytes.
3. Source marks are added at the end of the answer by the API, not per sentence by the model. Reason: the pipeline knows which pages an answer rests on, not which sentence rests on which page; a mark per sentence needs a prompt change and a measurement round.
4. No quote and no section name per source. Reason: nothing vetted exists to fill them, and an invented quote would be worse than none.

## The team's UI (4 Dec, 23:42)

1. The UI is copied byte for byte into `src/ui/` and is not edited. Reason: the owner's words: "copy it exactly as it is, and connect our api to it."
2. Our API takes the UI's reply shape; the UI is not bent to ours. Our full result stays in the reply under `result`. Reason: the UI shows any status it does not know as a green "answer found", so a refusal sent in our own words would look like an answer.
3. `not_documented` and `out_of_scope` both become the UI's `not_found`. Reason: the UI has three states; both of ours mean "the documents do not answer this".
4. The UI's language is used only when the question's own language cannot be detected. Reason: the PRD says the answer follows the question's language; a bare article number has none.
5. The server redirects `/` to itself with the API address in the URL. Reason: the UI's config file has an empty address, which means mock mode with canned answers; the redirect brings up the real pipeline without editing a UI file.

## Comparison runs while waiting (4 Dec, 23:10)

1. One pass of flag comparison runs was started while the UI's location was unknown. Reason: it is measurement only (no code, no default changed), the PRD asks for the table (M7), and the wait would otherwise have been idle. Nothing is changed from its results without the owner.

## HTTP API (4 Dec, 23:09)

1. The reply of `POST /ask` is the pipeline's result unchanged, plus one image address per cited page. Reason: the page then needs no second format, and the eval, the batch file and the UI all show the same fields. Changed at 23:41: the team's UI has its own format, see "The team's UI".
2. An error reply never repeats the request body, and the log holds status and timings only. Reason: questions and answers carry document text (PRD section 8).
3. The built-in documentation pages of the web framework are switched off. Reason: nothing but the three addresses should answer on a server that holds confidential documents.
4. A page on another machine may call the API only when the owner starts it with `--host` and adds that origin to the settings. Reason: the default keeps the documents on this machine.

## UI phase (4 Dec, 22:56)

1. The browser page comes from a teammate; this repository provides the HTTP API behind `sfs serve`. Reason: the owner's answer when asked who provides the UI.
2. Page images are addressed by document id and page number, never by a file path from the caller. Reason: the documents are confidential and the address must not reach any other file.
3. The server listens on 127.0.0.1 unless started with `--host`. Reason: the same.
4. The API is built before the teammate's code is located. Reason: every page needs it, whatever it is written in, and the wait costs nothing this way.
5. No Gradio page is built here. Reason: the owner said a teammate's UI exists; a second page would be double work.

## Pipeline finished (4 Dec, 21:48)

1. The closing run on commit `fae7a80` is the baseline that every later change is compared with. Reason: it ran alone on the gateway and the GPU, so its numbers and times are honest. They are in [state.md](state.md) under "Closing run".
2. No fix is started before the UI works. Reason: the owner's order of work.

## Registry line and glossary (4 Dec, 21:30)

1. When documents show different article numbers for the same product and size, the answer follows the registry, where the product sheet wins. The evidence block says so in a line of its own and names the documents that differ. Reason: the length question took its number from the 2017 catalogue; with the line it is right three times of three and M4 passes.
2. A size given apart from the product ("die 300 mm") counts only when it is a registered size of the product named in the question. Reason: it avoids reading a thickness or another quantity as a size.
3. The glossary is installed with 457 terms. Reason: 29 against 21 target pages found on 36 meaning-based questions; no change on the 86 training and lookup questions.
4. The session stopped once at 20:38 at a usage limit and the prompt coder was stopped in the middle of its task. It was resumed at 21:03 and finished the same task; nothing was lost.

## Own data sheet (4 Dec, 20:40)

1. For each product named in the question, the best page of its own top-priority document is always in the context. Reason: measured, the re-ranker moved the product sheet down to rank 13 and approval pages took its place; expected page in context on the training set went from 4 to 5 of 6 with no question lost.

## Order of work (4 Dec, 20:26)

1. After the two running coders finish, no new fixes are started. Reason: the owner's instruction: "after they are done, dont work on any more fixing. finish the entire pipeline, then we will work on integrating with the ui, then we will work on perfecting everything."
2. "Finish the pipeline" is read as: everything built is committed, the glossary is installed, and one closing run proves the whole chain on the final state. Reason: that gives the UI a fixed, measured base. This reading is mine; the owner can change it.
3. The comparison runs of M7 and every open defect move to the perfecting phase. They are listed in [state.md](state.md) under "Parked for the perfecting phase". Reason: they are tuning, not building.
4. The UI comes before perfecting. Reason: the owner's order; a working demo matters more than the last points of accuracy.

## Answering (4 Dec, 20:20)

1. Table rows for an article number or a sized code named in the question are found in code and shown to Apertus before the context. Reason: measured on 80 lookups, 55 right before and 68 with this step alone; a second review had advised against asking the model to copy rows itself.
2. Empty cells are filled from the row above only in pack unit columns. Reason: in other columns the cells are truly empty (thread length in 77 of 108 cells), so filling them would state wrong values.
3. Reasoning is limited to 40 words. Reason: accuracy did not drop (37 to 38 on the same 40 lookups) and replies are 14 to 38 tokens shorter, about half a second to a second.
4. A reply cut off at the token limit is retried once with a larger limit and a request to be brief. Reason: one question failed four times because the retry had the same limit.
5. The ask-back rule goes back to its earlier wording. Reason: with the rewritten rule two plain questions of the extra set got a question back and agreement fell from 5 to 3 of 10.

## Retrieval, glossary and working rules (4 Dec, 19:45)

1. The page the registry read an article number or a sized product from always comes first in the context. Reason: measured on 80 lookup questions, catalogue pages with the same number pushed the product sheet out 8 times; after the change it is there 80 of 80 times.
2. Pinning the overview page into every context is built but stays off for now. Reason: one measured run each way: the expected page reached the context 6 of 6 times instead of 4 of 6, but no training answer changed. It is decided in the final comparison runs.
3. The search glossary is filled from the documents only: 457 terms (German 176, French 138, Italian 143), each checked against the index. Reason: on 36 meaning-based questions the right page reached the context 29 times with it and 21 without. Those questions were written by the glossary's author, so the gain is an upper estimate. It is installed after the running measurements end, so that their before and after stay comparable.
4. The re-ranker choice is open. Measured on the same 36 questions: right page in context 29 (none), 27 (0.6B), 30 (4B); among the first three pages 21, 26, 29; time per question 0, about 1.2 and about 6.9 seconds. On 80 lookup questions the three are equal. Judged runs decide.
5. Every coder gets a deadline and a fixed number of measurement rounds, and at most two jobs use the GPU server at once. Reason: four jobs at once made every re-rank call take 17 seconds instead of 2 to 6, and work looked stuck.

## Full index (4 Dec, 18:35)

1. `model_server.embed_batch_size` is 4, not 32. Reason: measured, the longest pages ran the GPU out of memory at 32 per request and the first full rebuild failed at 5,184 of 5,778 pages. The cache kept the finished vectors, so the second run took 97 seconds.
2. The full index is built from one server: 649 documents, 5,780 pages, 463 products, 789 article numbers. The laptop's vectors are kept aside as `data/work/embeddings.laptop.sqlite.bak` and are not used.
3. The lookup check counts an answer as right only when the expected code or number is stated whole and no neighbouring row is stated. A second count shows answers that give code and length apart. Reason: the strict count is the safe one; the second shows how much is wording.

## Scanned table pages (4 Dec, 18:25)

1. About 190 table pages have no native text and are read only by Apertus vision. They are marked as image transcriptions (done in `74cac27`), and an answer will point to the page instead of stating a number from such a table as fact. Reason: on ten test cells vision was right once; a wrong load value stated as fact is the worst failure this assistant can make.
2. No OCR table rebuilder for now. Measured on the same ten cells: an open OCR reader (RapidOCR) reads the numbers right in 8, Docling with OCR in 5. But putting each number into the right row and column needed hand tuning per page. It is parked until the main plan is done.
3. The largest groups of such pages: two pull-through value documents (57 pages), tool manuals (about 50), the scanned ETA load tables (14).

## Independent review (4 Dec, 18:15)

A second reviewer analysed the build from the evidence and looked up published solutions. These lines are what changed.

1. Native page text wins over the vision transcription whenever it is usable. Reason: verified, the overview page has 46 product codes in its native text and the vision text that replaced it keeps none of them. Three of the 10 training questions need that page.
2. M6 is not passed. Hand check of ten table cells read by Apertus vision: 1 of 10 right, with invented rows. Vision stays for prose pages without native text; scanned table pages get a test with an open OCR reader.
3. Decisions are taken on a lookup check built from the registry (80 questions, exact match in code) and on paired comparisons over the train and extra sets. Reason: the judge gave 2 wrong verdicts out of about 50, and one verdict moves a 10-question score by 10 points.
4. On hold (the first point was built later, see "Own data sheet"): the guarantee for a product's own document, copying table rows into the reasoning, new table formats. Reason: the guarantee cannot reach the overview page; the row-copy variant measured worse (3 of 12 wrong against 1 of 12); the Enterprise RAG Challenge winner tried row-wise tables and dropped them.
5. Response time follows output length: about 1.5 seconds plus output tokens divided by 35. Going from 8,600 to 13,300 prompt tokens added 0.3 seconds. So fewer context pages will not buy speed; the re-ranker and the reasoning length will.

## Question pipeline and code finding (4 Dec, 17:55)

1. A size is one number. Numbers after a code, split off by a space, a slash or a dash, are not part of it. Reason: found in review, `BS-6,1×300 300 2156413` was read as size `3003002156413`. Measured on 153,131 page lines: 104 such sizes before, 0 after.
2. Guaranteed pages are taken rank by rank across pools and are kept even when they exceed `context_pages`. Reason: PRD 9.3 promises the top pages of every product and number named in the question.
3. The newest-date bonus needs at least two dated documents of one type that share a product. Reason: measured, a single dated report was lifted above undated product sheets.
4. The token cap counts 2.7 characters per token. Reason: measured against the gateway's token counts; dense table pages have 2.4 to 3.0, prose more, so the cap errs on the safe side.
5. A catalogue row with two known codes and one article number is registered as a combination. Catalogues still never create a product from an unknown code. Reason: about 1,270 pre-assembled items of the German catalogue had numbers no question could reach.

## GPU server and review fixes (4 Dec, 17:41)

1. The model server runs as a private Hugging Face Space on an A10G (`a10g-small`, sleeps after 30 idle minutes). Reason: the team's choice. M2 passed there: a German question ranks the matching English passage first, by embedding and by both re-rankers.
2. Measured on the GPU: one query embedding 0.3 s; re-ranking 30 pages of about 1,000 tokens takes 6.1 s with the 4B model and 1.9 s with the 0.6B. So the PRD pool sizes with the 4B break the 5 second target. Pool sizes, page length and re-ranker are compared in M7 before any default changes.
3. The Space is created with its GPU in the same call. Reason: a Docker Space on free hardware was refused (HTTP 402) without a PRO account.
4. The full index is rebuilt on the GPU with an empty embedding cache. Reason: the first 3,814 vectors came from the laptop in another number format; one index should come from one server.
5. Tool and accessory items with a name of several words become registry products when their table row has an article number. Reason: found in review, 37 such rows had numbers that no question could reach through the number index.

## Eval scoring and batch behaviour (4 Dec, 16:55)

1. A question that fails counts as wrong in every score and stays in the totals. Reason: dropping failed rows would make the numbers look better than they are.
2. The judge schema asks for the reason first, then the yes or no. Reason: measured, the gateway does not keep the order of JSON fields; with the yes or no first, 3 of 16 verdicts ended as invalid JSON.
3. A `Source of truth` the parser cannot read is counted as "not parsed" and listed. It is never a match. All 10 training rows parse.
4. The batch runner answers failed rows again on resume, and treats an edited question as new. Reason: PRD section 10 says a stored result is skipped; an error is not a result.
5. A test-set run prints numbers and pass or fail marks only. Reason: PRD rule 6; question text in a terminal would reach people and agents who tune the system.

## Search and eval (4 Dec, 16:33)

1. The unique pages of all pools go to the re-ranker in one request; each pool is then ranked by its own pages' scores. Reason: the re-ranker scores each question and page pair on its own, so the result equals separate calls (PRD 9.3) and costs one round trip.
2. The code adds the handoff pointer after a refusal; the model only picks which entry applies. Reason: measured, Apertus picked the right entry but left the sentence out in about half the replies. Pointer text and its translations live in `config/handoffs.yaml`.
3. Every answer records the pages given to Apertus (`retrieved`). The eval reports a "retrieval hit" beside the source match. Reason: it shows whether a wrong answer is a search miss or an answering miss.
4. `sfs ask` has `--flags`, `--json` and `--trace`. Reason: M4 and M7 need to see which pages reached the context.

## Machine limits (4 Dec, 16:30)

1. Until the GPU server exists, the model server runs on the laptop with the small re-ranker only. Reason: the index build and M3 and M4 must not wait for the token. Local runs pass `--flags reranker=Qwen/Qwen3-Reranker-0.6B`.
2. Table parsing uses 2 workers at most and stops starting files below 1.5 GB free disk (`ingest.tables_workers`, `ingest.min_free_disk_mb`). Reason: each worker holds about 2.5 GB, and swap filled the disk to 0.7 GB free.
3. The dataset zip was deleted after unpacking (sha256 `9cbd9344…e733` recorded in the session log). Reason: 1 GB of disk; the README link gives it back.
4. Page images are JPEG quality 80, about 115 KB each, about 0.6 GB for all kept pages.

## Answering and checking (4 Dec, 16:12)

1. A number that already appears in the question is exempt from the number check. Reason: the model repeats the question there, it does not invent a value. PRD 9.5 would otherwise flag "100 Stück" in a price refusal.
2. A document date keeps only the precision the source shows (`2025`, `2025-04` or `2025-04-14`), and each part must be found in the file name or the text. Otherwise it is null. Reason: PRD 7.3 says never guess a date; filling in a day or month would be a guess.
3. Citations are allowed on every status. Reason: a refusal may still cite the page for a fact it gives, such as an article number next to "no price in the documents".
4. `vision_at_answer` and `use_image_vectors` fail with a message naming M9 when switched on. Reason: both are P2 and PRD rule 5 forbids silent stubs.

## Index and registry (4 Dec, 16:10)

1. Article numbers are read from product sheets and from catalogues (`registry.article_number_doc_types`). Reason: the catalogues list numbers for the whole range, and accessories have no product sheet. The rule is the PRD's: a row with a product code and a 6 to 8 digit number.
2. A size written before the generation letter resolves to the newer product: `FI-R-20×70n` is `FI-R-20n`, length 70. Reason: found in review; the first version dropped `×70n` and matched the old product.
3. Three modules are added to the PRD file list: `store.py` (index schema and reader), `model_client.py` (client for the model server), `batch.py` (batch runner). Reason: indexing and search share the first two, and the batch runner needs tests of its own.
4. Each step caches by hash under `data/work/`: parse by file, vision by image, labels by file, embeddings by text. Reason: PRD section 7 asks for resumable steps; a label change must not re-embed 5,000 pages.
5. The model server accepts its token in `X-Model-Server-Token` as well as `Authorization`. Reason: a private Hugging Face Space needs `Authorization` for Hugging Face's own check. On-premise use is unchanged.

## Gateway facts, measured (4 Dec, 16:05)

1. JSON schema output works and is enforced. `llm.json_mode: json_schema`. Reason: `sfs smoke` on both models; the two fallback modes also work.
2. Images work. A rendered 3x3 number table came back 9 of 9. So M6 uses Apertus vision, not OCR.
3. `llm.max_parallel_calls: 8`. Reason: bursts of 8 and 16 calls gave no HTTP 429 and no rate-limit headers. Long vision calls are untested, so watch the first big run.
4. No free `float` fields in JSON schemas. Reason: one float ran on until `max_tokens` in schema mode.
5. Text call latency is about 0.5 seconds, a JSON answer about 2 seconds.

## Models and hosting (4 Dec, 16:00)

1. `LLM_NAME=apertus-v1-5-70b`, the non-thinking id. Reason: PRD 9.4 says thinking mode off. The gateway lists four ids; all take images, all have a 262,144 token context, all run in Switzerland.
2. Helper models run on a rented Hugging Face GPU from the start (A10G, 24 GB, about 1 USD per hour). Reason: the team chose this on 4 Dec, and response time is scored.
3. The model server can load several re-rankers at once (`RERANK_MODEL` as a comma list, optional `model` field in `/rerank`). Reason: the 4B versus 0.6B comparison in PRD section 11 then needs no redeploy. With one name the server behaves exactly as PRD section 8 says.
4. `openpyxl` is used directly for the batch runner's XLSX files. Reason: the PRD requires XLSX output. The package is MIT and Docling already installs it.
5. The report must list the models used for development: Claude Fable 5.2 (orchestration), Claude Opus (code), Claude Sonnet (tool install). Reason: hackathon rule 6. Leaving it out makes the entry ineligible.

## Scope and team split (4 Dec, 15:55)

1. This session builds M0 to M7. Teammates own M8 (UI and API), the technical report, the pitch deck and the video. Reason: the team's choice on 4 Dec. Changed at 22:56: the HTTP API is built here, see "UI phase".
2. `sfs serve` fails with a clear message until the teammates build it. Reason: PRD rule 5, no stubs. Changed at 22:56: `sfs serve` is built here.
3. A sixth command, `sfs smoke`, runs the M0 gateway check. Reason: M0 asks for a script, and a judge can use it to test their own endpoint.
4. Coding goes to Opus subagents with separate file lists. The orchestrator reviews, runs each milestone check on real data and the real endpoint, then commits. Reason: the owner asked for this, and parallel coders must not edit the same file.

## Data and secrets (4 Dec, 15:50)

1. The dataset is downloaded from the README link into `data/raw/`. Git ignores all of `data/`. Reason: PRD rule 1.
2. Git also ignores `*.npy`, `*.db` and `answers*` files in the repo root. Reason: an index or a batch result dropped in the wrong folder must not reach a commit.
3. The gateway key lives only in `.env` (mode 600, ignored by git). `.env.example` is committed without values.
4. Nobody opens the 5 test questions during the build, people or agents. Only `sfs eval --set test` reads them. Reason: PRD rule 6.

## Repo and git (4 Dec, 15:45)

1. The first commit on `main` is the template, copied unchanged (template commit `efeb1ca`). Reason: the submission must keep the template layout.
2. All work lands on branch `build`. `main` stays the untouched template until the team says merge. Reason: the diff between `main` and `build` is exactly what we built.
3. `PRD.md`, `decisions.md` and `flow.md` live in `docs/`. Reason: the template asks for documents and diagrams in `docs/`, and the repo root stays as the template defines it.
4. One commit per finished unit of work, after its check has run for real.

**Next:** keep the laptop awake and on power; restart the Space when the coupon is there and tell me.
