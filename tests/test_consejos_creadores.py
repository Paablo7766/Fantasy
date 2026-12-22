"""Examen de consejos de creadores. Sin red."""

import pytest

from scripts.consejos_creadores import (
    completos,
    dia_de_compra,
    dia_de_venta,
    examinar,
    exceso,
    filas,
    intervalo_t,
    movimientos,
    resumir,
)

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
    assert res["ingenuas"]["compra"]["ganancia"] > grupo["ganancia"]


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


def test_intervalo_t_es_ancho_con_pocos_videos():
    assert intervalo_t([1.0, 3.0]) is None
    bajo, alto = intervalo_t([1.0, 2.0, 3.0])
    assert (bajo, alto) == pytest.approx((2 - 4.303 / 3**0.5, 2 + 4.303 / 3**0.5))


def test_las_estrellas_no_entran_en_las_compras():
    picks = [_pick("200"), _pick("201"), {**_pick("400"), "category": "estrella"}]
    grupos = examinar(_precios(DIAS), "2026-11-11", picks, 9)["grupos"]
    assert grupos["compra"]["n"] == 2
    assert grupos["estrella"]["n"] == 1


def test_las_ventas_se_comparan_con_los_que_mas_bajan():
    res = examinar(_precios(DIAS), "2026-11-11", [_pick("300", "venta"), _pick("301", "venta")], 9)
    # Los dos que menos suben del catálogo son el 0 y el 1.
    assert res["ingenuas"]["venta"]["ganancia"] == pytest.approx(9 * 10_000 / 2)


def _res(n, ganancia, exceso_, ingenua, prima=None, categoria="top"):
    fila = {"tipo": "compra", "categoria": categoria, "prima": prima, "ganancia": ganancia, "exceso": exceso_}
    return {
        "estado": "medido",
        "grupos": {"compra": {"n": n, "suben": n, "ganancia": ganancia, "exceso": exceso_}},
        "ingenuas": {"compra": {"ganancia": ingenua}},
        "detalle": [fila] * n,
    }


def test_el_resumen_pesa_igual_cada_video():
    pendiente = {"estado": "pendiente: hace falta una foto"}
    resumen = resumir([_res(1, 1 * M, 0, 2 * M), _res(99, 4 * M, 3 * M, 3 * M), _res(5, 4 * M, 0, 6 * M), pendiente])
    compra = resumen["tipos"]["compra"]
    assert resumen["videos"] == 3
    assert compra["n"] == 105
    assert compra["ganancia"]["media"] == 3 * M
    assert compra["exceso"]["media"] == 1 * M
    assert compra["ingenua"]["media"] == pytest.approx(-2 * M / 3)
    assert resumen["categorias"]["compra", "top"]["exceso"]["media"] == 1 * M


def test_las_primas_a_valor_de_mercado_no_cuentan():
    resumen = resumir([_res(2, 5 * M, 0, 0, prima=4 * M), _res(3, 5 * M, 0, 0, prima=8 * M), _res(7, 5 * M, 0, 0, prima=M // 2)])
    assert (resumen["primas"]["recuperadas"], resumen["primas"]["n"]) == (2, 5)
    assert resumen["categorias"]["compra", "top"]["n"] == 12


def test_sin_tres_videos_no_hay_categorias():
    assert resumir([_res(4, M, 0, 0), _res(4, M, 0, 0)])["categorias"] == {}


def test_observar_se_guarda_y_no_entra_en_el_examen():
    doc = {"video": {"video_id": "x", "creator": "a", "published_on": DIAS[0]}, "picks": [{**_pick("5", "observar"), "mention": "Uno"}]}
    assert filas(doc, 0.0)[1][0]["kind"] == "observar"
    con = examinar(_precios(DIAS), DIAS[1], [_pick("50"), _pick("60", "observar")], 9)
    assert con["grupos"] == examinar(_precios(DIAS), DIAS[1], [_pick("50")], 9)["grupos"]
