"""El cuaderno añade planes distintos y deja quieto el once después del saque."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from toolbox import consejo_log, snapshot_remote
from toolbox.consejo_log import consejo_de, registrar, segunda_oferta

ANTES = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)
DESPUES = datetime(2026, 11, 21, 12, 0, tzinfo=timezone.utc)


def _plan(cifra: int = 1_000_000) -> dict:
    return {
        "mejora_puntos_jornada": 3.5,
        "once": [{"player_id": "1", "nombre": "Uno", "position": "DEL"}],
        "acciones": [
            {
                "tipo": "PUJA",
                "player_id": "9",
                "nombre": "Nueve",
                "posicion": "DEL",
                "momento": "hoy",
                "euros": cifra,
                "puja_final": cifra,
                "p_ganar_por_valor": 0.42,
            }
        ],
        "reservas": [{"player_id": "8", "nombre": "Ocho", "reserva_de": "Nueve", "euros": 800_000}],
    }


def _once() -> dict:
    return {"xi": [{"player_id": str(i), "nickname": f"J{i}", "position": "MC"} for i in range(11)]}


def _cierre(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.execute(
        "create table pre_lock_snapshots (season text, jornada integer, kickoff text, stored_at real, payload text)"
    )
    conn.execute(
        "insert into pre_lock_snapshots values ('2026/27', 13, '2026-11-20T20:00:00+00:00', 1, '{}')"
    )
    conn.commit()
    conn.close()


def test_segunda_oferta_no_se_inventa() -> None:
    vacio = segunda_oferta([{"player_id": "1", "bid_count": 3}])
    assert vacio["segundas"] == []
    assert vacio["nota"] is not None
    con_datos = segunda_oferta(
        [{"player_id": "1", "market_id": "m", "bids": [{"amount": 12}, {"amount": 10}, {"amount": 9}]}]
    )
    assert con_datos["segundas"] == [
        {"player_id": "1", "market_id": "m", "primera_eur": 12, "segunda_eur": 10}
    ]


def test_el_plan_guarda_cifra_reserva_y_probabilidad() -> None:
    cuerpo = consejo_de(_plan())
    accion = cuerpo["acciones"][0]
    assert accion["puja_final"] == 1_000_000
    assert accion["p_ganar"] == 0.42
    assert cuerpo["reservas"][0]["euros"] == 800_000


def test_el_mismo_plan_no_pisa_y_otro_del_mismo_dia_se_añade(tmp_path: Path) -> None:
    db = tmp_path / "c.sqlite"
    _cierre(db)
    enviados: list[dict] = []
    primero = registrar("L", _plan(), payload={"saved_lineup": _once()}, now=ANTES, db_path=db, remote=enviados.append)
    segundo = registrar("L", _plan(), payload={"saved_lineup": _once()}, now=ANTES, db_path=db, remote=enviados.append)
    tercero = registrar(
        "L", _plan(1_200_000), payload={"saved_lineup": _once()}, now=ANTES, db_path=db, remote=enviados.append
    )
    assert primero["plan"] is True
    assert segundo["plan"] is False
    assert tercero["plan"] is True
    conn = sqlite3.connect(db)
    filas = conn.execute("select day, payload from consejo_eventos where kind = 'plan' order by id").fetchall()
    assert len(filas) == 2
    assert filas[0][0] == filas[1][0] == "2026-11-15"
    cifras = [json.loads(raw)["acciones"][0]["puja_final"] for _, raw in filas]
    assert cifras == [1_000_000, 1_200_000]
    assert len(enviados) == 2


def test_el_once_se_reescribe_antes_del_saque_y_despues_no(tmp_path: Path) -> None:
    db = tmp_path / "c.sqlite"
    _cierre(db)
    once = _once()
    registrar("L", _plan(), payload={"saved_lineup": once}, now=ANTES, db_path=db, remote=False)
    once["xi"][0]["player_id"] = "cambiado"
    mas_tarde = datetime(2026, 11, 16, 12, 0, tzinfo=timezone.utc)
    escrito = registrar("L", _plan(), payload={"saved_lineup": once}, now=mas_tarde, db_path=db, remote=False)
    assert escrito["xi"] is True
    tarde = registrar("L", _plan(), payload={"saved_lineup": _once()}, now=DESPUES, db_path=db, remote=False)
    assert tarde["xi"] is False
    conn = sqlite3.connect(db)
    raw = conn.execute("select payload from consejo_eventos where kind = 'xi'").fetchone()[0]
    cuerpo = json.loads(raw)
    assert cuerpo["jornada"] == 13
    assert cuerpo["xi"][0]["player_id"] == "cambiado"


# ── Copia en Supabase cuando faltan las tablas ───────────────────────────


class _Tabla:
    """Lo justo de Supabase: una fila por clave, con fallos a voluntad."""

    def __init__(self, base: "_Base") -> None:
        self.base = base
        self.fila: dict | None = None

    def select(self, *_a):
        return self

    def eq(self, _col, clave):
        self.clave = clave
        return self

    def upsert(self, fila, **_kw):
        self.fila = fila
        return self

    def execute(self):
        if self.fila is not None:
            if self.base.falla_escritura:
                raise ConnectionError("sin red")
            self.base.filas[self.fila["key"]] = self.fila["payload"]
            return type("R", (), {"data": []})
        if self.base.falla_lectura:
            raise ConnectionError("sin red")
        payload = self.base.filas.get(self.clave)
        return type("R", (), {"data": [{"payload": payload}] if payload is not None else []})


class _Base:
    def __init__(self) -> None:
        self.filas: dict[str, str] = {}
        self.falla_lectura = self.falla_escritura = False

    def table(self, _nombre):
        return _Tabla(self)


@pytest.fixture
def base(monkeypatch):
    fake = _Base()
    snapshot_remote._reset_for_tests()
    monkeypatch.setattr(snapshot_remote, "_client_factory", lambda: fake)
    monkeypatch.setattr(consejo_log, "_pendientes", [])
    yield fake
    snapshot_remote._reset_for_tests()


def _evento(huella: str) -> dict:
    return {"league_id": "1", "day": "2026-12-22", "kind": "plan", "fingerprint": huella, "stored_at": 1.0, "payload": {}}


def _huellas(base: _Base) -> list[str]:
    return [p["fingerprint"] for p in snapshot_remote._unpack(base.filas["advice:journal"])["value"]["planes"]]


def test_un_fallo_de_lectura_no_borra_el_diario_y_el_consejo_se_sube_despues(base) -> None:
    consejo_log._push_blob([_evento("a")])
    consejo_log._push_blob([_evento("b")])
    base.falla_lectura = True
    consejo_log._push_blob([_evento("c")])
    assert _huellas(base) == ["a", "b"]
    base.falla_lectura = False
    consejo_log._push_blob([_evento("d")])  # sin esperar los 30 s de la lectura normal
    assert _huellas(base) == ["a", "b", "c", "d"]


def test_un_fallo_reciente_de_otra_lectura_tampoco_lo_borra(base) -> None:
    consejo_log._push_blob([_evento("a")])
    base.falla_lectura = True
    assert snapshot_remote.load("advice", "journal") is None
    base.falla_lectura = False
    consejo_log._push_blob([_evento("b")])
    assert _huellas(base) == ["a", "b"]


def test_una_copia_ilegible_no_se_pisa(base) -> None:
    base.filas["advice:journal"] = "esto no es una copia"
    consejo_log._push_blob([_evento("a")])
    assert base.filas["advice:journal"] == "esto no es una copia"


def test_si_falla_la_escritura_se_reintenta_con_el_siguiente(base) -> None:
    base.falla_escritura = True
    consejo_log._push_blob([_evento("a")])
    base.falla_escritura = False
    consejo_log._push_blob([_evento("b")])
    assert _huellas(base) == ["a", "b"]
    assert consejo_log._pendientes == []
