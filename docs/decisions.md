# Decisions

**Next action:** run `git log --oneline build` to see what has landed.

**State:** step 2 of 6 running (foundation, model server, product code rules). About 40 minutes. Steps: 1 scaffold, 2 foundation, 3 parsing and index, 4 answering, 5 eval and batch, 6 vision pages and flag comparisons.

Each line is one decision and its reason. Newest group first. Five lines per group at most.

## Models and hosting (4 Dec, 16:00)

1. `LLM_NAME=apertus-v1-5-70b`, the non-thinking id. Reason: PRD 9.4 says thinking mode off. The gateway lists four ids; all take images, all have a 262,144 token context, all run in Switzerland.
2. Helper models run on a rented Hugging Face GPU from the start (A10G, 24 GB, about 1 USD per hour). Reason: the team chose this on 4 Dec, and response time is scored.
3. The model server can load several re-rankers at once (`RERANK_MODEL` as a comma list, optional `model` field in `/rerank`). Reason: the 4B versus 0.6B comparison in PRD section 11 then needs no redeploy. With one name the server behaves exactly as PRD section 8 says.
4. `openpyxl` is used directly for the batch runner's XLSX files. Reason: the PRD requires XLSX output. The package is MIT and Docling already installs it.
5. The report must list the models used for development: Claude Fable 5.2 (orchestration), Claude Opus (code), Claude Sonnet (tool install). Reason: hackathon rule 6. Leaving it out makes the entry ineligible.

## Scope and team split (4 Dec, 15:55)

1. This session builds M0 to M7. Teammates own M8 (UI and API), the technical report, the pitch deck and the video. Reason: the team's choice on 4 Dec.
2. `sfs serve` fails with a clear message until the teammates build it. Reason: PRD rule 5, no stubs.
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

**Next:** when step 2 lands, run `uv run sfs smoke` to see the gateway check yourself. About 1 minute.
