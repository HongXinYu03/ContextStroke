"""Zero-dependency pure-Python Chrome CDP runner for Pre-Stage Web Gemini benchmark.

Uses ONLY Python standard library (socket, hashlib, base64, struct, json, urllib)
— zero pip installs, zero pollution of backend/.venv or host Python!

Connects to an already-running Google Chrome instance with Remote Debugging enabled
(automatically reading Chrome's DevToolsActivePort file, or using --cdp-url).

Usage:
  1. Quick 1-case smoke test:
       backend\\.venv\\Scripts\\python.exe experiments\\pre_stage\\run_gemini_web_cdp.py --limit 1
  2. Full 65-run Scheme B benchmark (auto-resumes if interrupted):
       backend\\.venv\\Scripts\\python.exe experiments\\pre_stage\\run_gemini_web_cdp.py
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import secrets
import socket
import struct
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from build_web import build_web
from evaluate import OUTPUT_ROOT, extract_json_from_text
from prompts import build_prompt

DEFAULT_MODEL_NAME = "gemini_web_auto"
DEFAULT_CONDITIONS = [
    "stroke_3px",
    "occlude_3px",
    "ghost_3px",
    "clean_occlude_3px",
    "occlude_6px",
    "occlude_9px",
]
GEMINI_URL = "https://gemini.google.com/app"
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class MinimalWebSocket:
    """Minimal RFC 6455 client WebSocket over stdlib TCP socket (localhost CDP)."""

    def __init__(self, ws_url: str, timeout: float = 30.0) -> None:
        parsed = urlparse(ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query

        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        self._buf = bytearray()

        key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode("ascii"))

        # Read HTTP upgrade response headers.
        while b"\r\n\r\n" not in self._buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("WebSocket handshake closed unexpectedly")
            self._buf.extend(chunk)
        header_end = self._buf.index(b"\r\n\r\n")
        header_bytes = bytes(self._buf[:header_end])
        del self._buf[: header_end + 4]
        status_line = header_bytes.split(b"\r\n", 1)[0].decode("ascii", errors="replace")
        if "101" not in status_line:
            raise ConnectionError(f"WebSocket handshake failed: {status_line}")
        expected_accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode("ascii")).digest()).decode("ascii")
        if expected_accept.encode("ascii") not in header_bytes:
            raise ConnectionError("WebSocket Sec-WebSocket-Accept mismatch")

    def _read_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(max(4096, n - len(self._buf)))
            if not chunk:
                raise ConnectionError("WebSocket closed while reading frame")
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def send_text(self, text: str) -> None:
        payload = text.encode("utf-8")
        self._send_frame(0x1, payload)

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        mask_key = secrets.token_bytes(4)
        length = len(payload)
        header = bytearray([0x80 | opcode])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask_key)
        masked = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def recv_text(self) -> str:
        fragments: list[bytes] = []
        while True:
            b0, b1 = self._read_exact(2)
            fin = (b0 & 0x80) != 0
            opcode = b0 & 0x0F
            masked = (b1 & 0x80) != 0
            length = b1 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._read_exact(8))[0]
            mask_key = self._read_exact(4) if masked else b""
            data = self._read_exact(length)
            if masked:
                data = bytes(b ^ mask_key[i & 3] for i, b in enumerate(data))

            if opcode == 0x8:  # Close
                raise ConnectionError("WebSocket closed by Chrome")
            if opcode == 0x9:  # Ping -> Pong
                self._send_frame(0xA, data)
                continue
            if opcode == 0xA:  # Pong
                continue
            if opcode in (0x0, 0x1, 0x2):
                fragments.append(data)
                if fin:
                    return b"".join(fragments).decode("utf-8", errors="replace")

    def close(self) -> None:
        try:
            self._send_frame(0x8, b"")
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


class CDPClient:
    """Thin Chrome DevTools Protocol client over MinimalWebSocket."""

    def __init__(self, ws_url: str, timeout: float = 45.0) -> None:
        self.ws = MinimalWebSocket(ws_url, timeout=timeout)
        self._next_id = 0

    def send(self, method: str, params: dict[str, Any] | None = None, session_id: str | None = None) -> dict[str, Any]:
        self._next_id += 1
        cmd_id = self._next_id
        msg: dict[str, Any] = {"id": cmd_id, "method": method}
        if params:
            msg["params"] = params
        if session_id:
            msg["sessionId"] = session_id
        self.ws.send_text(json.dumps(msg))

        while True:
            raw = self.ws.recv_text()
            data = json.loads(raw)
            if data.get("id") == cmd_id:
                if "error" in data:
                    raise RuntimeError(f"CDP {method} error: {data['error']}")
                return data.get("result", {})

    def eval_js(self, session_id: str, expression: str) -> Any:
        res = self.send(
            "Runtime.evaluate",
            {
                "expression": f"(() => {{ {expression} }})()",
                "returnByValue": True,
                "awaitPromise": True,
            },
            session_id=session_id,
        )
        if "exceptionDetails" in res:
            raise RuntimeError(f"JS exception: {res['exceptionDetails']}")
        return res.get("result", {}).get("value")

    def close(self) -> None:
        self.ws.close()


def discover_browser_ws_url(explicit_url: str | None) -> str:
    if explicit_url:
        if explicit_url.startswith("ws://"):
            return explicit_url
        with urllib.request.urlopen(explicit_url.rstrip("/") + "/json/version", timeout=5) as resp:
            info = json.loads(resp.read().decode("utf-8"))
            return info["webSocketDebuggerUrl"]

    local_app = os.environ.get("LOCALAPPDATA", r"C:\Users\78324\AppData\Local")
    active_port_file = Path(local_app) / "Google" / "Chrome" / "User Data" / "DevToolsActivePort"
    if active_port_file.is_file():
        lines = [line.strip() for line in active_port_file.read_text(encoding="utf-8").splitlines() if line.strip()]
        if len(lines) >= 2:
            return f"ws://127.0.0.1:{lines[0]}{lines[1]}"
        if len(lines) == 1:
            with urllib.request.urlopen(f"http://127.0.0.1:{lines[0]}/json/version", timeout=5) as resp:
                return json.loads(resp.read().decode("utf-8"))["webSocketDebuggerUrl"]

    with urllib.request.urlopen("http://127.0.0.1:9222/json/version", timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))["webSocketDebuggerUrl"]


def prompt_mode_for_condition(condition: str) -> str:
    if condition.startswith("clean_occlude"):
        return "clean_occlude"
    if condition.startswith("ghost"):
        return "ghost"
    if condition.startswith("stroke"):
        return "stroke"
    return "occlude"


def image_paths_for(case_id: str, condition: str) -> list[Path]:
    cdir = OUTPUT_ROOT / "cases" / case_id
    if condition == "clean_occlude_3px":
        return [cdir / "clean.png", cdir / "occlude_3px.png"]
    return [cdir / f"{condition}.png"]


def build_task_queue(manifest: dict, conditions: list[str], model_name: str, force: bool) -> list[dict]:
    tasks: list[dict] = []
    all_case_ids = [c["case_id"] for c in manifest["cases"]]
    stroke_groups: dict[str, list[str]] = manifest["stroke_groups"]

    for cond in conditions:
        if cond.startswith("stroke"):
            pairs = [(members[0], members) for members in stroke_groups.values() if members]
        else:
            pairs = [(cid, [cid]) for cid in all_case_ids]

        for rep_id, targets in pairs:
            if not force:
                all_done = all(
                    (OUTPUT_ROOT / "runs" / model_name / cond / tid / "pred.json").is_file()
                    for tid in targets
                )
                if all_done:
                    continue
            imgs = image_paths_for(rep_id, cond)
            for p in imgs:
                if not p.is_file():
                    raise FileNotFoundError(f"Missing rendered image: {p}")
            tasks.append(
                {
                    "condition": cond,
                    "case_id": rep_id,
                    "targets": targets,
                    "images": imgs,
                    "prompt_mode": prompt_mode_for_condition(cond),
                }
            )
    return tasks


def wait_for_composer(cdp: CDPClient, sid: str, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        ready = cdp.eval_js(
            sid,
            """
            const el = document.querySelector('div.ql-editor[contenteditable="true"], [role="textbox"][contenteditable="true"]');
            return Boolean(el && el.getBoundingClientRect().width > 0);
            """,
        )
        if ready:
            return
        time.sleep(0.4)
    raise TimeoutError("Gemini composer did not appear (check if logged into gemini.google.com)")


def upload_images_via_cdp(cdp: CDPClient, sid: str, image_paths: list[Path]) -> None:
    """Attach local PNG files to Gemini's file input using CDP DOM.setFileInputFiles."""
    str_paths = [str(p.resolve()) for p in image_paths]

    def find_file_input_node_id() -> int:
        doc = cdp.send("DOM.getDocument", {"depth": -1, "pierce": True}, session_id=sid)
        root_id = doc["root"]["nodeId"]
        found = cdp.send(
            "DOM.querySelector",
            {"nodeId": root_id, "selector": 'input[type="file"]'},
            session_id=sid,
        )
        return int(found.get("nodeId", 0))

    # Prevent the native Windows file dialog from popping up if we have to click the upload trigger
    # to lazily mount <input type="file">.
    cdp.send("Page.setInterceptFileChooserDialog", {"enabled": True}, session_id=sid)
    try:
        node_id = find_file_input_node_id()
        if not node_id:
            # Click '+' / upload button so Gemini mounts the file input.
            cdp.eval_js(
                sid,
                """
                const btn = document.querySelector(
                    'button[aria-label*="Upload"], button[aria-label*="上传"], ' +
                    'button[aria-label*="Add files"], button[aria-label*="添加文件"], ' +
                    'button[aria-label*="Open upload file menu"], button[aria-label*="打开上传文件菜单"]'
                );
                if (btn) btn.click();
                return Boolean(btn);
                """,
            )
            time.sleep(0.6)
            node_id = find_file_input_node_id()
            if not node_id:
                cdp.eval_js(
                    sid,
                    """
                    const items = Array.from(document.querySelectorAll('[role="menuitem"], button'));
                    const target = items.find(el => /Upload files|上传文件/.test(el.innerText || ''));
                    if (target) target.click();
                    return Boolean(target);
                    """,
                )
                time.sleep(0.6)
                node_id = find_file_input_node_id()

        if not node_id:
            raise RuntimeError("Could not find <input type='file'> in Gemini UI")

        cdp.send("DOM.setFileInputFiles", {"nodeId": node_id, "files": str_paths}, session_id=sid)
    finally:
        try:
            cdp.send("Page.setInterceptFileChooserDialog", {"enabled": False}, session_id=sid)
        except Exception:
            pass

    # Wait until preview thumbnails appear in the composer.
    deadline = time.time() + 25.0
    while time.time() < deadline:
        count = cdp.eval_js(
            sid,
            """
            return document.querySelectorAll(
                'uploader-file-preview img, [data-test-id*="image"] img, .file-preview img, img[src^="blob:"], img[src^="data:image"]'
            ).length;
            """,
        )
        if isinstance(count, int) and count >= len(str_paths):
            time.sleep(1.0)
            return
        time.sleep(0.4)
    time.sleep(1.5)


