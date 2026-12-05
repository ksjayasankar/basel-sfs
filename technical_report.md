# Technical report — FixFinder (SFS Product Knowledge Assistant), Saarlanders

- **Challenge partner:** SFS
- **Challenge:** SFS Product Knowledge Assistant - Trusted answers from technical product documentation
- **Event:** On-site Basel
- **Team:** Saarlanders — Jayasankar KS, Jesmilan Jesu, Jagalaxmy Moorthy, Srivarshini Rajendran
- **Demo:** https://youtu.be/3Hn-5N8IpDs
- **Hosted demo:** https://jesmilan-sfs-demo.hf.space

## 1. Summary

SFS gave the teams 819 files of technical documentation on flat roof fastening products. Questions in German, English, French or Italian must be answered with the document and page the answer comes from, and the assistant must say so when the documents do not hold the answer.

FixFinder is a search pipeline with exactly one call to Apertus v1.5 70B [1] per question. The documents are prepared once: pages are parsed, Apertus labels each document and transcribes pages without a text layer, and a registry of products and article numbers is built next to a hybrid index. Per question, code finds product codes and article numbers, re-ranked search fills a context of 8 pages, and Apertus returns JSON with a status (answer, not documented, out of scope, question back), the answer and the pages used. Code then checks the reply: citations to pages outside the context are dropped, and numbers are checked against the cited pages.

Results: on the 10 training questions of SFS the status is right for 9, with 23 of 28 must-have facts; 80 of 80 table lookups are right; 107 of 120 rule-made probe questions pass on a held-out half. The 5 test questions, measured once after the freeze: status right 5 of 5, 10 of 15 must-have facts, expected source cited 0 of 3. On 30 questions written by teammates: status right 24 of 30, 56 of 81 facts. The median response time was 5.8 to 8.6 s and rose with the load on the Apertus endpoint; the goal of under 5 s is not met.

## 2. Architecture

![Architecture: indexing time and question time](docs/flow.svg)

**Indexing time** (once per document set; every step caches its results):

1. **Parse.** Docling [2] reads PDFs page by page; Word, Excel, PowerPoint and transcripts have their own readers. 5,837 pages are kept; 2,614 pages in other languages than German, English, French and Italian are dropped.
2. **Image pages.** 648 pages without a usable text layer go to Apertus as images.
3. **Labels.** One Apertus call per document: title, type, products, version, date, languages.
4. **Registry.** 463 products and 789 article numbers from file names, tables and labels. Where documents disagree, the product's own data sheet wins.
5. **Index.** 649 documents, 5,780 pages: vectors, BM25 and SQLite, 40 MB in all.

**Question time:**

1. **Read the question** (code): language, product codes in any spelling, article numbers, sizes.
2. **Hybrid search.** Three pools: pages of each named product, pages holding a named article number, and a broad pool of vector search and BM25 fused by reciprocal rank [4]. A glossary of 457 terms adds English search terms.
3. **Re-rank** each pool with Qwen3-Reranker-0.6B [3].
4. **Context** (code): the registry's page for a named number, the best page of each named product's data sheet, then the top pages of each pool, 8 pages by default. Table rows that hold a named article number or product code are put in front as an evidence block.
5. **One Apertus call** with an enforced JSON schema (section 3).
6. **Checks** (code): cited pages outside the context are dropped; an answer left without a valid citation is retried once, then replaced by a fixed refusal; numbers found on no cited page lower the confidence; refusals get a pointer to the web shop, the calculation service or technical support.

**Interfaces.** A command line (`sfs ask`; `sfs batch` for a list of questions in XLSX, CSV or JSONL), an HTTP API (`POST /ask`, and `POST /ask/stream`, which sends the draft answer while it is written and then the checked reply) and a React UI. Every source comes with document, page and the stored image of that page. Every default is one line in `config/settings.yaml`.

**Where it ran.** Apertus: the hosted endpoint of the event. Embedding and re-ranking: our own model server, on a rented GPU (A10G, 24 GB) or on the laptop itself. Everything else: a laptop with 16 GB of memory.

### Target architecture (mandatory)

