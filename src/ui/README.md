# SFS Product Knowledge Assistant – Chat UI

Static frontend (plain HTML/CSS/JS, no build step), laid out as a chatbot:
sidebar (new chat, recent chats, batch run, language, mode) · conversation · composer at the bottom.
Style and wording follow the SFS challenge deep dive (Hack Apertus Basel, 4 Dec 2026): white pages, bold black
headlines with an SFS-red subtitle, light-grey rounded cards, red circular icons, Helvetica/Arial (no web fonts).
Accent colour is a true red `#e2001a` for text, buttons, icons and highlights (white on it and it on white both
pass WCAG AA); dark mode uses `#ff4757` for red text. The logo in the deck is `#eb3c24`, which reads orange on
screen, so it is not used. "Needs clarification" and mock mode use gold (`#8a6d00` / dark `#e8c547`) so they
stay distinct from red "Not documented".

## Files

| File | What it is |
|---|---|
| `index.html` | The whole app: chat + batch run. `index.html#batch` opens the batch run, `index.html?q=...` sends a question on arrival. |
| `app.js` | Chat, history, sources, language switch, batch run, 3D welcome wiring |
| `scene3d.js` | three.js model of the building, flat roof and roof fastener |
| `styles.css` | All styles (light + dark, mobile drawer) |
| `i18n.js` | UI text DE / EN / FR / IT, including the questions the 3D parts prefill |
| `mock.js` | Canned answers for mock mode (source names marked `[mock]`) |
| `config.js` | `apiBase` (empty = mock mode) and request timeout |

## Welcome screen (empty chat)

A new chat opens on a 3D model. Scrolling the chat area moves the camera; the bar at the bottom
(Building · Flat roof · Fastener) jumps to each stage.

1. **Building** – street view with the greeting ("Correct, cited and honest.").
2. **Flat roof** – "What holds a flat roof down": aerial view with seam fasteners. Pins are the quick actions:
   1 roof fastener (zoom in), 2 example questions, 3 batch run, 4 ask a question.
3. **Fastener** – a piece of roof lifts away and shows the build-up in section
   with plain labels for the layers the SFS deck names (membrane, insulation, steel deck).
   A switch picks one of the **three SFS systems**:
   - **isofast** – screw + metal stress plate
   - **isotak** – screw + plastic sleeve (default)
   - **isoweld** – plate under the membrane, induction-welded (red ring)

   In this view the picture pans (camera view offset) so the fastener and its question labels never sit under
   the caption or the step bar, at any window size; a layer name that would be covered is hidden instead.
   Scrolling further separates the parts. Tapping a part ("Ask →") puts a question about it into the composer;
   the screw question matches the chosen system.

Below the model: three promise cards (cited · "not documented" beats a guess · four languages) and example
questions. Examples from the SFS training set carry their ID (FS-003, FS-004, FS-017).
Once a question is sent, the model makes room for the conversation; "New chat" brings it back.
On phones the pins show numbers only and the caption lists the actions.
"Reduce motion" turns off easing and UI animations. Without WebGL the welcome falls back to text + examples.

**Offline / on-prem:** `scene3d.js` needs three.js r149. The app loads `vendor/three.min.js` first and falls back
to the jsDelivr CDN. To run without internet, put it there once:

```
mkdir -p src/ui/vendor && curl -o src/ui/vendor/three.min.js https://cdn.jsdelivr.net/npm/three@0.149.0/build/three.min.js
```

Nothing else is loaded from the internet (system fonts only).

## Run

Serve the folder (that is the tested path; double-clicking `index.html` should work too but hasn't been tested):

```
cd src/ui && python3 -m http.server 8765
```

Open `http://localhost:8765/`. With no backend configured it runs in **mock mode**.
To connect the backend, set `apiBase` in `config.js` or open:

```
http://localhost:8765/?api=http://localhost:8000
```

Optional: `&lang=de|en|fr|it` sets the UI language.

## Features

- Chat bubbles; each answer shows a status chip, response time, and "instant – no LLM call" when the backend skipped the LLM
- Status: green = answer found, amber = needs clarification, red = "Not documented"
- Citations `[n]` in the answer open and highlight the matching source card. The card shows the reference
  in the format SFS asked for – `Product Sheet BS-6,1 | EN | V3.01, p. 2 (Product Range)` – plus snippet and link
- Recent chats in the sidebar, kept in this browser only (`localStorage`, last 20); nothing is sent anywhere else
- DE / EN / FR / IT switch (UI text + `language` sent to the backend)
- **Batch run** for SFS's final test (questions only → run all → export with sources):
  paste questions or load `.jsonl` (uses `ID` + `Question`), `.csv` (column containing "question") or `.txt`;
  runs them in order; shows a summary (answered with source · needs clarification · not documented ·
  average response time); exports CSV / JSON with answer, status, sources (with page and section) and response time
- Prototype disclaimer under the composer; light + dark mode; sidebar becomes a drawer on small screens

## API contract (what the backend must return)

`POST {apiBase}/ask`

Request:
```json
{ "question": "Bis zu welcher Länge gibt es die BS-6,1?", "language": "de" }
```

Response:
```json
{
  "status": "answer",                // "answer" | "clarify" | "not_found"
  "answer": "Die BS-6,1 gibt es in Längen von 35 bis 300 mm [1].",
  "sources": [
    { "id": 1, "file": "Product Sheet BS-6,1 | EN | V3.01", "page": 2,
      "section": "Product Range",                       // optional, shown as "p. 2 (Product Range)"
      "snippet": "short quote from the chunk",          // optional
      "url": "/docs/BS-6.1_product_sheet.pdf#page=2" }  // optional
  ],
  "response_time_ms": 1240,          // optional, measured server-side
  "llm_used": true                   // optional, false for not-found / fixed replies
}
```

`[n]` markers in `answer` must match `sources[].id`.

### Minimal FastAPI stub (serves the UI and the endpoint)

```python
# src/server.py   —   uvicorn src.server:app --port 8000
import time
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

class Ask(BaseModel):
    question: str
    language: str = "de"

@app.post("/ask")
def ask(req: Ask):
    t0 = time.time()
    result = rag_answer(req.question, req.language)   # <- your pipeline, returns status/answer/sources/llm_used
    result["response_time_ms"] = int((time.time() - t0) * 1000)
    return result

app.mount("/", StaticFiles(directory="src/ui", html=True), name="ui")
```

When the UI is served by this stub, open `http://localhost:8000/?api=http://localhost:8000`
(or set `apiBase` in `config.js`).

## Debugging the 3D view

In the browser console, `sfsScene.snap()` jumps the camera to the current scroll position and draws one frame
(useful for screenshots when the tab is in the background). `sfsScene.setSystem("isofast" | "isotak" | "isoweld")`
switches the fastener without the UI.

## Data rule

The mock answers only use facts from the challenge deep dive and the practice-set examples in the brief;
no SFS documents, extracted text or embeddings live in this folder. Keep it that way: the brief says not to commit them.
