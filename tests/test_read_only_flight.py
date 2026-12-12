"""Las lecturas GET comparten cálculo y las pesadas no pasan de dos a la vez."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import server


def test_peticiones_iguales_simultaneas_comparten_un_calculo():
    calls = []
    release = threading.Event()

    def api_lectura_de_prueba(league: str | None = None):
        calls.append(league)
        release.wait(5)
        return {"league": league}

    view = server._read_only(api_lectura_de_prueba)
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(view, "7"), pool.submit(view, league="7"), pool.submit(view, "7")]
        time.sleep(0.3)
        release.set()
        results = [future.result(timeout=5) for future in futures]
    assert calls == ["7"]
    assert all(result == {"league": "7"} for result in results)


def test_parametros_distintos_no_se_mezclan():
    def api_lectura_de_prueba_2(league: str | None = None):
        return {"league": league}

    view = server._read_only(api_lectura_de_prueba_2)
    assert view("1") == {"league": "1"}
    assert view("2") == {"league": "2"}


def test_el_error_llega_a_quien_esperaba():
    release = threading.Event()

    def api_lectura_que_falla(league: str | None = None):
        release.wait(5)
        raise ValueError("roto")

    view = server._read_only(api_lectura_que_falla)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(view, None), pool.submit(view, None)]
        time.sleep(0.3)
        release.set()
        for future in futures:
            try:
                future.result(timeout=5)
            except ValueError:
                pass
            else:  # pragma: no cover
                raise AssertionError("debía fallar")
    # Terminado el vuelo, la siguiente petición vuelve a calcular.
    release.set()
    try:
        view(None)
    except ValueError:
        pass


def test_pantallas_pesadas_como_mucho_dos_a_la_vez():
    active = 0
    peak = 0
    lock = threading.Lock()

    def api_trends(league: str | None = None):  # nombre de una vista pesada
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.2)
        with lock:
            active -= 1
        return {"league": league}

    view = server._read_only(api_trends)
    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(view, ["a", "b", "c", "d", "e"]))
    assert [result["league"] for result in results] == ["a", "b", "c", "d", "e"]
    assert peak == 2


def test_vigilante_de_memoria_deja_rastro_y_suelta(monkeypatch):
    saved = []
    trims = []
    monkeypatch.setattr(server, "memory_status", lambda: {"rss_mb": 420, "container_mb": 450, "limit_mb": 512})
    monkeypatch.setattr(server, "release_memory", lambda: trims.append(1) or True)
    monkeypatch.setattr(server.snapshot_remote, "enabled", lambda: True)
    monkeypatch.setattr(server.snapshot_remote, "save", lambda kind, league, env: saved.append((kind, env)) or True)
    level = server._memory_watch_once(0)
    assert level == 450 and len(trims) == 1
    assert saved[0][0] == "memory-alarm"
    assert "views" in saved[0][1]["value"]
    # Mismo nivel: suelta otra vez pero no repite la marca.
    assert server._memory_watch_once(level) == 450
    assert len(saved) == 1 and len(trims) == 2


def test_vigilante_de_memoria_no_hace_nada_por_debajo(monkeypatch):
    monkeypatch.setattr(server, "memory_status", lambda: {"rss_mb": 200, "container_mb": 220, "limit_mb": 512})
    monkeypatch.setattr(server, "release_memory", lambda: (_ for _ in ()).throw(AssertionError("no")))
    assert server._memory_watch_once(0) == 0
    assert server._memory_watch_once(450) == 0
