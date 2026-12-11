"""API behaviour that needs no database: health, request IDs, errors, CORS, docs exposure."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import make_production_settings, make_settings

PROBLEM_JSON = "application/problem+json"


def test_health_ok(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": "0.1.0"}


def test_request_id_generated(client: TestClient) -> None:
    request_id = client.get("/health").headers["X-Request-ID"]
    assert len(request_id) == 32
    assert all(c in "0123456789abcdef" for c in request_id)


def test_safe_request_id_echoed(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Request-ID": "trace-abc_123.x"})
    assert response.headers["X-Request-ID"] == "trace-abc_123.x"


def test_unsafe_request_id_replaced(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Request-ID": "x" * 65})
    assert response.headers["X-Request-ID"] != "x" * 65
    response = client.get("/health", headers={"X-Request-ID": "a;b<script>"})
    assert response.headers["X-Request-ID"] != "a;b<script>"


def test_unknown_route_returns_problem_json(client: TestClient) -> None:
    response = client.get("/does-not-exist")
    assert response.status_code == 404
    assert response.headers["content-type"] == PROBLEM_JSON
    body = response.json()
    assert body["status"] == 404
    assert body["title"] == "Not Found"
    assert body["request_id"] == response.headers["X-Request-ID"]


def _app_with_test_routes() -> FastAPI:
    app = create_app(make_settings())

    @app.get("/_test/number")
    async def number(n: int) -> dict[str, int]:
        return {"n": n}

    @app.get("/_test/crash")
    async def crash() -> None:
        raise RuntimeError("secret internal detail: password=hunter2")

    return app


def test_validation_error_format() -> None:
    with TestClient(_app_with_test_routes()) as client:
        response = client.get("/_test/number", params={"n": "not-a-number"})
    assert response.status_code == 422
    assert response.headers["content-type"] == PROBLEM_JSON
    body = response.json()
    assert body["title"] == "Validation error"
    assert body["errors"][0]["loc"] == ["query", "n"]


def test_unhandled_error_hides_internals() -> None:
    with TestClient(_app_with_test_routes(), raise_server_exceptions=False) as client:
        response = client.get("/_test/crash")
    assert response.status_code == 500
    assert response.headers["content-type"] == PROBLEM_JSON
    assert "hunter2" not in response.text
    assert "RuntimeError" not in response.text
    assert response.json()["request_id"] == response.headers["X-Request-ID"]


def test_ready_reports_unreachable_database(client: TestClient) -> None:
    response = client.get("/ready")
    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checks": {"database": "error", "qdrant": "error"},
    }


def test_ready_checks_the_files_database_when_it_is_used() -> None:
    from app.main import create_app
    from tests.conftest import make_production_settings
    from tests.fakes import FakeEmbedder

    app = create_app(make_production_settings(), embedder=FakeEmbedder())
    with TestClient(app, raise_server_exceptions=False) as api:
        response = api.get("/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["files"] == "error"


def test_cors_allows_configured_origin_only(client: TestClient) -> None:
    preflight = {"Access-Control-Request-Method": "POST"}
    allowed = client.options("/health", headers={"Origin": "http://localhost:3000", **preflight})
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:3000"
    denied = client.options("/health", headers={"Origin": "https://evil.example", **preflight})
    assert "access-control-allow-origin" not in denied.headers


def test_docs_hidden_in_production() -> None:
    with TestClient(create_app(make_production_settings())) as client:
        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404
        assert client.get("/health").status_code == 200


def test_docs_available_locally(client: TestClient) -> None:
    assert client.get("/docs").status_code == 200


def test_peak_memory_is_reported_where_the_platform_has_it(monkeypatch) -> None:
    import sys
    import types

    from app.core import memory

    fake = types.SimpleNamespace(
        RUSAGE_SELF=0, getrusage=lambda _who: types.SimpleNamespace(ru_maxrss=409_600)
    )
    monkeypatch.setitem(sys.modules, "resource", fake)
    monkeypatch.setattr(sys, "platform", "linux")
    assert memory.peak_rss_mb() == 400.0  # Linux: kilobytes
    monkeypatch.setitem(sys.modules, "resource", None)  # import fails, as on Windows
    assert memory.peak_rss_mb() is None