**a) On-premise.** Tried: everything except Apertus itself on one laptop without a GPU, with no outside call but the Apertus endpoint. Not tried: Apertus on own hardware. Air-gapped (b) needs the same plus an offline installation; not tried. Sovereign Swiss cloud (c) is not claimed.

- **Run-time calls:** two addresses set in `.env`: an OpenAI-compatible chat endpoint for Apertus, and the model server. Nothing else; the UI loads no outside resource.
- **Laptop run** (Apple M2 Pro, 16 GB): the model server started from local model files with the model hub switched off and gave the same training scores as the GPU. The median answer took 15.0 s instead of 6.3 s (re-ranking 7.9 s against 1.3 s).
- **To move on-premise:** Apertus 70B on own GPUs behind an OpenAI-compatible API with JSON schema output; the model server as one container or one Python command (CUDA, Apple MPS and CPU are supported); index and page images on local disk. The three models have downloadable open weights (Apertus after an access request).
- **Not sovereign in our setup:** the rented GPU (a private Hugging Face Space) stood in for an on-premise server, and we did not verify where the event's endpoint runs inference.

| Dependency | Build time | Run time |
|---|---|---|
| Apertus endpoint | image pages, labels | one call per question |
| Model server (GPU or laptop) | embedding all pages | one embedding and one re-rank per question |
| Hugging Face Hub, PyPI, npm | model weights, packages | none |

## 3. Use of Apertus

- **Model:** Apertus v1.5 70B, non-thinking, on the hosted endpoint of the event.
- **How it is used:** inference only. One call per question; a second call only when an answer cites no page from the context, or when a reply is cut off at the token limit.
- **Also at build time and in evaluation:** transcribing image pages, labelling documents, and judging answers fact by fact. The judge is thus the model that writes the answers; no other judge was tested.

**Prompt.** The system prompt names no product. It holds a role line and nine rules: use only the given pages; say "not documented" and point to a contact when they lack the answer; say "out of scope"; ask back when product, substrate or thickness is missing; say so when a product is not documented for the use asked; copy numbers exactly; prefer the newest edition; cite only supporting pages; answer a comparison from what the pages state about each product. The user message holds the evidence block, the context pages as XML with short document ids, the answer language and the question.

**Output.** JSON with reasoning (at most 40 words: which document, page and row the answer rests on), status, answer, pages used and confidence. Reasoning is written first, so that the model locates the row before it writes the answer: on 14 fixed contexts with 12 runs each, correct replies rose from 84 to 101 of 168.

**Settings.** Temperature 0. The endpoint still does not repeat itself: with an identical request, about half of the answers come back word for word the same.

**Helper models.** EmbeddingGemma 2 embeds pages and questions; Qwen3-Reranker-0.6B scores pages against the question [3].

## 4. Evaluation

**Sets.**

- **Training:** 10 questions of SFS (6 expect a refusal or a question back) with 28 must-have facts, judged one by one.
- **Extra:** 10 questions of SFS with expert-reviewed answers; the judge says agrees, partly or disagrees.
- **Lookup:** 80 questions made from the registry (article number to product and back, four languages), exact match in code.
- **Probes:** questions made by rule from the index and scored in code. Two halves of 120 questions, in six families of 20: refusals, made-up product codes, vague questions, two facts in one question, answerable twins that catch over-caution, comparisons. The halves share no wording, product or value. The held-out half decides a change once, and only its totals are read.
- **Team set:** 30 questions written by teammates without sight of the pipeline's settings, run once after the freeze. The file is not in the repository.
- **Test:** the 5 test questions of SFS, never read by us, measured once after the freeze.

**Results** of the frozen version 1, model server on the A10G:

