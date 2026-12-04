"""Manual end-to-end check of a running model server, with real model output.

Usage:
    MODEL_SERVER_TOKEN=... python src/model_server/check_server.py --url http://127.0.0.1:7860

For a private Hugging Face Space, also export a Hugging Face token (default variable HF_TOKEN).
The script then sends ``Authorization: Bearer <HF token>`` for the Hugging Face edge and the
model server token in ``X-Model-Server-Token``. Neither token is ever printed.

The passages below are generic technical text written for this check; they are not SFS documents.
Exit code 0 means every check passed.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import random
import statistics
import sys
import time
import urllib.error
import urllib.request
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

GERMAN_QUESTION = (
    "Welchen Bohrlochdurchmesser brauche ich für den Hülsenbefestiger, mit dem Wärmedämmung und "
    "Dachbahnen auf einem Flachdach aus Beton befestigt werden?"
)

# Index 0 is the passage that answers the German question.
PASSAGES = [
    "Sleeve fastener for concrete roof decks. The fastener fixes thermal insulation boards and "
    "waterproofing membranes on flat roofs with a concrete deck. It consists of a plastic sleeve "
    "with an integrated stress plate and a carbon steel screw. Pre-drill a hole with a diameter of "
    "6 mm and a minimum depth of 40 mm into the concrete, insert the sleeve through the insulation "
    "and drive the screw with a cordless screwdriver until the plate sits flush on the membrane.",
    "Membrane fastener for steel decks. A self-drilling screw with a 40 mm round stress plate "
    "fastens single-ply roofing membranes to trapezoidal steel decks with a sheet thickness of "
    "0.75 to 1.25 mm. No pre-drilling is required; the drill point penetrates the steel sheet "
    "directly. Place the fasteners in the overlap of the membrane at the spacing given by the "
    "wind load calculation.",
    "Self-drilling screw for sandwich panels. The screw attaches wall and roof sandwich panels to "
    "steel purlins up to 12 mm thick. A sealing washer made of EPDM bonded to a stainless steel "
    "washer keeps the joint watertight. The support thread under the head holds the outer sheet "
    "and prevents the panel from being compressed.",
    "Setting tool for roofing screws. The stand-up tool lets the installer drive fasteners while "
    "standing. It holds a cordless screwdriver, guides the screw vertically and has an adjustable "
    "depth stop. Recommended speed is 1,800 to 2,500 rpm. Replace the bit holder after about "
    "5,000 fastenings.",
    "Blind rivets for facade substructures. Stainless steel blind rivets connect aluminium "
    "profiles in ventilated facades. Drill a hole of 5.1 mm through both parts and set the rivet "
    "with a riveting tool. The clamping range depends on the rivet length and is printed on the "
    "label.",
    "Timber construction screws. Partially threaded screws with a countersunk head join rafters "
    "and purlins in timber roof structures. They are driven without pre-drilling in softwood. "
    "The minimum edge distance is five times the nominal diameter.",
    "Corrosion protection of coated fasteners. Carbon steel fasteners are tested in a salt spray "
    "chamber. A coating that withstands 1,000 hours without red rust meets the requirements for "
    "flat roof applications in normal atmospheres. Stainless steel is required in coastal areas.",
    "Packaging and storage. Fasteners are supplied in cardboard boxes of 500 pieces with a label "
    "showing article number, length and coating. Store the boxes in a dry place and protect them "
    "from direct sunlight.",
]

IMAGE_TEXT = "a large red circle on a plain white background"
UNRELATED_TEXT = "a spreadsheet of quarterly tax figures for an accounting firm"

FILLER_SENTENCES = [
    "The fastener is made of hardened carbon steel with a corrosion resistant coating.",
    "Installation instructions specify the drill diameter, the embedment depth and the torque.",
    "Characteristic pull-out values were determined in tests on concrete, timber and steel.",
    "The stress plate distributes the load and prevents the membrane from tearing in strong wind.",
    "Use a screwdriver with a depth stop so that the plate is not over-tightened.",
    "The table lists the available lengths from 50 mm to 400 mm in steps of 20 mm.",
    "Edge distances and spacing depend on the wind zone and the height of the building.",
    "Stainless steel versions are recommended in coastal areas and swimming pools.",
    "Each box carries a label with the article number, the length and the quantity.",
    "The technical approval covers use in insulated flat roofs with bituminous membranes.",
    "The sleeve is made of polyamide and remains elastic at low temperatures.",
    "Pre-drilling is not required in steel sheets up to a thickness of 1.25 mm.",
]


def long_text(words: int, seed: int) -> str:
    """Generic technical text of about ``words`` words."""
    rng = random.Random(seed)
    parts: list[str] = []
    count = 0
    while count < words:
        sentence = f"Section {seed}.{len(parts) + 1}: " + rng.choice(FILLER_SENTENCES)
        parts.append(sentence)
        count += len(sentence.split())
    return " ".join(parts)


def red_circle_png() -> str:
    image = Image.new("RGB", (384, 384), "white")
    ImageDraw.Draw(image).ellipse((64, 64, 320, 320), fill=(220, 20, 20))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode()


class Client:
    def __init__(self, url: str, token: str, hf_token: str | None) -> None:
        self.url = url.rstrip("/")
        self.token = token
        self.hf_token = hf_token

    def headers(self, token: str | None) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.hf_token:
            headers["Authorization"] = f"Bearer {self.hf_token}"
            if token is not None:
                headers["X-Model-Server-Token"] = token
        elif token is not None:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def call(self, method: str, path: str, body: Any = None, token: str | None = "default") -> tuple[int, Any, float]:
        """Return (status, parsed JSON or text, seconds)."""
        use_token = self.token if token == "default" else token
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(self.url + path, data=data, method=method, headers=self.headers(use_token))
        started = time.perf_counter()
        try:
            with urllib.request.urlopen(request, timeout=900) as response:
                raw = response.read()
                status = response.status
        except urllib.error.HTTPError as err:
            raw = err.read()
            status = err.code
        elapsed = time.perf_counter() - started
        try:
            parsed: Any = json.loads(raw)
        except ValueError:
            parsed = raw.decode("utf-8", "replace")[:300]
        return status, parsed, elapsed

    def ok(self, method: str, path: str, body: Any = None) -> tuple[Any, float]:
        status, parsed, elapsed = self.call(method, path, body)
        if status != 200:
            raise RuntimeError(f"{method} {path} returned {status}: {parsed}")
        return parsed, elapsed


class Report:
    def __init__(self) -> None:
        self.failures = 0

    def check(self, condition: bool, message: str) -> None:
        print(("PASS " if condition else "FAIL ") + message)
        if not condition:
            self.failures += 1


def embed(client: Client, texts: list[str], kind: str) -> tuple[np.ndarray, float]:
    body, elapsed = client.ok("POST", "/embed", {"texts": texts, "kind": kind})
    return np.array(body["vectors"], dtype=np.float32), elapsed


def rerank(client: Client, query: str, documents: list[str], model: str | None) -> tuple[list[float], float]:
    payload: dict[str, Any] = {"query": query, "documents": documents}
    if model:
        payload["model"] = model
    body, elapsed = client.ok("POST", "/rerank", payload)
    if model and body["model"] != model:
        raise RuntimeError(f"asked for re-ranker {model} but the server used {body['model']}")
    return list(body["scores"]), elapsed


def check_vectors(report: Report, vectors: np.ndarray, label: str) -> None:
    norms = np.linalg.norm(vectors, axis=1)
    report.check(
        vectors.ndim == 2 and vectors.shape[1] == 768 and vectors.dtype == np.float32 and bool(np.all(np.isfinite(vectors))),
        f"{label}: shape {vectors.shape}, finite float values",
    )
    report.check(bool(np.allclose(norms, 1.0, atol=1e-3)), f"{label}: unit length (norms {norms.min():.5f}..{norms.max():.5f})")


def print_ranking(title: str, scores: list[float]) -> None:
    print(f"  {title}:")
    for rank, index in enumerate(np.argsort(scores)[::-1], start=1):
        print(f"    {rank}. passage {index} score {scores[index]:.4f}  {PASSAGES[index][:60]}...")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://127.0.0.1:7860", help="Base URL of the model server")
    parser.add_argument(
        "--hf-token-env",
        default="HF_TOKEN",
        help="Environment variable with a Hugging Face token for a private Space (default HF_TOKEN)",
    )
    parser.add_argument("--rerank-model", help="Only check this re-ranker (default: every loaded re-ranker)")
    parser.add_argument("--expect-embed-model", default="google/embeddinggemma-2",
                        help="Embedding model name /health must report")
    parser.add_argument("--expect-rerank-models", default="",
                        help="Comma-separated re-ranker names /health must report, in order (default: not checked)")
    args = parser.parse_args()

    token = os.environ.get("MODEL_SERVER_TOKEN", "").strip()
    if not token:
        print("MODEL_SERVER_TOKEN is not set.", file=sys.stderr)
        return 2
    hf_token = os.environ.get(args.hf_token_env, "").strip() or None
    client = Client(args.url, token, hf_token)
    report = Report()
    print(f"Server {client.url}; auth via {'X-Model-Server-Token + HF bearer' if hf_token else 'Authorization bearer'}")

    # --- health and auth ---------------------------------------------------------------------
    health, elapsed = client.ok("GET", "/health")
    print(f"  /health in {elapsed * 1000:.0f} ms: device={health['device']}, embed={health['embed_model']}, "
          f"rerank={health['rerank_models']}")
    print(f"  versions: {health['versions']}")
    report.check(health["embed_model"]["name"] == args.expect_embed_model,
                 f"/health embed model is {health['embed_model']['name']} (expected {args.expect_embed_model})")
    expected_rerankers = [n.strip() for n in args.expect_rerank_models.split(",") if n.strip()]
    loaded_rerankers = [m["name"] for m in health["rerank_models"]]
    if expected_rerankers:
        report.check(loaded_rerankers == expected_rerankers,
                     f"/health re-rankers are {loaded_rerankers} (expected {expected_rerankers})")
    report.check(health["embed_model"]["image_input"] is True, "/health reports the image encoder as loaded")
    status, _, _ = client.call("GET", "/health", token="wrong-token")
    report.check(status == 401, f"wrong token gives 401 (got {status})")
    status, _, _ = client.call("GET", "/health", token=None)
    report.check(status == 401, f"missing token gives 401 (got {status})")

    # --- German question vs English passages: embeddings ----------------------------------------
    query_vec, _ = embed(client, [GERMAN_QUESTION], "query")
    passage_vecs, _ = embed(client, PASSAGES, "document")
    check_vectors(report, query_vec, "query vector")
    check_vectors(report, passage_vecs, "passage vectors")
    cosine = (passage_vecs @ query_vec[0]).tolist()
    print_ranking("embedding cosine, German question vs English passages", cosine)
    report.check(int(np.argmax(cosine)) == 0, "embeddings rank the matching English passage first")

    # --- image path ------------------------------------------------------------------------------
    body, elapsed = client.ok("POST", "/embed", {"images": [red_circle_png()]})
    image_vec = np.array(body["vectors"], dtype=np.float32)
    check_vectors(report, image_vec, f"image vector ({elapsed * 1000:.0f} ms)")
    text_vecs, _ = embed(client, [IMAGE_TEXT, UNRELATED_TEXT], "query")
    related, unrelated = (text_vecs @ image_vec[0]).tolist()
    print(f"  image vs '{IMAGE_TEXT}': {related:.4f}; vs '{UNRELATED_TEXT}': {unrelated:.4f}")
    report.check(related > unrelated, "describing text scores higher against the image than unrelated text")

    # --- re-rankers ----------------------------------------------------------------------------
    rerankers = [args.rerank_model] if args.rerank_model else loaded_rerankers
    rng = random.Random(7)
    for model in rerankers:
        print(f"Re-ranker {model}")
        scores, _ = rerank(client, GERMAN_QUESTION, PASSAGES, model)
        print_ranking("re-rank P(yes), German question vs English passages", scores)
        report.check(int(np.argmax(scores)) == 0, f"{model}: re-ranker ranks the matching English passage first")
        report.check(all(0.0 <= s <= 1.0 for s in scores), f"{model}: scores are probabilities")
        permutation = list(range(len(PASSAGES)))
        rng.shuffle(permutation)
        shuffled, _ = rerank(client, GERMAN_QUESTION, [PASSAGES[i] for i in permutation], model)
        max_diff = max(abs(shuffled[pos] - scores[i]) for pos, i in enumerate(permutation))
        report.check(max_diff < 0.02, f"{model}: shuffled documents get the same scores in their new order "
                                      f"(max difference {max_diff:.5f}, permutation {permutation})")

    # --- timings -------------------------------------------------------------------------------
    print("Timings (wall clock, including HTTP)")
    one_query = [embed(client, [GERMAN_QUESTION], "query")[1] for _ in range(3)]
    print(f"  embed 1 query: median {statistics.median(one_query) * 1000:.0f} ms (runs: "
          + ", ".join(f"{t * 1000:.0f}" for t in one_query) + ")")
    docs_400 = [long_text(400, seed) for seed in range(32)]
    vectors, elapsed = embed(client, docs_400, "document")
    check_vectors(report, vectors, "32 long document vectors")
    words = statistics.mean(len(d.split()) for d in docs_400)
    print(f"  embed 32 documents of ~{words:.0f} words: {elapsed:.2f} s")
    docs_700 = [long_text(700, 100 + seed) for seed in range(30)]
    words = statistics.mean(len(d.split()) for d in docs_700)
    for model in rerankers:
        scores, elapsed = rerank(client, GERMAN_QUESTION, docs_700, model)
        report.check(len(scores) == 30, f"{model}: 30 scores returned")
        print(f"  re-rank 30 documents of ~{words:.0f} words with {model}: {elapsed:.2f} s")

    print("ALL CHECKS PASSED" if report.failures == 0 else f"{report.failures} CHECK(S) FAILED")
    return 0 if report.failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
