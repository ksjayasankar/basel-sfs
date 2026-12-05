"""Command line interface: `uv run sfs ...` (PRD section 10).

`smoke` is the milestone M0 gateway check. The other commands belong to later milestones and fail
with a message that names the milestone until they are built (PRD hard rule 5).
"""

from __future__ import annotations

import io
import json
import logging
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Annotated, Any, Literal

import typer
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel

from sfs_assistant.config import ConfigError, JsonMode, Settings, load_settings
from sfs_assistant.llm import ApertusClient, GatewayError, InvalidJSONError, LLMResult, image_part, text_part

app = typer.Typer(help="SFS Product Knowledge Assistant.", no_args_is_help=True, add_completion=False)

SMOKE_FILE = "smoke.json"
JSON_MODES: tuple[JsonMode, ...] = ("json_schema", "json_object", "prompt")


@app.callback()
def main(verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Log at DEBUG level.")] = False) -> None:
    logging.basicConfig(level=logging.DEBUG if verbose else logging.WARNING, format="%(levelname)s %(name)s: %(message)s")


# --------------------------------------------------------------------------- later milestones


class EvalSet(str, Enum):
    train = "train"
    extra = "extra"
    test = "test"
    lookup = "lookup"  # made at run time from the index's article numbers (eval/lookup.py)
    probes = "probes"  # rule-made probe questions, development half (eval/probes.py)
    probes_held = "probes-held"  # the held-out half: totals only on the console


@app.command()
def ingest(
    raw: Annotated[Path | None, typer.Option("--raw", help="Raw data directory. Default: paths.raw in settings.yaml.")] = None,
    out: Annotated[Path | None, typer.Option("--out", help="Index directory. Default: paths.index in settings.yaml.")] = None,
    only: Annotated[
        list[str] | None, typer.Option("--only", help="Glob on the relative path; limits parse, vision and labels. Repeatable.")
    ] = None,
    force: Annotated[bool, typer.Option("--force", help="Ignore the parse, vision and label caches.")] = False,
    skip_parse: Annotated[
        bool, typer.Option("--skip-parse", help="Skip parse, vision and labels; index what their caches hold now.")
    ] = False,
) -> None:
    """Read, label and index every document (PRD section 7)."""
    # Imported here so that other commands do not pay for Docling and lingua at start-up.
    from sfs_assistant.ingest.build_index import IngestError, run_ingest
    from sfs_assistant.model_client import ModelServerError

    try:
        settings = load_settings()
        report = run_ingest(
            raw if raw is not None else settings.paths.raw,
            out if out is not None else settings.paths.index,
            settings,
            only=only or None,
            force=force,
            skip_parse=skip_parse,
            progress=typer.echo,
        )
    except (ConfigError, IngestError, ModelServerError, FileNotFoundError) as error:
        typer.echo(f"Ingest failed: {error}", err=True)
        raise typer.Exit(code=1) from None
    typer.echo("")
    for line in report.summary_lines():
        typer.echo(line)
    stopped = (report.step_details.get("parse") or {}).get("stopped_early")
    if stopped:
        typer.echo(
            f"\nIngest INCOMPLETE: parsing {stopped}. The index above misses documents. "
            "Free disk space, then run `uv run sfs ingest` again; it continues where it stopped.",
            err=True,
        )
        raise typer.Exit(code=3)


@app.command()
def doctor(
    offline: Annotated[bool, typer.Option("--offline", help="Skip the two network checks (Apertus, model server).")] = False,
) -> None:
    """Check that everything needed to answer a question is in place; one line per check."""
    from sfs_assistant.doctor import doctor as run_doctor

    code = run_doctor(offline, typer.echo)
    if code:
        raise typer.Exit(code=code)


@app.command()
def ask(
    question: Annotated[str, typer.Argument(help="The question, in DE, EN, FR or IT.")],
    flags: Annotated[str | None, typer.Option("--flags", help="Overrides, e.g. use_bm25=false,context_pages=6")] = None,
    json_out: Annotated[bool, typer.Option("--json", help="Print the full AnswerResult as JSON on stdout.")] = False,
    trace: Annotated[
        bool, typer.Option("--trace", help="Show the context pages and each pool's ranking (titles and pages only).")
    ] = False,
) -> None:
    """Answer one question with cited sources (PRD section 9). Exit code 0 for any status, 1 on an error."""
    from sfs_assistant.pipeline import format_result, format_trace

    try:
        settings = load_settings().with_overrides(flags)
    except ConfigError as error:
        typer.echo(f"Configuration error: {error}", err=True)
        raise typer.Exit(code=1) from None
    pipeline = _load_pipeline(settings)
    try:
        # Start-up (index, language detector, first service calls) is paid here, so the timings
        # printed below are those of a running assistant.
        started = time.perf_counter()
        pipeline.warm_up()
        typer.echo(f"Start-up: {time.perf_counter() - started:.2f} s", err=True)
        if trace:
            result, retrieval_trace = pipeline.answer_with_trace(question)
        else:
            result, retrieval_trace = pipeline.answer(question), None
    except Exception as error:  # noqa: BLE001 - any failure is one readable line and a non-zero exit
        typer.echo(f"Error: {type(error).__name__}: {error}", err=True)
        raise typer.Exit(code=1) from None
    if json_out:
        typer.echo(result.model_dump_json(indent=2))
        if retrieval_trace is not None:
            # stdout stays one JSON document; the trace goes to stderr.
            typer.echo(format_trace(retrieval_trace), err=True)
        return
    if retrieval_trace is not None:
        typer.echo(format_trace(retrieval_trace))
        typer.echo("")
    typer.echo(format_result(result))


def _load_pipeline(settings: Settings) -> Any:
    """Build the question pipeline (milestone M4). Imported here so batch and eval code loads without it."""
    try:
        from sfs_assistant.pipeline import Pipeline
    except ImportError as error:
        typer.echo(
            f"The question pipeline cannot be loaded: {error}. "
            "It is built in milestone M4 (src/sfs_assistant/pipeline.py).",
            err=True,
        )
        raise typer.Exit(code=2) from None
    try:
        return Pipeline(settings)
    except Exception as error:  # noqa: BLE001 - show any start-up failure as one readable line
        typer.echo(f"The question pipeline failed to start: {type(error).__name__}: {error}", err=True)
        raise typer.Exit(code=1) from None


@app.command()
def batch(
    file: Annotated[Path, typer.Argument(help="XLSX, CSV or JSONL file with a question column.")],
    out: Annotated[
        Path | None,
        typer.Option(
            "--out",
            help="Output file, .xlsx or .jsonl; the other format is written next to it. Default: <input>_answers.xlsx.",
        ),
    ] = None,
    force: Annotated[bool, typer.Option("--force", help="Answer again questions that already have a result.")] = False,
    flags: Annotated[str | None, typer.Option("--flags", help="Overrides, e.g. use_bm25=false,context_pages=6")] = None,
    question_column: Annotated[
        str | None, typer.Option("--question-column", help="Name of the question column, if it is not found by itself.")
    ] = None,
    id_column: Annotated[str | None, typer.Option("--id-column", help="Name of the ID column, if it is not found by itself.")] = None,
) -> None:
    """Answer every question in a file and record response times (PRD section 10)."""
    from sfs_assistant.batch import BatchInputError, default_output, output_paths, read_questions, run_batch

    try:
        settings = load_settings().with_overrides(flags)
    except ConfigError as error:
        typer.echo(f"Configuration error: {error}", err=True)
        raise typer.Exit(code=1) from None
    out_path = out if out is not None else default_output(file)
    try:
        # Check the input and the output name before the pipeline loads, so a bad file fails fast.
        read_questions(file, settings.batch, question_column=question_column, id_column=id_column)
        output_paths(out_path)
    except BatchInputError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from None

    pipeline = _load_pipeline(settings)
    try:
        run_batch(
            file,
            out_path,
            pipeline.answer,
            settings=settings.batch,
            percentile_q=settings.eval.time_percentile,
            force=force,
            warm_up=pipeline.warm_up,
            echo=typer.echo,
            question_column=question_column,
            id_column=id_column,
        )
    except BatchInputError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from None
    except KeyboardInterrupt:
        typer.echo("Stopped. Finished answers are saved; run the same command again to continue.", err=True)
        raise typer.Exit(code=130) from None


@app.command("eval")
def eval_command(
    set_: Annotated[
        EvalSet | None,
        typer.Option(
            "--set",
            help="Practice set to evaluate, or `lookup`: table lookup questions made from the index, or "
            "`probes` / `probes-held`: rule-made probe questions (development / held-out half).",
        ),
    ] = None,
    flags: Annotated[str | None, typer.Option("--flags", help="Overrides, e.g. use_bm25=false,context_pages=6")] = None,
    compare: Annotated[
        bool, typer.Option("--compare", help="Compare saved runs side by side: sfs eval --compare RUN [RUN ...]. No RUN: all.")
    ] = False,
    list_: Annotated[bool, typer.Option("--list", help="List the saved runs.")] = False,
    rescore: Annotated[
        str | None, typer.Option("--rescore", help="Score a saved run again from its answers and verdicts; no Apertus call.")
    ] = None,
    probe_family: Annotated[
        list[str] | None,
        typer.Option("--probe-family", help="Probe sets only: run just this family (repeatable). Default: all families."),
    ] = None,
    probe_seed: Annotated[
        int | None,
        typer.Option(
            "--probe-seed",
            help="Probe sets only: make the halves and the sample with this seed instead of the fixed one "
            "(a new slice of questions; saved in the run's sample).",
        ),
    ] = None,
    checks: Annotated[
        bool,
        typer.Option(
            "--checks", help="Run the nine code checks over saved runs (no model call): sfs eval --checks RUN [RUN ...]."
        ),
    ] = False,
    runs: Annotated[
        list[str] | None, typer.Argument(help="Runs for --compare or --checks: names, unique name prefixes or paths.")
    ] = None,
) -> None:
    """Evaluate on a practice set and save the run, or list and compare saved runs (PRD section 11)."""
    from sfs_assistant.eval.judge import Judge
    from sfs_assistant.eval.report import compare_runs, format_run_list, list_runs, resolve_run
    from sfs_assistant.eval.run_eval import RescoreError, check_file_names, load_eval_items, rescore_run, run_eval

    try:
        settings = load_settings()
    except ConfigError as error:
        typer.echo(f"Configuration error: {error}", err=True)
        raise typer.Exit(code=1) from None
    eval_root = settings.paths.eval

    if list_:
        typer.echo(format_run_list(list_runs(eval_root)))
        return
    if compare:
        try:
            paths = [resolve_run(name, eval_root) for name in runs] if runs else [run.path for run in list_runs(eval_root)]
        except ValueError as error:
            typer.echo(str(error), err=True)
            raise typer.Exit(code=1) from None
        if not paths:
            typer.echo("No saved eval runs to compare.")
            return
        typer.echo(compare_runs(paths))
        return
    if checks:
        from sfs_assistant.eval.invariants import main as run_checks

        if not runs:
            typer.echo("Give the runs to check: sfs eval --checks RUN [RUN ...].", err=True)
            raise typer.Exit(code=2)
        code = run_checks(list(runs))
        if code:
            raise typer.Exit(code=code)
        return
    if rescore is not None:
        from sfs_assistant.eval.run_eval import AnsweredQuestion
        from sfs_assistant.store import Index, IndexStoreError

        try:
            run_dir = resolve_run(rescore, eval_root)
            index = Index.open(settings.paths.index, settings)
            answers_path = run_dir / "answers.jsonl"
            answered = [
                AnsweredQuestion.model_validate_json(line)
                for line in (answers_path.read_text(encoding="utf-8").splitlines() if answers_path.is_file() else [])
                if line.strip()
            ]
            check_file_names(answered, {doc_id: doc.title for doc_id, doc in index.docs.items()})
            rescore_run(
                run_dir,
                settings=settings,
                file_names={doc_id: doc.file_name for doc_id, doc in index.docs.items()},
                echo=typer.echo,
            )
        except (ValueError, RescoreError, IndexStoreError, ConfigError) as error:
            typer.echo(str(error), err=True)
            raise typer.Exit(code=1) from None
        return
    if runs:
        typer.echo("Run names are only used with --compare or --checks.", err=True)
        raise typer.Exit(code=2)
    if probe_family and set_ not in (EvalSet.probes, EvalSet.probes_held):
        typer.echo("--probe-family is only used with --set probes or probes-held.", err=True)
        raise typer.Exit(code=2)
    if probe_seed is not None and set_ not in (EvalSet.probes, EvalSet.probes_held):
        typer.echo("--probe-seed is only used with --set probes or probes-held.", err=True)
        raise typer.Exit(code=2)
    if set_ is None:
        typer.echo(
            "Give --set train, extra, test, lookup, probes or probes-held; or --list; or --compare RUN [RUN ...].", err=True
        )
        raise typer.Exit(code=2)
    if set_ in (EvalSet.probes, EvalSet.probes_held):
        from sfs_assistant.eval.probes import SEED, ProbeBuildError, run_probes

        try:
            settings = settings.with_overrides(flags)
        except ConfigError as error:
            typer.echo(f"Configuration error: {error}", err=True)
            raise typer.Exit(code=1) from None
        pipeline = _load_pipeline(settings)
        try:
            pipeline.warm_up()  # also loads the index the questions are made from
            run_probes(
                half="held" if set_ is EvalSet.probes_held else "dev", index=pipeline.index,
                answer_fn=pipeline.answer, settings=settings, flags=flags, out_root=eval_root, echo=typer.echo,
                families=probe_family or None, seed=SEED if probe_seed is None else probe_seed,
            )  # fmt: skip
        except ProbeBuildError as error:
            typer.echo(str(error), err=True)
            raise typer.Exit(code=1) from None
        except KeyboardInterrupt:
            typer.echo("Stopped. Answers finished so far are in the run directory's answers.jsonl.", err=True)
            raise typer.Exit(code=130) from None
        except Exception as error:  # noqa: BLE001 - one readable line for a start-up failure
            typer.echo(f"Probe check failed: {type(error).__name__}: {error}", err=True)
            raise typer.Exit(code=1) from None
        return
    if set_ is EvalSet.lookup:
        from sfs_assistant.eval.lookup import run_lookup

        try:
            settings = settings.with_overrides(flags)
        except ConfigError as error:
            typer.echo(f"Configuration error: {error}", err=True)
            raise typer.Exit(code=1) from None
        pipeline = _load_pipeline(settings)
        try:
            pipeline.warm_up()  # also loads the index the questions are made from
            run_lookup(
                index=pipeline.index, answer_fn=pipeline.answer, settings=settings, flags=flags,
                out_root=eval_root, echo=typer.echo,
            )  # fmt: skip
        except KeyboardInterrupt:
            typer.echo("Stopped. Answers finished so far are in the run directory's answers.jsonl.", err=True)
            raise typer.Exit(code=130) from None
        except Exception as error:  # noqa: BLE001 - one readable line for a start-up failure
            typer.echo(f"Lookup check failed: {type(error).__name__}: {error}", err=True)
            raise typer.Exit(code=1) from None
        return

    try:
        settings = settings.with_overrides(flags)
        set_path = settings.eval.set_path(set_.value)
        if not set_path.is_file():
            raise ConfigError(f"The {set_.value} set file {set_path} does not exist (eval.set_files in settings.yaml).")
        client = ApertusClient(settings)
        judge = Judge(
            client,
            model=settings.judge_model(),
            temperature=settings.eval.judge_temperature,
            max_tokens=settings.eval.judge_max_tokens,
            workers=settings.eval.judge_workers,
            cache_path=eval_root / settings.eval.judge_cache_file,
        )
    except ConfigError as error:
        typer.echo(f"Configuration error: {error}", err=True)
        raise typer.Exit(code=1) from None
    items = load_eval_items(set_path)
    pipeline = _load_pipeline(settings)
    try:
        run_eval(
            set_name=set_.value,
            items=items,
            answer_fn=pipeline.answer,
            judge=judge,
            settings=settings,
            flags=flags,
            out_root=eval_root,
            set_path=set_path,
            warm_up=pipeline.warm_up,
            test_run=set_ is EvalSet.test,
            echo=typer.echo,
            # Read after the answers, when the pipeline has its index loaded.
            file_names=(lambda: {doc_id: doc.file_name for doc_id, doc in pipeline.index.docs.items()})
            if hasattr(type(pipeline), "index")
            else None,
        )
    except KeyboardInterrupt:
        typer.echo("Stopped. Answers finished so far are in the run directory's answers.jsonl.", err=True)
        raise typer.Exit(code=130) from None


@app.command()
def serve(
    host: Annotated[
        str | None, typer.Option("--host", help="Address to listen on. Default: serve.host in settings.yaml (127.0.0.1).")
    ] = None,
    port: Annotated[int | None, typer.Option("--port", help="Port. Default: serve.port in settings.yaml.")] = None,
    flags: Annotated[str | None, typer.Option("--flags", help="Overrides, e.g. use_bm25=false,context_pages=6")] = None,
) -> None:
    """Start the HTTP API and the browser UI: POST /ask, GET /page-image/{doc_id}/{page}, GET /health, GET /."""
    import uvicorn

    from sfs_assistant.api import create_app, ui_index

    try:
        settings = load_settings().with_overrides(flags)
    except ConfigError as error:
        typer.echo(f"Configuration error: {error}", err=True)
        raise typer.Exit(code=1) from None
    pipeline = _load_pipeline(settings)
    try:
        started = time.perf_counter()
        pipeline.warm_up()
        typer.echo(f"Start-up: {time.perf_counter() - started:.2f} s", err=True)
    except Exception as error:  # noqa: BLE001 - any failure is one readable line and a non-zero exit
        typer.echo(f"Error: {type(error).__name__}: {error}", err=True)
        raise typer.Exit(code=1) from None
    api_logger = logging.getLogger("sfs_assistant.api")
    if api_logger.getEffectiveLevel() > logging.INFO:
        api_logger.setLevel(logging.INFO)  # status, stage timings and response time of each request
    bind_host = host if host is not None else settings.serve.host
    bind_port = port if port is not None else settings.serve.port
    typer.echo(f"Serving on http://{bind_host}:{bind_port} (stop with Ctrl+C)", err=True)
    if ui_index(settings) is not None:
        browser_host = "127.0.0.1" if bind_host in {"0.0.0.0", "::"} else bind_host
        typer.echo(f"Browser UI: open http://{browser_host}:{bind_port}/", err=True)
    else:
        typer.echo(f"No UI folder found at {settings.serve.ui_dir} (no index.html): serving the API only.", err=True)
    # access_log off: uvicorn's access line holds the query string, which can carry a question (`/?q=`).
    # The API logs its own access line without it.
    uvicorn.run(create_app(pipeline, settings), host=bind_host, port=bind_port, log_level="info", access_log=False)


# --------------------------------------------------------------------------- smoke (M0)


class _CityFacts(BaseModel):
    """Small schema with field names the model cannot guess, so json_schema enforcement is visible.

    It uses the field kinds of the real schemas (text, integer, yes/no, closed choice, list). No free
    float: on 4 December 2026 the gateway's json_schema mode let a float run on until max_tokens.
    """

    city_name: str
    country_code: str
    is_capital: bool
    founded_year: int
    size_class: Literal["village", "town", "city"]
    official_languages: list[str]


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return ImageFont.load_default(size=size)


def _png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _random_word(rng: random.Random) -> str:
    # Alternating consonants and vowels: readable, but not a real word the model could guess.
    consonants = "BDFGKLMNPRSTVZ"
    vowels = "AEIOU"
    return "".join(rng.choice(consonants if i % 2 == 0 else vowels) for i in range(6))


def _number_word_image(number: str, word: str) -> bytes:
    image = Image.new("RGB", (900, 260), "white")
    draw = ImageDraw.Draw(image)
    draw.text((40, 40), f"Number: {number}", fill="black", font=_font(64))
    draw.text((40, 150), f"Word: {word}", fill="black", font=_font(64))
    return _png(image)


def _table_image(cells: list[list[int]]) -> bytes:
    cell_w, cell_h, margin = 180, 90, 30
    rows, cols = len(cells), len(cells[0])
    image = Image.new("RGB", (cols * cell_w + 2 * margin, rows * cell_h + 2 * margin), "white")
    draw = ImageDraw.Draw(image)
    font = _font(44)
    for r in range(rows + 1):
        y = margin + r * cell_h
        draw.line([(margin, y), (margin + cols * cell_w, y)], fill="black", width=3)
    for c in range(cols + 1):
        x = margin + c * cell_w
        draw.line([(x, margin), (x, margin + rows * cell_h)], fill="black", width=3)
    for r, row in enumerate(cells):
        for c, value in enumerate(row):
            draw.text((margin + c * cell_w + 45, margin + r * cell_h + 20), str(value), fill="black", font=font)
    return _png(image)


def _join_digit_groups(text: str) -> str:
    """Remove separators inside numbers (4'821'093, 4 821 093, 4.821.093) before matching."""
    return re.sub(r"(?<=\d)[\s'’.,](?=\d)", "", text)


def _call_record(result: LLMResult) -> dict[str, Any]:
    return {
        "ok": True,
        "latency_s": round(result.latency_s, 3),
        "prompt_tokens": result.prompt_tokens,
        "completion_tokens": result.completion_tokens,
        "attempts": result.attempts,
        "finish_reason": result.finish_reason,
        "model": result.model,
        "rate_limit_headers": result.rate_limit_headers,
    }


def _error_record(error: Exception, started: float) -> dict[str, Any]:
    return {
        "ok": False,
        "latency_s": round(time.perf_counter() - started, 3),
        "error_type": type(error).__name__,
        "status_code": getattr(error, "status_code", None),
        "error": str(error)[:500],
    }


def _smoke_text(client: ApertusClient, model: str, max_tokens: int) -> dict[str, Any]:
    messages = [{"role": "user", "content": "In one short sentence: what is the capital city of Switzerland?"}]
    started = time.perf_counter()
    try:
        result = client.chat(messages, max_tokens=max_tokens, model=model)
    except GatewayError as error:
        return _error_record(error, started)
    record = _call_record(result)
    record["ok"] = bool(result.text.strip())
    record["reply"] = result.text.strip()
    return record


def _smoke_json(client: ApertusClient, model: str, mode: JsonMode, max_tokens: int) -> dict[str, Any]:
    messages = [{"role": "user", "content": "Give basic facts about the city of Bern."}]
    started = time.perf_counter()
    try:
        parsed, result = client.chat_json(messages, schema=_CityFacts, max_tokens=max_tokens, model=model, json_mode=mode)
    except (GatewayError, InvalidJSONError) as error:
        record = _error_record(error, started)
        if isinstance(error, InvalidJSONError):
            record["attempts"] = error.result.attempts
            record["raw_text"] = error.raw_text[:500]
        return record
    record = _call_record(result)
    record["first_try"] = result.attempts == 1
    record["parsed"] = parsed.model_dump()
    return record


def _smoke_image(client: ApertusClient, model: str, rng: random.Random, max_tokens: int) -> dict[str, Any]:
    number = str(rng.randint(1_000_000, 9_999_999))
    word = _random_word(rng)
    messages = [
        {
            "role": "user",
            "content": [
                text_part("Read the image. Reply with the number and the word exactly as they are written."),
                image_part(_number_word_image(number, word), mime="image/png"),
            ],
        }
    ]
    started = time.perf_counter()
    try:
        result = client.chat(messages, max_tokens=max_tokens, model=model)
    except GatewayError as error:
        return {**_error_record(error, started), "expected": {"number": number, "word": word}}
    reply = result.text.strip()
    number_found = re.search(rf"(?<!\d){number}(?!\d)", _join_digit_groups(reply)) is not None
    word_found = word.lower() in reply.lower()
    record = _call_record(result)
    record.update(
        ok=number_found and word_found,
        expected={"number": number, "word": word},
        number_found=number_found,
        word_found=word_found,
        reply=reply,
    )
    return record


def _smoke_table(client: ApertusClient, model: str, rng: random.Random, max_tokens: int) -> dict[str, Any]:
    values = rng.sample(range(100, 1000), 9)
    cells = [values[0:3], values[3:6], values[6:9]]
    messages = [
        {
            "role": "user",
            "content": [
                text_part("Transcribe the table in the image as a Markdown table. Copy every number exactly."),
                image_part(_table_image(cells), mime="image/png"),
            ],
        }
    ]
    started = time.perf_counter()
    try:
        result = client.chat(messages, max_tokens=max_tokens, model=model)
    except GatewayError as error:
        return {**_error_record(error, started), "expected": cells}
    reply = result.text.strip()
    found = {int(token) for token in re.findall(r"(?<!\d)\d{3}(?!\d)", reply)}
    missing = [value for value in values if value not in found]
    record = _call_record(result)
    record.update(ok=not missing, expected=cells, found=9 - len(missing), missing=missing, reply=reply)
    return record


def _smoke_burst(settings: Settings, model: str, calls: int, max_tokens: int) -> dict[str, Any]:
    # A separate client with no retries and room for every call at once, so 429s show up as they happen.
    burst_settings = settings.with_overrides(f"llm.max_parallel_calls={calls},llm.retry_attempts=0")
    client = ApertusClient(burst_settings)
    messages = [{"role": "user", "content": "Reply with the single word OK."}]

    def one(index: int) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            record = _call_record(client.chat(messages, max_tokens=max_tokens, model=model))
        except GatewayError as error:
            record = _error_record(error, started)
        return {"call": index, **record}

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=calls) as pool:
        results = list(pool.map(one, range(calls)))
    wall = time.perf_counter() - started
    headers: dict[str, str] = {}
    for result in results:
        headers.update(result.get("rate_limit_headers") or {})
    return {
        "calls": calls,
        "succeeded": sum(1 for r in results if r["ok"]),
        "http_429": sum(1 for r in results if r.get("status_code") == 429),
        "wall_s": round(wall, 3),
        "rate_limit_headers": headers,
        "results": results,
    }