| Set | Result |
|---|---|
| Training | status 9 of 10; must-have facts 23 of 28; expected page cited 3 of 6 |
| Extra | 3 agree, 5 partly, 2 disagree |
| Lookup | 80 of 80; the registry's page cited 80 of 80 |
| Probes, development half | 107 of 120 (refusal 20, made-up code 20, vague 15, two facts 19, answerable 20, comparisons 13) |
| Probes, held-out half | 107 of 120 (refusal 20, made-up code 20, vague 12, two facts 20, answerable 20, comparisons 15) |
| Test, 5 questions | status 5 of 5; must-have facts 10 of 15; expected source cited 0 of 3 |
| Team set, 30 questions | status 24 of 30; must-have facts 56 of 81; expected document cited 14 of 20 |
| Response time, median | 5.8 s training, 6.0 s test, 8.6 s team set (embedding 0.4 s, re-ranking 1.3 s, Apertus call 4.1 to 6.9 s) |

**Version 2, the submitted one,** differs in one behaviour. For 144 product codes, a catalogue in the document set gives another article number than the product's own data sheet. Version 1 showed the model every such row: asked for the article number in 24 rule-made questions, it named only the data sheet's number in 10, both numbers in 12 and only the catalogue's in 2. Version 2 shows one row of such a document and marks it as another edition: 24 of 24 name only the data sheet's number. Held-out probes (107 of 120), lookup (80 of 80) and extra set (3, 5, 2) are unchanged. The change alters the request to Apertus for 2 of the 10 training questions, 2 of the 30 team questions and 2 of the 120 development probes; every other request is byte for byte the same. The test set was not run again: its numbers are version 1's.

**What was tried.** Each change was run against the default of the same hour:

| Change | Effect | Verdict |
|---|---|---|
| No re-ranker | must-have facts 23 to 18 | rejected |
| No BM25 | must-have facts 23 to 22, lookup 78 to 77 | within noise; BM25 kept |
| Re-ranker 0.6B on pages cut to 512 tokens, instead of 4B | same scores; median 12.8 s to 6.3 s | adopted |
| Overview page pinned first in the context | must-have facts 23 to 19 | rejected |
| Question translated for search | no gain | rejected |
| Evidence block after the context instead of before | probes 3 lower | rejected |
| Closing reminder of the rules in the prompt | probes 3 lower | rejected |
| Rule for comparisons in the prompt | held-out probes 104 to 107 (comparisons 12 to 15) | adopted |

**Noise.** The endpoint answers the same request differently at temperature 0: four runs of identical code in one morning gave 23, 23, 26 and 25 of 28 training facts, and two runs on 100 identical probes differed in 4 results. Totals of one run therefore say less than a comparison question by question; for version 2 we compared the requests themselves.

**Against overfitting.** A change must name a failure class, not a question, and nothing from a practice set enters prompt, code or settings. Each change is compared with the default of the same hour under a pass rule written before the run, and decided once on the held-out half. The 5 test questions decide nothing.

## 5. Data

- **What:** the SFS dataset of 819 files (PDF, Word, Excel, PowerPoint, video transcripts) from the event's download link; personal and commercial data were blacked out by SFS. 651 files were parsed, 167 skipped by folder rules, 1 was a duplicate. Plus the practice questions that came with the challenge; they are not kept in this repository (copy `practice_set/` from the event's template to run `sfs eval`).
- **Conditions:** use for Hack Apertus only; no documents, extracted text or embeddings in the repository; all copies deleted after the event.
- **How we keep to it:** git ignores the whole data folder (documents, text, page images, index, evaluation runs) and the file with the access keys. Page text leaves the laptop only to the Apertus endpoint and to our private model server. For the hosted demo the index (page text and vectors, no page images) is stored in a private repository at Hugging Face. After the event all copies are deleted and the rented GPUs are shut down.
- **Personal data, human subjects:** none.

## 6. Limitations

