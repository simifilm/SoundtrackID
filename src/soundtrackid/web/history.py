"""The saved runs and batches: listing and deleting them (/history, /batches),
their results and the edits made to them (/results), a cue's song chosen by
hand among others (/results/…/song), a work's composer whose lookup failed
looked up again (/results/…/lookups), their timeline, video, filmstrip and
exports (/output), and the results of a batch's runs together
(/batches/…/results)."""

import io
import json
import logging
import mimetypes
import shutil
import threading
import zipfile
from datetime import datetime

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import FileResponse, Response

from soundtrackid.batches import Batch
from soundtrackid.exports import build_mediapkg, build_vian_project, results_to_csv
from soundtrackid.hevc_tag import use_hvc1
from soundtrackid.results import SONG_KEYS, apply_edits, chosen_song, take_song
from soundtrackid.runs import Run
from soundtrackid.thumbnails import video_info
from soundtrackid.web import data

log = logging.getLogger(__name__)

router = APIRouter()

# One composer lookup at a time: MusicBrainz takes one request a second, and
# says it is busy to more.
_lookups = threading.Lock()


@router.delete("/history/{video_name}")
async def delete_history_item(video_name: str) -> dict:
    """Delete a run directory from the cache."""
    run = data.find_run(video_name)
    if not run.path.is_dir():
        raise HTTPException(status_code=404, detail="Run not found")
    if data.under_way(run.path):
        raise HTTPException(status_code=409, detail="The run is under way")
    shutil.rmtree(run.path)
    return {"status": "deleted"}


@router.delete("/history")
async def delete_history() -> dict:
    """Delete every run directory from the cache, but those under way."""
    runs_dir = data.runs_dir()
    if runs_dir.exists():
        for run_dir in runs_dir.iterdir():
            if run_dir.is_dir() and not data.under_way(run_dir):
                shutil.rmtree(run_dir)
    return {"status": "deleted"}


@router.delete("/batches/{name}")
async def delete_batch(name: str) -> dict:
    """Delete a batch's folder: its films' runs, and what else it holds."""
    batch = data.find_batch(name)
    if data.under_way(batch.path):
        raise HTTPException(
            status_code=409, detail="The batch is under way: cancel it first"
        )
    shutil.rmtree(batch.path)
    return {"status": "deleted"}


@router.get("/history")
async def history() -> list[dict]:
    """Every run and every batch, the latest first; GET /results/{video_name}
    returns a run's results.

    A run: {"kind": "run", video_name, timestamp, total, identified, pending},
    its cues counted. One not saved yet: {"kind": "analyzing", video_name,
    timestamp} while it is analyzed (maybe by the command line), else
    {"kind": "interrupted", …}: it stopped (e.g. the app closed), only to
    delete. A batch: as GET /batches/{name} has it. The latest is the one
    whose folder, or a run's of a batch, changed last.
    """
    entries = []  # (when it changed last, entry)
    runs_dir = data.runs_dir()
    for folder in runs_dir.iterdir() if runs_dir.exists() else ():
        try:
            batch = Batch(folder)
            if batch.exists():
                entry = _batch_entry(batch)
                runs = [
                    batch.path / f["run"]["video_name"]
                    for f in entry["films"]
                    if f["run"]
                ]
                changed = max(p.stat().st_mtime for p in (folder, *runs))
                entries.append((changed, entry))
            elif Run(folder).exists():
                entry = {"kind": "run", **_run_entry(Run(folder))}
                entries.append((folder.stat().st_mtime, entry))
            elif folder.is_dir():
                changed = folder.stat().st_mtime
                entry = {
                    "kind": "analyzing" if data.under_way(folder) else "interrupted",
                    "video_name": folder.name,
                    "timestamp": changed,
                }
                entries.append((changed, entry))
        except Exception:
            log.warning("Could not list %s", folder, exc_info=True)
    entries.sort(key=lambda e: e[0], reverse=True)
    return [entry for _, entry in entries]


@router.get("/history/size")
def history_size() -> dict:
    """How much the runs and batches take on disk, their films above all:
    {"bytes": …, "folder": the cache's}. A file hard-linked into two runs (a
    re-run's film) counts once, as it takes its space once."""
    runs_dir = data.runs_dir()
    seen = set()
    size = 0
    for path in runs_dir.rglob("*") if runs_dir.exists() else ():
        try:
            stat = path.stat()
        except OSError:
            continue  # removed meanwhile
        if path.is_file() and (stat.st_dev, stat.st_ino) not in seen:
            seen.add((stat.st_dev, stat.st_ino))
            size += stat.st_size
    return {"bytes": size, "folder": str(runs_dir)}


@router.get("/batches/{name}")
async def get_batch(name: str) -> dict:
    """A batch and its films, each with what became of it.

    {"kind": "batch", name, timestamp (its start), providers, films,
    under_way, to_continue}: each film with its source, status, error and run,
    as GET /history has a run when it is done; under_way, whether it is
    analyzed or resumed now, maybe by the command line; to_continue, how many
    films /batches/…/continue would analyze.
    """
    return _batch_entry(data.find_batch(name))


