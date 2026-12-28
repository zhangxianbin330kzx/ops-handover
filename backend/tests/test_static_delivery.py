from backend.tests.client import TestClient

from backend.app import main
from backend.app.config import Settings


def test_static_server_exposes_only_frontend_build_and_preserves_api(tmp_path, monkeypatch):
    (tmp_path / "web/dist/assets").mkdir(parents=True)
    (tmp_path / "web/dist/index.html").write_text('<script src="./assets/app.js"></script>')
    (tmp_path / "web/dist/assets/app.js").write_text('window.buildMarker="frontend";')
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend/site_adapters.py").write_text("PRIVATE_ADAPTER_MARKER")
    (tmp_path / ".runtime").mkdir()
    (tmp_path / ".runtime/private.txt").write_text("PRIVATE_RUNTIME_MARKER")
    monkeypatch.setattr(main, "PROJECT", tmp_path)
    settings = Settings(runtime_mode="production", database=tmp_path / "production.sqlite3")
    with TestClient(main.create_app(settings)) as client:
        assert client.get("/").status_code == 200
        assert client.get("/assets/app.js").text == 'window.buildMarker="frontend";'
        response = client.get("/api/health")
        assert response.headers["content-type"].startswith("application/json")
        assert response.json()["runtime_mode"] == "production"
        assert response.json()["frontend_ready"] is True
        for path in ("/backend/site_adapters.py", "/.runtime/private.txt", "/data/sample_inspection.json",
                     "/%2e%2e/backend/site_adapters.py", "/api/not-found",
                     "/assets/../../backend/site_adapters.py",
                     "/assets/%2e%2e/%2e%2e/backend/site_adapters.py",
                     "/%2e%2e%2fbackend%2fsite_adapters.py",
                     "/assets/%2e%2e%5c%2e%2e%5cbackend%5csite_adapters.py",
                     "/%00", "/assets/%00.js"):
            response = client.get(path)
            assert response.status_code == 404, path
            assert response.json()["error"]["code"] == "HTTP_404"
            assert "PRIVATE_" not in response.text

        response = client.request("POST", "/api/health")
        assert response.status_code == 405
        assert response.json()["error"]["code"] == "HTTP_405"
        assert "GET" in response.headers["Allow"]


def test_static_server_does_not_follow_a_symlink_outside_the_frontend_build(tmp_path, monkeypatch):
    static = tmp_path / "web/dist"
    static.mkdir(parents=True)
    (static / "index.html").write_text("frontend")
    private = tmp_path / "private.txt"
    private.write_text("PRIVATE_SYMLINK_TARGET")
    (static / "linked.txt").symlink_to(private)
    monkeypatch.setattr(main, "PROJECT", tmp_path)
    with TestClient(main.create_app(Settings(database=tmp_path / "demo.sqlite3"))) as client:
        response = client.get("/linked.txt")
        assert response.status_code == 404
        assert "PRIVATE_SYMLINK_TARGET" not in response.text


def test_api_can_report_missing_frontend_without_serving_source(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "PROJECT", tmp_path)
    with TestClient(main.create_app(Settings(database=tmp_path / "demo.sqlite3"))) as client:
        assert client.get("/api/health").json()["frontend_ready"] is False
        assert client.get("/").status_code == 404
