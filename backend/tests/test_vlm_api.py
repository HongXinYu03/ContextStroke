import shutil
from pathlib import Path

from fastapi.testclient import TestClient

from contextstroke.algorithm.scene import ensure_blocks_scene
from contextstroke.algorithm.scene import paths as scene_paths
from contextstroke.server.api import app
from contextstroke.vlm.client import VlmUpstreamError


def _prepare(monkeypatch) -> TestClient:
    root = Path(__file__).resolve().parent / "_workspace_vlm_api"
    if root.exists():
        shutil.rmtree(root)
    root.mkdir()
    monkeypatch.setattr(scene_paths, "scenes_root", lambda: root)
    ensure_blocks_scene(root)
    return TestClient(app)


def _stroke_body(**flags):
    body = {
        "scene": "blocks",
        "depths": {"plant": 1, "table": 2, "slippers": 2, "picture": 3},
        "stroke": [[660, 112], [520, 300], [300, 320]],
        "seed": 7,
    }
    body.update(flags)
    return body


def test_status_hides_api_key_when_upstream_is_down_or_up(monkeypatch):
    monkeypatch.setenv("VLM_API_KEY", "super-secret-key")

    async def down():
        raise VlmUpstreamError("无法连接 Qwen-VL 服务。", 503)

    monkeypatch.setattr("contextstroke.server.api.list_models", down)
    client = TestClient(app)
    missing = client.get("/api/vlm/status")
    assert missing.status_code == 200
    assert missing.json()["reachable"] is False
    assert "super-secret-key" not in missing.text
    assert any(item["id"] == "occlusion_text" for item in missing.json()["conditions"])

    async def up():
        return ["Qwen3-VL-8B-Instruct"]

    monkeypatch.setattr("contextstroke.server.api.list_models", up)
    ready = client.get("/api/vlm/status")
    assert ready.status_code == 200
    assert ready.json()["reachable"] is True
    assert ready.json()["model"] == "Qwen3-VL-8B-Instruct"
    assert "super-secret-key" not in ready.text


def test_select_maps_option_back_to_signature(monkeypatch):
    client = _prepare(monkeypatch)

    async def fake_chat(images, prompt):
        assert images and prompt
        return {
            "model": "Qwen3-VL-8B-Instruct",
            "text": '{"best_choice": "#1", "top3_ranking": ["#1", "#2"], "selection_rationale": "更顺", "inferred_intent": "贴附", "eliminated_implausible": []}',
            "reasoning": None,
            "usage": {"prompt_tokens": 10, "completion_tokens": 8, "total_tokens": 18},
        }

    monkeypatch.setattr("contextstroke.vlm.service.chat_completion", fake_chat)
    response = client.post("/api/vlm/select", json=_stroke_body(occlusion_text=True, user_intent="绕过桌子"))
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["best_option"] == "#1"
    assert body["best_track_id"] == body["debug"]["option_to_track_id"]["#1"]
    assert body["best_signature"] == body["debug"]["option_to_signature"]["#1"]
    assert "前后交互序列" in body["debug"]["prompt"]
    assert "绕过桌子" in body["debug"]["prompt"]
    image = client.get(body["debug"]["images"][0]["url"])
    assert image.status_code == 200
    assert image.headers["content-type"].startswith("image/png")
    assert image.content[:8] == b"\x89PNG\r\n\x1a\n"


def test_select_parse_error_and_upstream_errors(monkeypatch):
    client = _prepare(monkeypatch)

    async def broken(images, prompt):
        return {"model": "mock", "text": "不是 JSON", "reasoning": None, "usage": None}

    monkeypatch.setattr("contextstroke.vlm.service.chat_completion", broken)
    parsed = client.post("/api/vlm/select", json=_stroke_body())
    assert parsed.status_code == 200
    assert parsed.json()["status"] == "parse_error"
    assert parsed.json()["debug"]["raw_response"] == "不是 JSON"

    async def limited(images, prompt):
        raise VlmUpstreamError("上游 Qwen-VL 限制了单次图片数量。", 400)

    monkeypatch.setattr("contextstroke.vlm.service.chat_completion", limited)
    overflow = client.post("/api/vlm/select", json=_stroke_body())
    assert overflow.status_code == 400
    assert "图片数量" in overflow.json()["detail"]

    async def unavailable(images, prompt):
        raise VlmUpstreamError("无法连接 Qwen-VL 服务。", 503)

    monkeypatch.setattr("contextstroke.vlm.service.chat_completion", unavailable)
    down = client.post("/api/vlm/select", json=_stroke_body())
    assert down.status_code == 503


def test_empty_and_single_candidate_skip_the_model(monkeypatch):
    client = _prepare(monkeypatch)
    called = {"count": 0}

    async def forbid(images, prompt):
        called["count"] += 1
        raise AssertionError("模型不该被调用")

    monkeypatch.setattr("contextstroke.vlm.service.chat_completion", forbid)
    empty = client.post(
        "/api/vlm/select",
        json={"scene": "blocks", "stroke": [[10, 10], [20, 12]], "seed": 1},
    )
    assert empty.status_code == 200
    assert empty.json()["status"] == "no_candidates"
    assert called["count"] == 0

    def one_track(scene, stroke):
        return {
            "tracks": [
                {
                    "id": "1",
                    "summary": "0-1",
                    "segments": [
                        {
                            "relation": "band",
                            "label": "0-1",
                            "layer_ids": ["plant"],
                            "slot_depth": 0.5,
                            "points": [{"x": 1, "y": 2, "slot_depth": 0.5}],
                        }
                    ],
                }
            ],
            "message": "",
        }

    monkeypatch.setattr("contextstroke.vlm.service.solve", one_track)
    single = client.post("/api/vlm/select", json=_stroke_body())
    assert single.status_code == 200
    assert single.json()["status"] == "single_candidate"
    assert single.json()["best_track_id"] == "1"
    assert single.json()["best_signature"]
    assert called["count"] == 0


def test_client_base_url_is_rejected_by_default(monkeypatch):
    monkeypatch.setenv("VLM_ALLOW_CLIENT_BASE_URL", "0")
    client = _prepare(monkeypatch)
    response = client.post("/api/vlm/select", json=_stroke_body(base_url="http://127.0.0.1:9/v1"))
    assert response.status_code == 400
    assert "不允许" in response.json()["detail"]
