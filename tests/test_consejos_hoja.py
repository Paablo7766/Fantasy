"""Hoja de los creadores. Sin red."""

from scripts.consejos_hoja import buscar, equipos, subidas, tope_prima, veredicto, vigentes

M = 1_000_000
VIDEOS = [
    {"video_id": "a1", "creator": "a", "published_on": "2026-12-14"},
    {"video_id": "a2", "creator": "a", "published_on": "2026-12-21"},
    {"video_id": "b1", "creator": "b", "published_on": "2026-12-22"},
    {"video_id": "c1", "creator": "c", "published_on": "2026-12-01"},
]


def _pick(video, sujeto, kind, clase="player", **extra):
    return {"video_id": video, "subject_kind": clase, "subject_id": sujeto, "mention": sujeto, "kind": kind, **extra}


def _ops(*tipos):
    return {str(i): {"kind": t} for i, t in enumerate(tipos)}


def test_manda_lo_ultimo_de_cada_creador_y_se_marca_el_cambio():
    picks = [_pick("a2", "1", "venta"), _pick("a1", "1", "compra"), _pick("b1", "1", "compra")]
    ops = vigentes(VIDEOS, picks, "2026-12-22", 10)[("player", "1")]
    assert (ops["a"]["kind"], ops["a"]["antes"]) == ("venta", "compra")
    assert (ops["b"]["kind"], ops["b"]["antes"]) == ("compra", None)


def test_el_consejo_de_mercado_caduca_y_el_calendario_aguanta():
    picks = [_pick("a1", "1", "compra"), _pick("c1", "Betis", "equipo", "club")]
    assert set(vigentes(VIDEOS, picks, "2026-12-22", 7)) == {("club", "Betis")}
    assert ("player", "1") in vigentes(VIDEOS, picks, "2026-12-21", 7)


def test_un_video_posterior_a_la_fecha_no_cuenta():
    assert vigentes(VIDEOS, [_pick("b1", "1", "compra")], "2026-12-21", 7) == {}


def test_veredicto():
    assert veredicto(_ops("compra", "compra")) == "compra"
    assert veredicto(_ops("compra", "observar")) == "compra dudosa"
    assert veredicto(_ops("compra", "evitar")) == "chocan"
    assert veredicto(_ops("venta", "observar")) == "venta"
    assert veredicto(_ops("observar")) == "observar"


def test_la_prima_es_la_menor_de_las_suyas_y_bajando_no_se_recupera_nada():
    ops = {"a": {"kind": "compra", "premium_max_eur": 12 * M}, "b": {"kind": "compra", "premium_max_eur": 9 * M}}
    assert tope_prima(ops, M) == (9 * M, 6 * M)
    assert tope_prima(ops, -M) == (9 * M, 0)
    assert tope_prima(_ops("compra"), 0)[0] is None


def test_la_subida_se_reparte_entre_los_dias_sin_foto():
    precios = {str(i): {"2026-12-19": 10 * M, "2026-12-21": 12 * M} for i in range(400)}
    precios["0"]["2026-12-20"] = 50 * M  # foto a medias: no cuenta
    assert subidas(precios)["0"] == (12 * M, M)


def test_el_cambio_se_ve_aunque_lo_anterior_haya_caducado():
    picks = [_pick("a1", "1", "compra"), _pick("a2", "1", "venta")]
    ops = vigentes(VIDEOS, picks, "2026-12-22", 7)[("player", "1")]
    assert (ops["a"]["kind"], ops["a"]["antes"]) == ("venta", "compra")


def test_equipos_manda_el_calendario_y_las_ventas_no_lo_tapan():
    vig = {
        ("club", "Celta"): {"d": {"kind": "equipo", "predicted_points": 10, "category": "tres en casa"}},
        ("club", "Betis"): {"d": {"kind": "equipo", "predicted_points": 10}},
        ("club", "Málaga"): {"d": {"kind": "equipo", "predicted_points": 1}},
        ("player", "1"): _ops("compra"),
        ("player", "2"): _ops("venta"),
        ("player", "3"): _ops("compra", "venta"),
        ("player", "4"): _ops("venta"),
        ("player", "5"): _ops("venta"),
    }
    clubes = {"1": "Celta de Vigo", "2": "Málaga CF", "3": "Celta de Vigo", "4": "Celta", "5": "Celta"}
    tabla = {f["club"]: f for f in equipos(vig, clubes)}
    celta = tabla["celta"]
    assert (celta["compras"], celta["dudas"], len(celta["ventas"])) == (["1"], ["3"], 2)
    assert (celta["lectura"], celta["nota"]) == ("apostar", "tres en casa")
    assert tabla["betis"]["lectura"].startswith("buen calendario")
    assert tabla["malaga"]["lectura"] == "evitar"


def test_buscar_da_todos_los_homonimos_y_no_adivina():
    libreta = {"1": ("I. Romero", "Levante"), "2": ("Cuti Romero", "Atlético"), "3": ("Niño", "Málaga")}
    assert [x[0] for x in buscar("romero", libreta)] == ["1", "2"]
    assert [x[0] for x in buscar(" nino", libreta)] == ["3"]
    assert buscar("rafiña", libreta) == buscar(" ", libreta) == []