- **Response time:** the goal of under 5 s is not met. The time follows the load on the Apertus endpoint: its call took 4.1 s in the closing run, 5.8 s half an hour later and 10 to 12 s later that morning (then with two of our runs at once). With the model server on the laptop an answer takes about 15 s.
- **Test set:** a third of the must-have facts is missing (10 of 15), and the expected source was cited for none of the 3 questions that name one. We did not read the test questions, so the cause is unknown.
- **Vague questions:** the question back comes in 12 to 15 of 20 probes and in 1 of the 5 team questions that expect one. Otherwise the assistant answers for a product that search returned.
- **Tables:** where the source leaves a cell empty because the value of the row above applies, the answer is often wrong (3 of 6 such team questions were fully right). Causes found: columns merged in parsing, and a header shifted by one column. Not fixed.
- **Lists:** asked which products fit a use, the assistant names some and not all. None of 5 such team questions got the full list.
- **Image pages:** of ten table cells that Apertus transcribed from page images, 1 was right; prose is fine. Such pages are marked in the context.
- **Evaluation:** few questions of SFS (10, 10 and 5), the rest made by rule; Apertus judges its own answers; the probe measure checks status and citations, not the content of every answer. An independent review found the prompt fitted to training questions in two places; general replacements were measured and lost, so both places stand.
- **Operation:** on 5 December the endpoint refused calls for about two minutes, and the venue's network could not reach the rented GPU for about an hour (the model server on the laptop took over). The client retries; an outage of minutes fails the question.
- **Not tested:** the final list of questions of SFS, an on-premise or air-gapped installation, Apertus on own hardware, several users at once.

## 7. Setup and reproducibility

**Hardware.** A laptop with 16 GB of memory; optionally a GPU with 24 GB for the two helper models; access to an Apertus endpoint. Python 3.12 through `uv`.

**Setup,** everything on one machine, in two terminals. Checked on a fresh clone (Apple M2 Pro, 16 GB, no GPU):

```bash
uv sync --extra server && cp .env.example .env      # then fill in the four values in .env
uv run --env-file .env python -m model_server.app   # terminal 1: embedding model and re-ranker
uv run sfs ingest                                   # terminal 2, once: documents in data/raw/
uv run sfs ask "..."                                # one question
uv run sfs serve                                    # API and UI at http://127.0.0.1:8000/
uv run sfs batch questions.xlsx --out answers.xlsx  # a list of questions
uv run sfs eval --set train                         # also: extra, lookup, probes
uv run pytest -q                                    # unit tests, no services needed
```

On that clone the model server was ready in 20 s and the first cited answer came in 14.4 s. With a GPU for the helper models an answer takes about 6 s. `scripts/run_local.sh` runs these steps in one command, and `uv run sfs doctor` checks the setup and names what is missing. `README.md` has the details.

**Hosted demo.** For the evaluation the same code runs on a rented GPU at https://jesmilan-sfs-demo.hf.space (one container with assistant, UI and helper models, without page images; `docs/hosting.md`). It is deleted after the event.

**Build time.** Parsing the 819 files: 11 minutes on the laptop. Embedding all pages: about 4 minutes on the A10G.

**Seeds and runs.** Lookup seeds 1 to 3; probe seed 20261205; temperature 0 for answers and judge. Every evaluation run is saved with its configuration.

**Code.** Version 1 is the git tag `v1-frozen`; version 2 is the head of the repository. The setting `answer.evidence_conflict_rows: all` gives version 1's behaviour. 1,357 Python tests and 146 UI tests pass (one Python test needs the SFS dataset and is skipped without it).

**Disclosure.** Code and documents were written with AI coding assistants (Claude Fable 5.2 as orchestrator, Claude Opus as coders, Claude Sonnet for installing tools). They are not part of the running system, which calls only the models named in section 3. An early version of the browser UI (`src/ui/`) held canned demo answers as a frontend aid; they were used for no demo and no score, and the shipped UI (`src/ui-react/`) has no mock mode.

## License

Creative Commons Attribution 4.0 (CC-BY-4.0). All HackApertus projects are open-sourced.

## References

1. Swiss AI Initiative. Apertus v1.5 model family. huggingface.co/swiss-ai/Apertus-v1.5-70B
2. Docling, document conversion toolkit. github.com/docling-project/docling
3. `google/embeddinggemma-2` and `Qwen/Qwen3-Reranker-0.6B`, model cards on Hugging Face.
4. Cormack, Clarke, Büttcher. Reciprocal Rank Fusion outperforms Condorcet and individual rank learning methods. SIGIR 2009.
5. Project documents in `docs/`: architecture (`flow.md`), decisions (`decisions.md`), all runs (`state.md`).