def fill_prompt_and_send(cdp: CDPClient, sid: str, prompt_text: str) -> None:
    encoded = json.dumps(prompt_text)
    cdp.eval_js(
        sid,
        f"""
        const el = document.querySelector('div.ql-editor[contenteditable="true"], [role="textbox"][contenteditable="true"]');
        if (!el) throw new Error('Composer textbox not found');
        el.focus();
        document.execCommand('selectAll', false, null);
        document.execCommand('insertText', false, {encoded});
        el.dispatchEvent(new Event('input', {{ bubbles: true }}));
        return true;
        """,
    )
    time.sleep(0.5)

    deadline = time.time() + 30.0
    while time.time() < deadline:
        clicked = cdp.eval_js(
            sid,
            """
            const btn = document.querySelector('button[aria-label*="Send"], button[aria-label*="发送"], button.send-button');
            if (!btn) return false;
            const disabled = btn.disabled || btn.getAttribute('aria-disabled') === 'true';
            if (disabled) return false;
            btn.click();
            return true;
            """,
        )
        if clicked:
            return
        time.sleep(0.4)
    raise TimeoutError("Send button did not become enabled")


def wait_for_gemini_response(cdp: CDPClient, sid: str, timeout_sec: float = 180.0) -> str:
    deadline = time.time() + timeout_sec
    last_text = ""
    stable_since: float | None = None

    while time.time() < deadline:
        state = cdp.eval_js(
            sid,
            """
            const btns = Array.from(document.querySelectorAll('button'));
            const stopVisible = btns.some(b => {
                const label = (b.getAttribute('aria-label') || '') + ' ' + (b.innerText || '');
                const r = b.getBoundingClientRect();
                return r.width > 0 && r.height > 0 && /Stop|停止/.test(label);
            });
            const responses = document.querySelectorAll('model-response');
            let text = '';
            if (responses.length > 0) {
                const last = responses[responses.length - 1];
                const codeBlocks = last.querySelectorAll('pre code, code-block code');
                if (codeBlocks.length > 0) {
                    const joined = Array.from(codeBlocks).map(c => c.innerText.trim()).filter(Boolean).join('\\n');
                    if (joined.includes('{') && joined.includes('}')) text = joined;
                }
                if (!text) {
                    const content = last.querySelector('.markdown, message-content, .model-response-text');
                    text = (content ? content.innerText : last.innerText || '').trim();
                }
            }
            return { stopVisible, text };
            """,
        )
        stop_visible = bool((state or {}).get("stopVisible", False))
        text = str((state or {}).get("text", "") or "")

        if text and text == last_text and not stop_visible:
            if stable_since is None:
                stable_since = time.time()
            elif time.time() - stable_since >= 3.0:
                return text
        else:
            last_text = text
            stable_since = None

        time.sleep(0.75)

    if last_text:
        return last_text
    raise TimeoutError(f"Timed out waiting for Gemini response after {timeout_sec}s")


