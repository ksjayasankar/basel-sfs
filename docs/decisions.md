# Decisions

**Next action:** run `uv run sfs smoke` to see the gateway check pass. About 15 seconds.

**State:** step 2 of 6 done (M0 passed, product code rules done). Step 3 running: parsing, labels, registry, index. Answering and eval code are being written at the same time. About 2 hours until the first real answer. Steps: 1 scaffold, 2 foundation, 3 parsing and index, 4 answering, 5 eval and batch, 6 vision pages and flag comparisons.

Each line is one decision and its reason. Newest group first. Five lines per group at most.

## Answering and checking (4 Dec, 17:15)

1. A number that already appears in the question is exempt from the number check. Reason: the model repeats the question there, it does not invent a value. PRD 9.5 would otherwise flag "100 Stück" in a price refusal.
2. A document date keeps only the precision the source shows (`2025`, `2025-04` or `2025-04-14`), and each part must be found in the file name or the text. Otherwise it is null. Reason: PRD 7.3 says never guess a date; filling in a day or month would be a guess.
3. Citations are allowed on every status. Reason: a refusal may still cite the page for a fact it gives, such as an article number next to "no price in the documents".
4. `vision_at_answer` and `use_image_vectors` fail with a message naming M9 when switched on. Reason: both are P2 and PRD rule 5 forbids silent stubs.

## Index and registry (4 Dec, 17:10)

1. Article numbers are read from product sheets and from catalogues (`registry.article_number_doc_types`). Reason: the catalogues list numbers for the whole range, and accessories have no product sheet. The rule is the PRD's: a row with a product code and a 6 to 8 digit number.
2. A size written before the generation letter resolves to the newer product: `FI-R-20×70n` is `FI-R-20n`, length 70. Reason: found in review; the first version dropped `×70n` and matched the old product.
3. Three modules are added to the PRD file list: `store.py` (index schema and reader), `model_client.py` (client for the model server), `batch.py` (batch runner). Reason: indexing and search share the first two, and the batch runner needs tests of its own.
4. Each step caches by hash under `data/work/`: parse by file, vision by image, labels by file, embeddings by text. Reason: PRD section 7 asks for resumable steps; a label change must not re-embed 5,000 pages.
5. The model server accepts its token in `X-Model-Server-Token` as well as `Authorization`. Reason: a private Hugging Face Space needs `Authorization` for Hugging Face's own check. On-premise use is unchanged.

## Gateway facts, measured (4 Dec, 16:55)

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