def _recommend_json_mode(json_results: dict[str, dict[str, Any]]) -> JsonMode | None:
    for mode in JSON_MODES:
        if json_results[mode]["ok"] and json_results[mode].get("first_try"):
            return mode
    return next((mode for mode in JSON_MODES if json_results[mode]["ok"]), None)


def _format_row(name: str, record: dict[str, Any], note: str) -> str:
    status = "OK" if record.get("ok") else "FAIL"
    latency = f"{record.get('latency_s', 0):.2f}s"
    tokens = f"{record.get('prompt_tokens')}/{record.get('completion_tokens')}" if record.get("ok") else "-"
    attempts = str(record.get("attempts", "-"))
    return f"{name:<22} {status:<5} {latency:>8} {tokens:>11} {attempts:>8}  {note}"


@app.command()
def smoke(
    model: Annotated[str | None, typer.Option("--model", help="Model id to test. Default: LLM_NAME.")] = None,
) -> None:
    """Milestone M0: check the Apertus gateway for text, JSON output, images and parallel calls."""
    try:
        settings = load_settings()
        client = ApertusClient(settings)
        model_id = model or settings.answer_model()
        base_url = settings.env.require("LLM_BASE_URL")
    except ConfigError as error:
        typer.echo(f"Configuration error: {error}", err=True)
        raise typer.Exit(code=1) from None

    max_tokens = settings.smoke.max_tokens
    rng = random.Random()
    typer.echo(f"Smoke test of {model_id} at {base_url}")

    text = _smoke_text(client, model_id, max_tokens)
    json_results = {mode: _smoke_json(client, model_id, mode, max_tokens) for mode in JSON_MODES}
    image = _smoke_image(client, model_id, rng, max_tokens)
    table = _smoke_table(client, model_id, rng, max_tokens)
    burst = _smoke_burst(settings, model_id, settings.smoke.burst_calls, max_tokens)
    recommended = _recommend_json_mode(json_results)

    rows = [
        _format_row("text", text, text.get("error", "")[:80]),
        *(
            _format_row(
                f"json ({mode})",
                record,
                ("valid on first try" if record.get("first_try") else "valid after one corrective retry")
                if record["ok"]
                else f"{record['error_type']}: {record['error'][:70]}",
            )
            for mode, record in json_results.items()
        ),
        _format_row(
            "image (number, word)",
            image,
            f"number {'found' if image.get('number_found') else 'MISSING'}, word {'found' if image.get('word_found') else 'MISSING'}"
            if "reply" in image
            else image.get("error", "")[:80],
        ),
        _format_row(
            "image (3x3 table)",
            table,
            f"{table['found']}/9 numbers found" if "found" in table else table.get("error", "")[:80],
        ),
    ]
    typer.echo(f"\n{'check':<22} {'res':<5} {'latency':>8} {'tok in/out':>11} {'attempts':>8}  note")
    typer.echo("\n".join(rows))
    typer.echo(
        f"\nburst: {burst['succeeded']}/{burst['calls']} succeeded, {burst['http_429']} HTTP 429, "
        f"wall {burst['wall_s']:.2f}s"
    )
    typer.echo("burst latencies: " + ", ".join(f"{r['latency_s']:.2f}s" for r in burst["results"]))
    if burst["rate_limit_headers"]:
        typer.echo("rate-limit headers: " + json.dumps(burst["rate_limit_headers"]))
    else:
        typer.echo("rate-limit headers: none returned")
    typer.echo(f"recommended json_mode: {recommended or 'none (no mode returned valid JSON)'}")

    images_ok = bool(image["ok"] and table["ok"])
    if not images_ok:
        typer.echo(
            "WARNING: the image check failed. Image-only pages need the fallback in PRD section 15.", err=True
        )

    run = {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "model": model_id,
        "base_url": base_url,
        "configured_json_mode": settings.llm.json_mode,
        "text": text,
        "json": json_results,
        "recommended_json_mode": recommended,
        "image": image,
        "table": table,
        "images_ok": images_ok,
        "burst": burst,
    }
    out_path = settings.paths.work / SMOKE_FILE
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # One file for all models: each run replaces the entry for its model id.
    existing: dict[str, Any] = {}
    if out_path.is_file():
        try:
            existing = json.loads(out_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            existing = {}
    runs = existing.get("runs", {}) if isinstance(existing.get("runs"), dict) else {}
    runs[model_id] = run
    out_path.write_text(json.dumps({"runs": runs}, indent=2, ensure_ascii=False), encoding="utf-8")
    typer.echo(f"\nFull result written to {out_path}")

    if not text["ok"] or recommended is None:
        typer.echo("FAILED: the text call or every JSON mode failed.", err=True)
        raise typer.Exit(code=1)


if __name__ == "__main__":
    app()
