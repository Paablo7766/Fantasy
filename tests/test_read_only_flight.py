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