def _run_entry(run: Run) -> dict:
    cues = run.load().get("cues", [])
    return {
        "video_name": run.name,
        "timestamp": run.results_path.stat().st_mtime,
        "total": len(cues),
        "identified": sum(1 for c in cues if c.get("title")),
        "pending": sum(1 for c in cues if c.get("pending")),
    }


def _batch_entry(batch: Batch) -> dict:
    """A batch for the history, its films' status as of now: also "deleted",
    a film done whose run is gone, and "not_analyzed", one queued or being
    analyzed when the batch stopped (a cancel, wrong API keys, the app closed).
    """
    under_way = data.under_way(batch.path)
    record = batch.load()
    films = []
    to_continue = 0
    for number, film in enumerate(record["films"], 1):
        status, run = film["status"], None
        if status == "done":
            found = batch.run(film["run"])
            if found is not None and found.exists():
                run = _run_entry(found)
            else:
                status = "deleted"
        else:
            if status in ("queued", "analyzing") and not under_way:
                status = "not_analyzed"
            to_continue += batch.film_file(number, film).is_file()
        films.append(
            {
                "source": film["source"],
                "status": status,
                "error": film["error"],
                "run": run,
            }
        )
    api = record["settings"]["api"]
    return {
        "kind": "batch",
        "name": batch.name,
        "timestamp": datetime.fromisoformat(record["started"]).timestamp(),
        "providers": [p.strip() for p in api.split(",") if p.strip()],
        "films": films,
        "under_way": under_way,
        "to_continue": 0 if under_way else to_continue,
    }


@router.get("/batches/{name}/results/{fmt}")
def download_batch_results(name: str, fmt: str) -> Response:
    """The results of each of the batch's runs, as a run's own download or
    export has them, together in a zip: fmt is "json", "csv", "vian" or
    "mediapkg" (_run_file). VIAN's leaves out the runs without their video;
    a 404 when none has one."""
    if fmt not in _FORMATS:
        raise HTTPException(status_code=404, detail="No such format")
    batch = data.find_batch(name)
    buffer = io.BytesIO()
    files = 0
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for film in batch.load()["films"]:
            run = batch.run(film["run"]) if film["run"] else None
            if run is None or not run.exists():
                continue
            file = _run_file(run, data.read_results(run), fmt)
            if file is not None:
                archive.writestr(*file)
                files += 1
    if not files:
        detail = "No stored video for the batch's runs" if fmt == "vian" else "No runs"
        raise HTTPException(status_code=404, detail=detail)
    filename = f"{batch.name}_results_{fmt}.zip"
    return Response(
        content=buffer.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/results/{video_name}")
async def get_results(video_name: str) -> dict:
    """A run's results.json, in the current format."""
    return data.read_results(data.find_run(video_name))


@router.get("/output/{video_name}/timeline")
async def get_timeline(video_name: str) -> dict:
    """A run's waveform and music classification, for the timeline and the
    Classes view."""
    run = data.find_run(video_name)
    if not run.exists():
        raise HTTPException(status_code=404, detail="Run not found")
    return run.timeline()


@router.post("/results/{video_name}")
async def save_cues(video_name: str, payload: dict = Body(...)) -> dict:
    """Persist manual edits to a run's cues (fill-ins, corrections, removals).

    Only the `cues` array is replaced; film/waveform/etc. on disk are preserved.
    Each cue must be one of the run's; where it is and whether it is pending
    (with its audio, which a resume reads and removes) stay as saved. Returns the
    results as saved, with what follows from the edit (derived), which the page
    shows.
    """
    cues = payload.get("cues")
    if not isinstance(cues, list):
        raise HTTPException(status_code=422, detail='Body must be {"cues": [...]}')
    run = data.find_run(video_name)
    data.read_results(run)  # 404 or 500 rather than a save

    def edit(results: dict) -> None:
        results["cues"] = apply_edits(results.get("cues") or [], cues)

    try:
        results = run.update(edit)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"status": "saved", "cues": len(cues), "results": results}


@router.post("/results/{video_name}/cues/{segment_id}/song")
def choose_song(video_name: str, segment_id: str, choice: dict = Body(...)) -> dict:
    """Give one cue the song chosen by hand: one of those the providers named in
    it, {"alternative": <its index>}, or one typed in, {"title", "artist"}. Its
    composer is looked up again, as after an analysis: the one found was the
    old song's. The run's other cues keep theirs. Returns the results as saved.
    """
    run = data.find_run(video_name)
    cues = data.read_results(run).get("cues") or []
    cue = next((c for c in cues if c.get("segment_id") == segment_id), None)
    if cue is None:
        raise HTTPException(status_code=404, detail="Cue not found")
    try:
        song = chosen_song(cue, choice)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    take_song(cue, song)
    cue.update(temporal_pick=False, enrichment=None)
    _look_up_composers([cue])
    # The lookup takes a while: saved into the results as they are by then.
    changes = {key: cue[key] for key in (*SONG_KEYS, "temporal_pick", "enrichment")}

    def choose(results: dict) -> None:
        for saved in results.get("cues") or []:
            if saved.get("segment_id") == segment_id:
                saved.update(changes)

    return {"status": "saved", "results": run.update(choose)}


