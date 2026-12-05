# Final test results — team Saarlanders (FixFinder)

`SFS_final_answers_Saarlanders.json` holds our assistant's answers to the 25 questions of the SFS final test
(`final_test/SFS_final_questions_25.xlsx` in the organisers' repository). `SFS_final_answers_Saarlanders.xlsx`
holds the same rows as a spreadsheet.

**How it was made.** One run on 5 December 2026 from 15:28:46 to 15:31:10, every question once, in the order of
the file, with no manual edit and no second attempt:

```bash
uv run python scripts/final_test.py SFS_final_questions_25.xlsx \
    --out results/SFS_final_answers_Saarlanders.json --team Saarlanders --repo https://github.com/ksjayasankar/basel-sfs
```

The runner calls the same function as `sfs batch` and the browser UI (`Pipeline.answer`): hybrid search, re-ranking,
one Apertus v1.5 70B call, checks in code. The file's header names the code version (git commit) and the start and
end of the run.

**Format.** The file follows the organisers' answer template (`team`, `repo`, `answers` with `id`, `answer`,
`sources` as document and page, `response_time_s`) and adds the fields their README asks for (`question`,
`started_at`, `answered_at`). The first version of this file (pushed 15:31) listed each source as one citation text.
At 15:37 it was written again from the same run with `scripts/final_test.py --from-run`, which asks no question:
answers, times and timestamps are the same, each source now also names the document's file name and the page as
separate values, and the header has `repo`.

**Fields of one answer**

| Field | Meaning |
|---|---|
| `id`, `language`, `question` | as in the organisers' file |
| `answer` | the assistant's reply, unedited |
| `sources` | one entry per cited page: `document` (file name in the SFS dataset), `page`, and `citation` (the text the assistant showed, e.g. `Product Sheet … \| EN \| V3.01, p. 2`) |
| `response_time_s` | seconds for that one call |
| `started_at` | local time with UTC offset just before the question was sent |
| `answered_at` | local time with UTC offset when the checked reply was complete |
| `status` | `answer`, `clarify` (a question back), `not_documented` (not in the documentation), `out_of_scope` or `error` |
| `confidence` | `high`, `medium` or `low`: the model's own rating, set to `low` by the checks in code when one of them objects |
| `error` | only if a question failed: what failed |

One warm-up call runs before the first question and is not counted in any response time.
