import logging

from app import _run_uvicorn_with_host_fallback


def test_run_uvicorn_retries_localhost_when_bind_fails(caplog):
    attempted_hosts = []

    def fake_run(app_path, host, port, reload, ssl_keyfile=None, ssl_certfile=None):
        attempted_hosts.append(host)
        if host == "0.0.0.0":
            raise SystemExit(1)

    with caplog.at_level(logging.WARNING):
        _run_uvicorn_with_host_fallback(
            app_path="app:app",
            host="0.0.0.0",
            port=8000,
            reload=False,
            ssl_keyfile=None,
            ssl_certfile=None,
            run_func=fake_run,
        )

    assert attempted_hosts == ["0.0.0.0", "127.0.0.1"]
    assert "retrying with 127.0.0.1" in caplog.text.lower()
