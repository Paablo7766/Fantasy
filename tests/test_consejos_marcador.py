"""Marcador de creadores contra app. Sin red."""

from datetime import datetime, timezone

from scripts.consejos_marcador import (
    Orden,
    Subasta,
    cesta,
    dinero,
    fallo,
    jornada_siguiente,
    ordenes_app,
    ordenes_creadores,
    ordenes_regla,
    puntos,
    puntos_jornada,
    semana,
)

M = 1_000_000
CIERRE = datetime(2026, 12, 2, 13, tzinfo=timezone.utc).timestamp()


def _s(pid="1", dia="2026-12-02", valor=10 * M, estado="sin_comprador", importe=None, mio=False, n="a"):
    return Subasta(n + pid, pid, dia, CIERRE, valor, valor, True, estado, importe, mio)


def _plan(horas, *acciones):
    return {"stored_at": CIERRE + horas * 3600, "payload": {"acciones": [{"tipo": t, "player_id": p, "euros": e} for t, p, e in acciones]}}


VIDEOS = [{"video_id": f"a{d}", "creator": "a", "published_on": f"2026-12-0{d}"} for d in (1, 2)]


def _pick(video, kind, prima=3 * M):
    return {"video_id": video, "subject_kind": "player", "subject_id": "1", "kind": kind, "premium_max_eur": prima}


def test_la_app_puja_con_el_ultimo_plan_de_antes_del_cierre():
    assert [o.puja for o in ordenes_app([_s()], [_plan(-5, ("PUJA", "1", 11 * M)), _plan(-1, ("PUJA", "1", 12 * M))])] == [12 * M]
    assert ordenes_app([_s()], [_plan(-5, ("PUJA", "1", 11 * M)), _plan(-1, ("PUJA", "2", M))]) == []  # la retiró
    assert ordenes_app([_s()], [_plan(1, ("PUJA", "1", M))]) == []  # posterior al cierre
    assert ordenes_app([_s()], [_plan(-60, ("PUJA", "1", M))]) == []  # caducado
    assert ordenes_app([_s()], [_plan(-1, ("CLAUSULAZO", "1", M))]) == []


def test_se_usa_la_cifra_que_ensena_la_pantalla():
    plan = _plan(-1, ("PUJA", "1", 11 * M))
    plan["payload"]["acciones"][0]["puja_final"] = 13 * M
    assert ordenes_app([_s()], [plan])[0].puja == 13 * M


def test_los_creadores_pujan_valor_mas_prima_y_no_vale_el_video_del_mismo_dia():
    assert [o.puja for o in ordenes_creadores([_s()], VIDEOS, [_pick("a1", "compra")], {})] == [13 * M]
    assert ordenes_creadores([_s()], VIDEOS, [_pick("a2", "compra")], {}) == []


def test_si_cambia_a_venta_ya_no_se_compra():
    picks = [_pick("a1", "compra"), _pick("a2", "venta")]
    assert ordenes_creadores([_s(dia="2026-12-03")], VIDEOS, picks, {}) == []


def test_la_regla_simple_solo_puja_por_lo_que_sube():
    subida = {"2026-12-02": {"1": M, "2": -M, "4": M}}
    assert [(o.subasta.pid, o.puja) for o in ordenes_regla([_s("1"), _s("2"), _s("3"), _s("4", valor=M)], subida)] == [("1", 16 * M)]


def test_cesta_presupuesto_perdidas_y_repetidos():
    ordenes = [
        Orden(_s("1", estado="vendida", importe=20 * M), 20 * M, (0,)),  # empata: la pierde
        Orden(_s("2"), 60 * M, (1,)),
        Orden(_s("3"), 50 * M, (2,)),  # no cabe
        Orden(_s("4"), 40 * M, (3,)),
        Orden(_s("4", dia="2026-12-03", n="b"), 1 * M, (0,)),
        Orden(_s("5", estado=None), 1, (4,)),
        Orden(_s("6", estado="vendida", importe=9 * M, mio=True), 8 * M, (0,)),
    ]
    compras, fuera = cesta(ordenes, 100 * M)
    assert [o.subasta.pid for o in compras] == ["2", "4"]
    assert fuera == {"perdida": 1, "sin dinero": 1, "ya comprado": 1, "sin resultado": 1, "no se sabe": 1}


def test_dinero_descuenta_lo_pagado_y_no_adelanta_lo_abierto():
    precios = {"1": {"2026-12-02": 10 * M, "2026-12-11": 15 * M}}
    assert dinero(Orden(_s(), 12 * M, ()), precios, {"2026-12-02", "2026-12-11"}) == (3 * M, None)
    assert dinero(Orden(_s(), 12 * M, ()), precios, {"2026-12-02", "2026-12-10"}) is None


def test_quien_sale_del_catalogo_se_queda_en_su_ultimo_precio():
    precios = {"1": {"2026-12-02": 10 * M, "2026-12-05": 9 * M}}
    assert dinero(Orden(_s(), 12 * M, ()), precios, {"2026-12-02", "2026-12-11"}) == (-3 * M, None)


def _jug(pid, equipo, pts, pos=2):
    return {"id": pid, "team_id": equipo, "position_id": pos, "status": "ok", "weeks": [{"j": 15, "points": pts}] if pts is not None else []}


def test_puntos_frente_a_su_posicion_y_sin_contar_partidos_pendientes():
    tabla = puntos_jornada([_jug("1", "x", 8), _jug("2", "x", 4), _jug("3", "x", None), _jug("4", "y", None), _jug("5", "x", 20, 3)], 15)
    assert tabla == {"1": ("2", 8.0), "2": ("2", 4.0), "3": ("2", 0.0), "5": ("3", 20.0)}
    assert puntos(Orden(_s("1"), M, ()), tabla, {"2": 9 * M, "3": 11 * M, "5": 10 * M}) == (8.0, 6.0)
    assert puntos(Orden(_s("4"), M, ()), tabla, {}) is None


def test_la_jornada_es_la_siguiente_al_cierre():
    assert jornada_siguiente(CIERRE) == 15
    assert jornada_siguiente(datetime(2030, 1, 1).timestamp()) is None


def test_no_hay_ganador_sin_semanas_ni_con_el_cero_dentro():
    assert fallo([5.0] * 4).startswith("sin ganador")
    assert fallo([5.0, 6.0, 5.5, 6.5, 5.2]) == "ganan los creadores"
    assert fallo([-5.0, -6.0, -5.5, -6.5, -5.2]) == "gana la app"
    assert fallo([5.0, -6.0, 5.0, -6.0, 1.0]).startswith("empate")


def test_la_semana_empieza_en_lunes():
    assert semana("2026-12-27") == "2026-12-21"
