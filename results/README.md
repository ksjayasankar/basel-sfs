# Final test results — team Saarlanders (FixFinder)

`SFS_final_answers_Saarlanders.json` holds our assistant's answers to the 25 questions of the SFS final test
(`final_test/SFS_final_questions_25.xlsx` in the organisers' repository). `SFS_final_answers_Saarlanders.xlsx`
holds the same rows as a spreadsheet.

**How it was made.** One run, every question once, in the order of the file, with no manual edit and no second
attempt:

```bash
uv run python scripts/final_test.py SFS_final_questions_25.xlsx --out results/SFS_final_answers_Saarlanders.json --team Saarlanders
```

The runner calls the same function as `sfs batch` and the browser UI (`Pipeline.answer`): hybrid search, re-ranking,
one Apertus v1.5 70B call, checks in code. The file's header names the code version (git commit) and the start and
end of the run.

**Fields of one answer**

| Field | Meaning |
|---|---|
| `id`, `language`, `question` | as in the organisers' file |
| `answer` | the assistant's reply, unedited |
| `sources` | cited documents with language, version and page, e.g. `Product Sheet … \| EN \| V3.01, p. 2` |
| `status` | `answer`, `clarify` (a question back), `not_documented` (not in the documentation), `out_of_scope` or `error` |
| `confidence` | `high`, `medium` or `low`: the model's own rating, set to `low` by the checks in code when one of them objects |
| `started_at` | local time with UTC offset just before the question was sent |
| `answered_at` | local time with UTC offset when the checked reply was complete |
| `response_time_s` | seconds for that one call |
| `error` | only if a question failed: what failed |

One warm-up call runs before the first question and is not counted in any response time.