def save_task_result(
    task: dict,
    model_name: str,
    prompt_text: str,
    raw_text: str,
    elapsed_sec: float,
) -> bool:
    pred = extract_json_from_text(raw_text)
    now_iso = datetime.now(timezone.utc).isoformat()
    for tid in task["targets"]:
        run_dir = OUTPUT_ROOT / "runs" / model_name / task["condition"] / tid
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "prompt.txt").write_text(prompt_text, encoding="utf-8")
        (run_dir / "raw_response.txt").write_text(raw_text, encoding="utf-8")
        if pred is not None:
            (run_dir / "pred.json").write_text(
                json.dumps(pred, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        meta = {
            "model": model_name,
            "condition": task["condition"],
            "case_id": tid,
            "source_case_id": task["case_id"],
            "mirrored_from_group": tid != task["case_id"],
            "gemini_mode_observed": "auto",
            "json_parsed": pred is not None,
            "elapsed_sec": round(elapsed_sec, 2),
            "saved_at": now_iso,
        }
        (run_dir / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return pred is not None


def main() -> None:
    parser = argparse.ArgumentParser(description="Zero-dependency Chrome CDP runner for Web Gemini Pre-Stage.")
    parser.add_argument("--cdp-url", default=None, help="Explicit CDP ws:// or http:// URL (default: DevToolsActivePort)")
    parser.add_argument("--model-name", default=DEFAULT_MODEL_NAME)
    parser.add_argument("--conditions", nargs="+", default=DEFAULT_CONDITIONS)
    parser.add_argument("--limit", type=int, default=0, help="Max runs to execute (0 = all remaining)")
    parser.add_argument("--delay", type=float, default=4.0, help="Seconds to pause between chats")
    parser.add_argument("--force", action="store_true", help="Re-run even if pred.json already exists")
    args = parser.parse_args()

    manifest = json.loads((OUTPUT_ROOT / "manifest.json").read_text(encoding="utf-8"))
    tasks = build_task_queue(manifest, args.conditions, args.model_name, args.force)
    if args.limit > 0:
        tasks = tasks[: args.limit]

    if not tasks:
        print("All requested tasks are already completed! Refreshing evaluation & web report...")
        build_web()
        return

    ws_url = discover_browser_ws_url(args.cdp_url)
    print(f"Connecting to Chrome CDP: {ws_url}")
    print(f"Pending runs: {len(tasks)} across conditions {args.conditions}")

    cdp = CDPClient(ws_url, timeout=60.0)
    target_id: str | None = None
    completed = 0
    last_cond: str | None = None
    try:
        created = cdp.send("Target.createTarget", {"url": "about:blank"})
        target_id = created["targetId"]
        attached = cdp.send("Target.attachToTarget", {"targetId": target_id, "flatten": True})
        sid = attached["sessionId"]
        cdp.send("Page.enable", session_id=sid)
        cdp.send("DOM.enable", session_id=sid)
        cdp.send("Runtime.enable", session_id=sid)

        for idx, task in enumerate(tasks, start=1):
            cond = task["condition"]
            cid = task["case_id"]
            print(f"\n[{idx}/{len(tasks)}] Running {cond} / {cid} (images={len(task['images'])})...")
            raw_text = ""
            prompt_text = build_prompt(task["prompt_mode"])
            t0 = time.time()
            for attempt in range(1, 3):
                try:
                    cdp.send("Page.navigate", {"url": GEMINI_URL}, session_id=sid)
                    wait_for_composer(cdp, sid, timeout=30.0)
                    time.sleep(1.0)

                    upload_images_via_cdp(cdp, sid, task["images"])
                    fill_prompt_and_send(cdp, sid, prompt_text)
                    raw_text = wait_for_gemini_response(cdp, sid, timeout_sec=120.0)
                    break
                except TimeoutError as err:
                    diag = ""
                    try:
                        diag = str(
                            cdp.eval_js(
                                sid,
                                "return (document.body.innerText || '').slice(0, 400).replace(/\\s+/g, ' ');",
                            )
                            or ""
                        )
                    except Exception:
                        pass
                    print(f"  Attempt {attempt} timed out: {err} | page={diag[:200]}")
                    if attempt == 2:
                        raise
                    time.sleep(6.0)

            elapsed = time.time() - t0
            ok = save_task_result(task, args.model_name, prompt_text, raw_text, elapsed)
            completed += 1
            print(f"  Done in {elapsed:.1f}s | json_parsed={ok} | targets={task['targets']}")

            if last_cond is not None and cond != last_cond:
                build_web()
            last_cond = cond

            if idx < len(tasks):
                time.sleep(args.delay)
    except KeyboardInterrupt:
        print("\nInterrupted by user; saving progress...")
    finally:
        if target_id:
            try:
                cdp.send("Target.closeTarget", {"targetId": target_id})
            except Exception:
                pass
        cdp.close()
        if completed > 0:
            print(f"\nCompleted {completed} runs in this session. Updating evaluation & static webpage...")
            build_web()


if __name__ == "__main__":
    main()
