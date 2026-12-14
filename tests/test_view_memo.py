"""Memo por foto de plan, once, plantillas y necesidades (``server._view_memo``)."""

from __future__ import annotations

import threading

import server


def _reset() -> None:
    with server._PHOTO_MEMO_LOCK:
        server._VIEW_MEMO.clear()
        server._VIEW_MEMO_FLIGHT.clear()
        server._VIEW_MEMO_REBUILD.clear()


def test_misma_foto_no_recalcula(monkeypatch) -> None:
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    _reset()
    calls: list[int] = []

    def build() -> dict:
        calls.append(1)
        return {"ok": True, "n": len(calls)}

    board = {"last_updated": "2026-12-14T18:31:51Z"}
    first = server._view_memo("plan", None, board, build)
    first["photo_age_seconds"] = 5  # el llamador añade campos sin tocar lo guardado
    second = server._view_memo("plan", None, board, build)
    assert calls == [1]
    assert "photo_age_seconds" not in second
    # Foto nueva: se recalcula y la vieja se suelta.
    server._view_memo("plan", None, {"last_updated": "2026-12-15T09:00:00Z"}, build)
    assert len(calls) == 2
    assert sum(1 for key in server._VIEW_MEMO if key[0] == "plan") == 1
    _reset()


def test_no_guarda_errores(monkeypatch) -> None:
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    _reset()
    calls: list[int] = []

    def build() -> dict:
        calls.append(1)
        return {"ok": False}

    board = {"last_updated": "x"}
    server._view_memo("needs", None, board, build)
    server._view_memo("needs", None, board, build)
    assert len(calls) == 2
    _reset()


def test_caducado_sirve_lo_guardado_y_renueva_por_detras(monkeypatch) -> None:
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(server, "VIEW_MEMO_MAX_AGE_SECONDS", -1.0)
    _reset()
    done = threading.Event()
    calls: list[int] = []

    def build() -> dict:
        calls.append(1)
        if len(calls) > 1:
            done.set()
        return {"ok": True, "n": len(calls)}

    board = {"last_updated": "y"}
    assert server._view_memo("optimize", None, board, build)["n"] == 1
    # Caducado: responde al instante con lo guardado y recalcula en otro hilo.
    assert server._view_memo("optimize", None, board, build)["n"] == 1
    assert done.wait(10)
    for _ in range(100):
        if not server._VIEW_MEMO_REBUILD:
            break
        threading.Event().wait(0.02)
    assert server._VIEW_MEMO[("optimize", server._league(None), "y", None)][1]["n"] == 2
    _reset()
