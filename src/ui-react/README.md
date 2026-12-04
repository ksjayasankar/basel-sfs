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
- **Request:** `POST {api}/ask` with `{"question", "language"}`. Timeout 60 seconds.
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
| `src/styles.css` | The v1 stylesheet, byte for byte |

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

## Rules for the 3D stage

The scene writes position, the classes `on` and `flip`, `tabIndex` and `aria-hidden` on the pins and callouts in every frame. React must not own `className` or `style` of those elements; `Welcome.tsx` renders them once and changes the `hot` class with `classList`. The same holds for `data-stage`, the class `ready` and the progress bar.