@router.post("/results/{video_name}/lookups")
def look_up_again(
    video_name: str, segment_ids: list[str] = Body(..., embed=True)
) -> dict:
    """Look up again the composer of the cues `segment_ids` (a work's) whose
    lookup failed, as when MusicBrainz was busy: a later try may find it. The
    other cues keep theirs. Returns the results as saved."""
    run = data.find_run(video_name)
    if data.under_way(run.path):
        raise HTTPException(status_code=409, detail="The run is under way")
    failed = [
        c
        for c in data.read_results(run).get("cues") or []
        if c.get("segment_id") in segment_ids and _failed(c)
    ]
    _look_up_composers(failed)
    found = {cue["segment_id"]: cue["enrichment"] for cue in failed}

    def save(results: dict) -> None:
        for cue in results.get("cues") or []:
            # Not over a composer typed in meanwhile: the lookup takes a while.
            if cue.get("segment_id") in found and _failed(cue):
                cue["enrichment"] = found[cue["segment_id"]]

    return {"status": "saved", "results": run.update(save)}


def _failed(cue: dict) -> bool:
    """Whether the cue's composer lookup failed, and none was typed in since."""
    enrichment = cue.get("enrichment") or {}
    return bool(enrichment.get("lookup_error")) and not enrichment.get("composer")


def _look_up_composers(cues: list[dict]) -> None:
    """The composers of the cues' songs, as after an analysis.
    Best-effort: without them, the cues keep what they had."""
    try:
        import httpx

        from soundtrackid.metadata.enricher import enrich

        with _lookups, httpx.Client(timeout=15.0) as client:
            enrich(results={"cues": cues}, http_client=client)
    except Exception:
        log.exception("Composer lookup failed")


@router.get("/output/{video_name}/video")
async def serve_video(video_name: str) -> FileResponse:
    """Serve the stored source video (supports HTTP Range for scrubbing)."""
    video_path = data.find_run(video_name).video
    if video_path is None:
        raise HTTPException(status_code=404, detail="Video not found")
    use_hvc1(video_path)  # for runs stored before their analysis did this
    media_type = mimetypes.guess_type(str(video_path))[0] or "video/mp4"
    return FileResponse(video_path, media_type=media_type)


@router.get("/output/{video_name}/csv")
async def export_csv(video_name: str) -> Response:
    """This run's results as CSV, built from its results.json as it is now."""
    results = data.read_results(data.find_run(video_name))
    filename = f"{video_name}_results.csv"
    return Response(
        content=results_to_csv(results),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/output/{video_name}/vian")
async def export_vian(video_name: str) -> Response:
    """This run's cues as a VIAN project zip. VIAN counts in frames, so this
    needs the run's video for its frame rate."""
    run = data.find_run(video_name)
    file = _run_file(run, data.read_results(run), "vian")
    if file is None:
        raise HTTPException(status_code=404, detail="No stored video for this run")
    filename, content = file
    return Response(
        content=content,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/output/{video_name}/mediapkg")
async def export_mediapkg(video_name: str) -> Response:
    """This run's cues as a .mediapkg, MAVA's exchange format."""
    run = data.find_run(video_name)
    file = _run_file(run, data.read_results(run), "mediapkg")
    assert file is not None  # only VIAN's is None, without the video
    filename, content = file
    return Response(
        content=content,
        media_type="application/vnd.mava.mediapkg+zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# What a run's results download and export as.
_FORMATS = ("json", "csv", "vian", "mediapkg")


def _run_file(run: Run, results: dict, fmt: str) -> tuple[str, str | bytes] | None:
    """The run's results as `fmt` (_FORMATS): the file's name and content, as
    its own download (JSON, CSV) or export (VIAN, MAVA) has them. None for
    VIAN without the run's video: VIAN counts in frames, of the video's rate."""
    if fmt == "json":
        # As the page saves GET /results/….
        return f"{run.name}_results.json", json.dumps(
            results, indent=2, ensure_ascii=False
        )
    if fmt == "csv":
        return f"{run.name}_results.csv", results_to_csv(results)
    video = video_info(run.video) if run.video else None
    cues = results.get("cues", [])
    if fmt == "vian":
        if video is None:
            return None
        return f"{run.name}_vian_project.zip", build_vian_project(cues, video)
    src = results.get("source") or run.name
    return f"{run.name}.mediapkg", build_mediapkg(cues, run.name, src, video)


@router.get("/output/{video_name}/filmstrip")
async def serve_filmstrip(video_name: str) -> FileResponse:
    """Serve the thumbnail filmstrip sprite for a run."""
    strip_path = data.find_run(video_name).filmstrip_path
    if not strip_path.is_file():
        raise HTTPException(status_code=404, detail="Filmstrip not found")
    return FileResponse(strip_path, media_type="image/jpeg")
