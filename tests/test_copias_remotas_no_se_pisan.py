"""Un fallo al leer Supabase no puede borrar el histórico ni las cláusulas guardadas."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from toolbox import caja_rival, history_remote, snapshot_remote
from toolbox.cache import LocalSupabase
from toolbox.rival_intel import LedgerAuditor


@pytest.fixture
def remoto(tmp_path, monkeypatch):
    """Supabase de mentira. ``remoto["cae"]`` hace fallar solo las lecturas."""
    estado = {"cae": False}
    almacen = LocalSupabase(tmp_path / "remoto")

    class Tabla:
        def __init__(self, nombre):
            self.real = almacen.table(nombre)

        def select(self, *args, **kwargs):
            if estado["cae"]:
                raise ConnectionError("sin red")
            return self.real.select(*args, **kwargs)

        def upsert(self, *args, **kwargs):
            return self.real.upsert(*args, **kwargs)

    snapshot_remote._reset_for_tests()
    monkeypatch.setattr(snapshot_remote, "_client_factory", lambda: type("C", (), {"table": staticmethod(Tabla)})())
    yield estado
    snapshot_remote._reset_for_tests()


# ── Histórico del xP ─────────────────────────────────────────────────────


def _base(path: Path, *jornadas: str) -> Path:
    conn = sqlite3.connect(path)
    conn.execute(
        "create table matchday_snapshots (jornada_id text not null, player_id text not null,"
        " expected_points real, stored_at real not null, actual_points real, primary key (jornada_id, player_id))"
    )
    conn.executemany("insert into matchday_snapshots values (?, '1', 3.0, 1.0, null)", [(j,) for j in jornadas])
    conn.commit()
    conn.close()
    return path


def _jornadas() -> list[str]:
    tabla = snapshot_remote.load_or_raise(history_remote.KIND, history_remote.KEY)["value"]["matchday_snapshots"]
    return sorted(row[tabla["columns"].index("jornada_id")] for row in tabla["rows"])


def test_el_historico_no_se_pisa_y_lo_local_sube_en_la_siguiente(remoto, tmp_path) -> None:
    assert history_remote.push(_base(tmp_path / "a.sqlite", "12", "13"))
    nuevo = _base(tmp_path / "b.sqlite", "14")  # despliegue: disco casi vacío
    remoto["cae"] = True
    assert history_remote.push(nuevo) is False
    remoto["cae"] = False
    assert _jornadas() == ["12", "13"]
    assert history_remote.push(nuevo)
    assert _jornadas() == ["12", "13", "14"]


# ── Cláusulas ────────────────────────────────────────────────────────────


def _guardar(path: Path, dia: int, clausula: int = 100) -> dict:
    plantilla = {"squads": [{"team_id": "t", "players": [{"player_id": "1", "buyout_clause": clausula, "market_value": 90}]}]}
    momento = datetime(2026, 12, dia, 12, tzinfo=timezone.utc)
    return LedgerAuditor(snapshot_path=path).save_clause_snapshot(plantilla, now=momento, keep_existing=True)


def _dias() -> list[str]:
    return sorted(snapshot_remote.load_or_raise(caja_rival.REMOTO_KIND, caja_rival.REMOTO_CLAVE)["value"]["days"])


def test_las_clausulas_no_se_pisan_y_el_dia_se_sube_despues(remoto, tmp_path) -> None:
    assert _guardar(tmp_path / "a.json", 20)["ok"]
    assert _guardar(tmp_path / "a.json", 21)["ok"]
    remoto["cae"] = True
    assert _guardar(tmp_path / "b.json", 22)["ok"]  # disco nuevo y sin lectura
    remoto["cae"] = False
    snapshot_remote._last_miss.clear()
    assert _dias() == ["2026-12-20", "2026-12-21"]
    assert _guardar(tmp_path / "b.json", 22)["skipped"]  # el día ya está en local, pero no arriba
    assert _dias() == ["2026-12-20", "2026-12-21", "2026-12-22"]


def test_publicar_conserva_los_valores_y_manda_lo_que_se_publica(remoto) -> None:
    uno = {"version": 2, "days": {"2026-12-20": {"t": {"1": 100}}}, "values": {"2026-12-20": {"1": 90}}}
    dos = {"version": 2, "days": {"2026-12-20": {"t": {"1": 120}}, "2026-12-21": {"t": {"1": 130}}}, "values": {}}
    assert caja_rival.publicar_remoto(uno) and caja_rival.publicar_remoto(dos)
    valor = caja_rival.leer_remoto()
    assert valor["days"] == dos["days"]
    assert valor["values"] == uno["values"]


def test_sin_supabase_no_se_publica(monkeypatch) -> None:
    monkeypatch.setattr(snapshot_remote, "enabled", lambda: False)
    assert caja_rival.publicar_remoto({"days": {}, "values": {}}) is False
