import io
import shutil
from pathlib import Path
from urllib.parse import quote

from fastapi.testclient import TestClient

from contextstroke.algorithm import scene as scene_module
from contextstroke.algorithm.scene import ensure_blocks_scene
from contextstroke.server.api import app


def _workspace() -> Path:
    root = Path(__file__).resolve().parent / "_workspace_api"
    if root.exists():
        shutil.rmtree(root)
    root.mkdir()
    return root


def test_blocks_scene_and_cross_layer_stroke(monkeypatch):
    tmp_path = _workspace()
    monkeypatch.setattr(scene_module.paths, "scenes_root", lambda: tmp_path)
    ensure_blocks_scene(tmp_path)
    client = TestClient(app)

    scenes = client.get("/api/scenes")
    assert scenes.status_code == 200
    assert any(item["id"] == "blocks" for item in scenes.json())

    scene = client.get("/api/scenes/blocks")
    assert scene.status_code == 200
    body = scene.json()
    assert body["width"] == 800
    assert body["height"] == 600
    assert {layer["id"] for layer in body["layers"]} == {"plant", "table", "slippers", "picture"}

    image = client.get("/api/scenes/blocks/files/plant.png")
    assert image.status_code == 200
    assert image.headers["content-type"].startswith("image/png")
    assert client.get("/api/scenes/blocks/files/missing.png").status_code == 404
    assert client.get("/api/scenes/missing").status_code == 404

    solved = client.post(
        "/api/solve",
        json={
            "scene": "blocks",
            "depths": {"plant": 1, "table": 2, "slippers": 2, "picture": 3},
            "stroke": [[660, 112], [520, 300], [300, 320]],
        },
    )
    assert solved.status_code == 200
    result = solved.json()
    assert result["status"] == "ok"
    assert result["tracks"][0]["selected"] is True
    assert result["tracks"][0]["cost"] == 0
    # The plant-only span is opened by the table contour, so it stays on the table.
    # The cheapest constant reading is the band between plant and table.
    assert result["tracks"][0]["summary"] == "1-2"
    summaries = {track["summary"] for track in result["tracks"]}
    # Plant still cuts the overlap and the table span; the table pass keeps table bands.
    assert {"0-1", "1-2", "2-3"} <= {
        segment["label"]
        for track in result["tracks"]
        for segment in track["segments"]
        if segment["relation"] == "band"
    }
    assert any("→" in summary for summary in summaries)

    shifted = client.post(
        "/api/solve",
        json={
            "scene": "blocks",
            "depths": {"plant": 3, "table": 1, "slippers": 1, "picture": 2},
            "stroke": [[660, 112], [520, 300], [300, 320]],
        },
    )
    assert shifted.status_code == 200
    assert {track["summary"] for track in shifted.json()["tracks"]} != {
        track["summary"] for track in result["tracks"]
    }

    exported = client.post(
        "/api/scenes/blocks/export",
        json={"depths": {"plant": 2, "table": 1, "slippers": 1, "picture": 3}},
    )
    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("application/zip")

    imported = client.post(
        "/api/scenes/import",
        files={"file": ("room.zip", io.BytesIO(exported.content), "application/zip")},
        data={"name": "分享客厅"},
    )
    assert imported.status_code == 200
    body = imported.json()
    assert body["name"] == "分享客厅"
    assert {layer["id"]: layer["depth"] for layer in body["layers"]}["plant"] == 2

    # Rename imported scene (syncing folder name) and verify assets load via new URL.
    old_id = body["id"]
    renamed = client.patch(f"/api/scenes/{quote(old_id, safe='')}", json={"name": "新客厅 01"})
    assert renamed.status_code == 200
    renamed_body = renamed.json()
    assert renamed_body["id"] == "新客厅_01"
    assert renamed_body["name"] == "新客厅 01"
    assert (tmp_path / "新客厅_01" / "manifest.json").is_file()
    assert not (tmp_path / old_id).exists()
    plant_url = next(layer["image_url"] for layer in renamed_body["layers"] if layer["id"] == "plant")
    assert client.get(plant_url).status_code == 200

    # Duplicate rename fails with 400.
    dup = client.patch(f"/api/scenes/{quote('新客厅_01', safe='')}", json={"name": "blocks"})
    assert dup.status_code == 400

    # Delete renamed scene and confirm 404 afterwards.
    deleted = client.delete(f"/api/scenes/{quote('新客厅_01', safe='')}")
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": "新客厅_01"}
    assert not (tmp_path / "新客厅_01").exists()
    assert client.get(f"/api/scenes/{quote('新客厅_01', safe='')}").status_code == 404
    assert client.delete("/api/scenes/missing").status_code == 404

    # Scene graph 3-format exports (matrix, triplets, overlay PNG)
    mat_resp = client.post(
        "/api/scenes/blocks/graph/export",
        json={"format": "matrix", "scope": "global", "include_depth_levels": False},
    )
    assert mat_resp.status_code == 200
    mat_json = mat_resp.json()
    assert mat_json["format"] == "matrix"
    assert "| 行 \\ 列 |" in mat_json["text"]
    assert mat_json["filename"].endswith(".md")

    trip_resp = client.post(
        "/api/scenes/blocks/graph/export",
        json={
            "format": "triplets",
            "scope": "local",
            "stroke": [[660, 112], [520, 300]],
            "include_depth_levels": True,
        },
    )
    assert trip_resp.status_code == 200
    trip_json = trip_resp.json()
    assert trip_json["format"] == "triplets"
    assert "(d=" in trip_json["text"]

    for base_style in ("orig", "mask"):
        ov_resp = client.post(
            "/api/scenes/blocks/graph/export",
            json={
                "format": "overlay",
                "scope": "local",
                "base_style": base_style,
                "stroke": [[660, 112], [520, 300]],
                "with_stroke": True,
            },
        )
        assert ov_resp.status_code == 200
        assert ov_resp.headers["content-type"].startswith("image/png")
        assert len(ov_resp.content) > 200
