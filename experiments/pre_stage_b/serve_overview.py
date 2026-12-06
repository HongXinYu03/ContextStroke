"""Local dynamic web server for Pre-Stage B Overview (live Gold editing & dashboard sync).

Run:
    backend/.venv/bin/python experiments/pre_stage_b/serve_overview.py
Then open:
    http://127.0.0.1:8765/overview.html   (Interactive Gold Annotation Studio)
    http://127.0.0.1:8765/web/index.html  (Synced Pre-Stage B Experiment Dashboard)
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import urllib.parse
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PRE_B_DIR = Path(__file__).resolve().parent
if str(PRE_B_DIR) not in sys.path:
    sys.path.insert(0, str(PRE_B_DIR))

from build_web_b import build_web  # noqa: E402
from evaluate_b import OUTPUT_ROOT, evaluate_all  # noqa: E402
from prepare_selection import write_overview_html  # noqa: E402

WRITE_LOCK = threading.Lock()


def _sort_cand_ids(items: list[str]) -> list[str]:
    def key(cid: str) -> tuple[int, str]:
        digits = "".join(ch for ch in str(cid) if ch.isdigit())
        return (int(digits) if digits else 9999, str(cid))

    seen: set[str] = set()
    out: list[str] = []
    for cid in items:
        s = str(cid).strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return sorted(out, key=key)


VALID_STROKE_CATEGORIES = {"open", "non_open", "unclassified"}


def _normalize_category(value: object) -> str:
    s = str(value or "unclassified").strip()
    return s if s in VALID_STROKE_CATEGORIES else "unclassified"


def _ensure_stroke_categories(manifest: dict) -> bool:
    changed = False
    for st in manifest.get("strokes", []):
        cat = _normalize_category(st.get("stroke_category"))
        if st.get("stroke_category") != cat:
            st["stroke_category"] = cat
            changed = True
    return changed


def sync_prompt_candidate_gallery(output_root: Path) -> dict:
    """Re-evaluate prompt_candidate runs against latest manifest.json and rebuild gallery.html."""
    cand_dir = output_root.parent / "prompt_candidate"
    run_cdp = cand_dir / "run_candidates_cdp.py"
    build_gal = cand_dir / "build_gallery.py"
    if not (run_cdp.is_file() and build_gal.is_file()):
        return {"synced": False, "skipped": "prompt_candidate scripts not found"}

    venv_py = PRE_B_DIR.parents[1] / "backend" / ".venv" / "bin" / "python"
    py = str(venv_py if venv_py.is_file() else Path(sys.executable))
    try:
        subprocess.run([py, str(run_cdp), "--re-eval"], check=True, capture_output=True, text=True)
        subprocess.run([py, str(build_gal)], check=True, capture_output=True, text=True)
        return {"synced": True}
    except subprocess.CalledProcessError as exc:
        err = (exc.stderr or exc.stdout or str(exc)).strip()
        return {"synced": False, "error": err[-400:]}


def apply_and_sync_annotations(output_root: Path, stroke_updates: dict[str, dict]) -> dict:
    """Atomically save Gold/prompt/active/category edits to manifest.json and rebuild Pre-Stage B dashboard."""
    with WRITE_LOCK:
        manifest_path = output_root / "manifest.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(f"manifest.json not found at {manifest_path}")

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        _ensure_stroke_categories(manifest)
        updated_ids: list[str] = []

        for st in manifest.get("strokes", []):
            sid = st["stroke_id"]
            if sid not in stroke_updates:
                continue
            patch = stroke_updates[sid] or {}
            valid_cands = {c["cand_id"] for c in st.get("candidates", [])}

            if "active" in patch:
                st["active"] = bool(patch["active"])
            if "stroke_category" in patch:
                st["stroke_category"] = _normalize_category(patch["stroke_category"])

            ann = st.setdefault(
                "annotations",
                {
                    "intent_free_gold": [],
                    "intent_free_implausible": [],
                    "intent_guided_prompt": "",
                    "intent_guided_gold": [],
                },
            )
            if "intent_free_gold" in patch:
                ann["intent_free_gold"] = _sort_cand_ids(
                    [c for c in (patch["intent_free_gold"] or []) if c in valid_cands]
                )
            if "intent_guided_gold" in patch:
                ann["intent_guided_gold"] = _sort_cand_ids(
                    [c for c in (patch["intent_guided_gold"] or []) if c in valid_cands]
                )
            if "intent_guided_prompt" in patch:
                ann["intent_guided_prompt"] = str(patch["intent_guided_prompt"] or "").strip()

            updated_ids.append(sid)

        tmp_path = manifest_path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_path.replace(manifest_path)

        # Re-evaluate all runs against updated Gold and rebuild web/ dashboard + static overview.html
        summary = evaluate_all(output_root)
        build_web(output_root)
        write_overview_html(manifest, output_root)
        gallery_sync = sync_prompt_candidate_gallery(output_root)

        return {
            "ok": True,
            "updated_strokes": updated_ids,
            "summary": summary,
            "manifest": manifest,
            "gallery_sync": gallery_sync,
        }


def make_handler(output_root: Path):
    root_str = str(output_root.resolve())

    class OverviewHandler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=root_str, **kwargs)

        def end_headers(self) -> None:
            path_no_query = urllib.parse.urlsplit(self.path).path
            if path_no_query in ("/", "/overview.html", "/web/index.html", "/web/data.js") or path_no_query.startswith(
                "/api/"
            ):
                self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            if path_no_query.startswith("/api/"):
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
            super().end_headers()

        def do_OPTIONS(self) -> None:
            self.send_response(HTTPStatus.NO_CONTENT)
            self.end_headers()

        def _send_json(self, status: int, data: dict) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path in ("/", ""):
                self.path = "/overview.html"
                return super().do_GET()

            if parsed.path == "/api/manifest":
                try:
                    manifest = json.loads((output_root / "manifest.json").read_text(encoding="utf-8"))
                    _ensure_stroke_categories(manifest)
                    eval_path = output_root / "evaluation" / "metrics_summary.json"
                    summary = json.loads(eval_path.read_text(encoding="utf-8")) if eval_path.is_file() else {}
                    self._send_json(HTTPStatus.OK, {"ok": True, "manifest": manifest, "summary": summary})
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})
                return

            return super().do_GET()

        def do_POST(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            length = int(self.headers.get("Content-Length") or "0")
            body_bytes = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(body_bytes.decode("utf-8") or "{}")
            except json.JSONDecodeError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"Invalid JSON: {exc}"})
                return

            if parsed.path == "/api/annotations":
                try:
                    updates = body.get("strokes")
                    if not isinstance(updates, dict):
                        raise ValueError("Payload must include 'strokes' object")
                    res = apply_and_sync_annotations(output_root, updates)
                    self._send_json(HTTPStatus.OK, res)
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})
                return

            if parsed.path == "/api/sync":
                try:
                    res = apply_and_sync_annotations(output_root, {})
                    self._send_json(HTTPStatus.OK, res)
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})
                return

            if parsed.path == "/api/sync_gallery":
                try:
                    with WRITE_LOCK:
                        res = sync_prompt_candidate_gallery(output_root)
                    if res.get("synced"):
                        self._send_json(HTTPStatus.OK, {"ok": True, **res})
                    else:
                        self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, **res})
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": f"Unknown endpoint: {parsed.path}"})

        def log_message(self, fmt: str, *args) -> None:
            sys.stderr.write(f"[overview-server] {self.address_string()} - {fmt % args}\n")

    return OverviewHandler


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve dynamic Pre-Stage B Overview & synced dashboard.")
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_ROOT)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PRE_B_OVERVIEW_PORT", "8765")))
    args = parser.parse_args()

    output_root = args.output_dir.resolve()
    if not (output_root / "manifest.json").is_file():
        raise SystemExit(f"manifest.json not found in {output_root}. Run prepare_selection.py first.")

    # Ensure overview.html and web/ are up to date on startup
    manifest_path = output_root / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if _ensure_stroke_categories(manifest):
        tmp_path = manifest_path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_path.replace(manifest_path)
    write_overview_html(manifest, output_root)
    if not (output_root / "web" / "index.html").is_file():
        build_web(output_root)

    server = ThreadingHTTPServer((args.host, args.port), make_handler(output_root))
    print(f"Pre-Stage B Dynamic Overview Server running at:")
    print(f"  Overview (Gold 标注): http://{args.host}:{args.port}/overview.html")
    print(f"  Dashboard (实验看板): http://{args.host}:{args.port}/web/index.html")
    print(f"  Data Root:           {output_root}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
