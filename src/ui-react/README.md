# SFS Product Knowledge Assistant: browser UI (React)

The team's chat UI, ported from plain HTML, CSS and JavaScript (`src/ui/`, kept unchanged) to React with TypeScript and Vite. It is a port, not a redesign: the same stylesheet, class names, texts, storage keys and addresses. `sfs serve` serves the built files in `dist/`.

## Use it

```
uv run sfs serve          # from the repository root; then open http://127.0.0.1:8000/
```

No Node.js is needed for this: `dist/` is in the repository.

## Change it

Node.js 22 and npm are needed. All commands run in this folder.

```
npm install               # once
npm run dev               # dev server with reload; needs `uv run sfs serve` running on port 8000
npm test                  # unit and component tests (Vitest, jsdom)
npm run typecheck         # TypeScript, strict
npm run build             # type check, then build into dist/
```

`npm run dev` prints its own address (usually `http://localhost:5173/`). Requests to `/ask`, `/page-image` and `/health` go on to the server on port 8000.

**After every change to `src/`: run `npm run build` and commit `dist/` together with the source.** The server serves `dist/`, not `src/`. The Python test `test_shipped_ui_is_complete` fails when `dist/` is missing a file its page names.

## What talks to what

- **API address:** the URL parameter `api` if present, else the page's own address. `sfs serve` adds `api` itself.
- **Chat request:** `POST {api}/ask/stream` with `{"question", "language"}` (`src/api/stream.ts`). The reply is NDJSON, one event per line: `stage` (`search`, `rank`, `write`, `check`), `delta` (the next piece of the draft answer), `reset` (the draft so far is void), then one `final` with exactly the `/ask` reply, or one `error` with `status` and `detail`. Unknown events and stage names are ignored. The timeout is silence: 60 seconds without a byte; a stream that keeps delivering is never cut.
- **Fallback:** when `/ask/stream` answers 404 or 405 (an older server), the chat asks `POST {api}/ask` and does not try the stream again in this page session. Any other failure is shown as an error, never retried through `/ask`.
- **Batch request:** `POST {api}/ask` with `{"question", "language"}`. Timeout 60 seconds.
- **The draft is not the answer:** it is the model's text before the server's checks; it is shown under a neutral "draft" chip without sources or citation buttons, never stored and never announced. The `final` reply replaces it and is the truth.
- **Reply:** `{status, answer, sources, response_time_ms, llm_used}` with `status` one of `answer`, `clarify`, `not_found`. The exact shape is in `src/api/types.ts`; the server side is `src/sfs_assistant/api.py`.
- **Anything else is an error:** an unknown status, a reply that is not JSON, a missing answer text, a source without a file name, a timeout, a network failure, an HTTP error. The chat then shows the error state. It never shows such a reply as an answer.
- **No mock mode.** There is no canned answer anywhere in this UI.

## Where things are

| Folder | Holds |
|---|---|
| `src/api/` | Types of the reply, the one `ask()` function, every failure as a typed error |
| `src/i18n/` | Texts in German, English, French, Italian (same keys as v1), provider and hook |
| `src/state/` | Chat history in `localStorage` |
| `src/lib/` | Pure helpers: time format, source label, product codes, question files, CSV and JSON export |
| `src/components/` | Sidebar, Topbar, Composer, Turn, Reply, AnswerText, SourceList, Welcome, Batch |
| `src/scene/` | The 3D welcome scene (three.js 0.149.0), moved unchanged from v1; see its own `README.md` |
| `src/examples.ts` | The example questions of the welcome screen (from the public training set) |
| `src/styles.css` | The v1 stylesheet, byte for byte, plus one marked block at the end (edge cases round 1) |

Logic that can be tested without a browser lives in `src/lib/` and `src/api/`, not in components.

## Kept the same as v1, on purpose

- `localStorage` keys `sfs.lang` and `sfs.chats` (same JSON shape, last 20 chats): a browser that used v1 keeps its chats.
- Addresses: `?api=`, `?lang=`, `?q=` (asks on arrival, then leaves the address), `#batch`.
- Batch export: same column names and keys, CSV with byte order mark and CRLF.
- The 3D scene: same geometry, colours and timings. Without WebGL the welcome screen falls back to text.

## Different from v1, on purpose

1. No mock mode (see above).
2. A reply that cannot be understood is an error, where v1 showed "answer found".
3. A failed request keeps its reason (timeout, network, HTTP status); the error line follows the UI language.
4. An open source card stays open when the language is switched.
5. Stored chats are checked when read; an unreadable entry is dropped instead of breaking the page.
6. three.js is part of the build; nothing is loaded from another site.
7. Every kind of failure has its own sentence in four languages (timeout with its seconds, server not reachable, service temporarily unavailable on HTTP 503, question rejected on 422, other HTTP error, unreadable reply, interrupted, stopped), with the technical reason in brackets; the "Error" chip and the question field's label are translated.
8. An error turn has a "Retry" button: the same question again in the same turn. It waits while another question runs.
9. A turn that was still waiting when the page was closed shows as the error "interrupted" after a reload, not as endless typing dots.
10. A reply whose answer text is empty (any status) is an unreadable reply, never a green chip with nothing under it.
11. A finished reply is announced to screen readers through one polite live region (`#announce`); the typing dots are not.
12. Copy falls back to the hidden-field method when the Clipboard API is missing (plain http from another machine), and says "Copy failed" if that fails too.
13. Batch run: "Stop" cancels the question in flight at once; the table and both exports then hold exactly the finished rows, and the progress says where the run stopped. The average time counts only rows with a reply; failed requests get their own summary card. Exports wait until the run is over. An empty or unreadable file gives a message.
14. Question files: byte order mark stripped; CSV read per RFC 4180 (quotes, separators and line breaks inside quotes) with the separator detected from the header line (comma, semicolon or tab); a line break inside a question becomes a space.
15. Long product-code-like tokens (over 32 characters) may wrap; long file names and addresses wrap in source cards and in the batch table.
16. When the browser's storage quota is exceeded, the oldest chats are left out of `sfs.chats` until the rest fits; without `localStorage` the chat works for the session.
17. An inline favicon, so the page requests no icon file.
18. Answers are streamed (see "What talks to what"): while waiting, the turn shows the current stage and the seconds since the question was sent; then the draft grows under a neutral chip; the final reply replaces it at once (no word-by-word reveal after a draft). The view follows the draft only while the user is at the bottom.
19. A reply to a clarifying question is sent together with the question it answers: when the last turn (error turns skipped) has the status `clarify`, the text sent is the run of `clarify` questions, oldest first, then the new input, joined by a line break (`src/lib/chain.ts`). The bubble shows what was typed, with the note "sent together with the previous question"; the turn stores the sent text as `sent`, so retry sends the same. The batch run never chains.

## Rules for the 3D stage

The scene writes position, the classes `on` and `flip`, `tabIndex` and `aria-hidden` on the pins and callouts in every frame. React must not own `className` or `style` of those elements; `Welcome.tsx` renders them once and changes the `hot` class with `classList`. The same holds for `data-stage`, the class `ready` and the progress bar.
