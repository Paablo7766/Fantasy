"""Examen de consejos de creadores. Sin red."""

import pytest

from scripts.consejos_creadores import completos, dia_de_compra, dia_de_venta, examinar, exceso, filas, movimientos

M = 1_000_000


def _precios(dias, n=420):
    """El jugador i vale 10 M más i·0,1 y sube i·10.000 al día."""
    return {str(i): {d: 10 * M + i * 100_000 + k * i * 10_000 for k, d in enumerate(dias)} for i in range(n)}


DIAS = [f"2026-11-{d:02d}" for d in range(10, 25)]


def _pick(pid, kind="compra"):
    return {"subject_kind": "player", "subject_id": pid, "kind": kind}


def test_espera_al_primer_dia_con_catalogo_completo():
    dias = completos(_precios(DIAS))
    # El 10 no vale: falta una foto anterior para saber cuánto subía.
    assert dia_de_compra(dias, "2026-11-09") == ("2026-11-10", "2026-11-11")
    assert dia_de_compra(dias, "2026-10-01") is None


def test_un_dia_sin_foto_no_tumba_el_examen():
    dias = completos(_precios([d for d in DIAS if d not in ("2026-11-14", "2026-11-21")]))
    assert dia_de_compra(dias, "2026-11-15") == ("2026-11-13", "2026-11-15")
    assert dia_de_venta(dias, "2026-11-12", 9) == "2026-11-22"


def test_la_subida_se_reparte_entre_los_dias_sin_foto():
    mov = movimientos(_precios(["2026-11-13", "2026-11-14", "2026-11-15", "2026-11-24"]), "2026-11-13", "2026-11-15", "2026-11-24")
    assert mov["100"][0] == 100 * 10_000


def test_sin_precio_de_salida_queda_pendiente():
    res = examinar(_precios(DIAS), "2026-11-20", [_pick("5")], 9)
    assert res["estado"].startswith("pendiente")


def test_quien_solo_sigue_la_tendencia_no_tiene_exceso():
    precios = _precios(DIAS)
    res = examinar(precios, "2026-11-11", [_pick(str(i)) for i in range(200, 220)], 9)
    grupo = res["grupos"]["compra"]
    assert grupo["suben"] == grupo["n"] == 20
    assert abs(grupo["exceso"]) < 50_000
    assert res["ingenua"]["ganancia"] > grupo["ganancia"]


def test_el_acierto_propio_si_cuenta_como_exceso():
    precios = _precios(DIAS)
    precios["200"]["2026-11-20"] += 5 * M
    mov = movimientos(precios, "2026-11-10", "2026-11-11", "2026-11-20")
    assert exceso(mov, "200") == pytest.approx(5 * M, abs=50_000)


def _doc(*picks):
    return {"video": {"video_id": "v", "creator": "c", "published_on": "2026-12-21"}, "picks": list(picks)}


def test_filas_convierte_primas_a_euros():
    _, picks = filas(_doc({"subject_id": 7, "mention": "Fermín", "kind": "compra", "premium_max_meur": 16.5}), 1.0)
    assert picks[0]["premium_max_eur"] == 16_500_000
    assert picks[0]["premium_min_eur"] is None


@pytest.mark.parametrize(
    "picks",
    [
        [{"subject_id": "", "mention": "Rafiña", "kind": "compra"}],
        [{"subject_id": "7", "mention": "a", "kind": "oro"}],
        [{"subject_id": "7", "mention": "a", "kind": "compra"}, {"subject_id": 7, "mention": "b", "kind": "venta"}],
        [{"subject_id": "7", "mention": "a", "kind": "compra", "premium_min_meur": 9, "premium_max_meur": 7}],
    ],
)
def test_filas_rechaza_lo_dudoso(picks):
    with pytest.raises(ValueError):
        filas(_doc(*picks), 1.0)
