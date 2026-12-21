"""Examen en puntos de alineaciones recomendadas. Datos sintéticos, sin red."""

from collections import Counter
from datetime import timedelta

import pytest

from scripts.consejos_puntos import (
    Jornada,
    examinar,
    media_previa,
    mejores,
    parecidos_precio,
    parecidos_xp,
    resumir,
    saque,
    xp_previo,
)


def _pick(pid, category="liga"):
    return {"player_id": pid, "name": f"Jugador {pid}", "category": category}


def _jornada(**kw):
    """Diez jugadores de la misma posición: el i tiene xP i/10 y puntúa i."""
    base = {
        "puntos": {str(i): float(i) for i in range(10)},
        "posicion": {str(i): "3" for i in range(10)},
        "xp": {str(i): i / 10 for i in range(10)},
        "horas": {str(i): 10.0 for i in range(10)},
        "media": {str(i): float(i) for i in range(10)},
    }
    return Jornada(13, **{**base, **kw})


def _ts(jornada, horas):
    return (saque(jornada) - timedelta(hours=horas)).timestamp()


def test_xp_previo_usa_la_ultima_fila_anterior_al_saque():
    kickoff = saque(13).isoformat()
    filas = [
        ("13", "1", 3.0, kickoff, _ts(13, 50)),
        ("13", "1", 4.0, kickoff, _ts(13, 5)),
        ("13", "1", 9.0, kickoff, _ts(13, -1)),  # guardada con la jornada empezada
    ]
    assert xp_previo(filas, 13, saque(13)) == {"1": (4.0, pytest.approx(5.0))}


def test_xp_previo_descarta_otra_jornada_y_filas_viejas():
    otra = (saque(13) + timedelta(days=7)).isoformat()
    filas = [
        ("13", "1", 5.0, otra, _ts(13, 5)),  # etiqueta buena, saque de otra jornada
        ("14", "2", 5.0, None, _ts(13, 5)),  # sin saque manda la etiqueta
        ("13", "3", 5.0, None, _ts(13, 5)),
        ("13", "4", 5.0, None, _ts(13, 24 * 8)),
        ("12", "5", 5.0, saque(13).isoformat(), _ts(13, 5)),  # etiqueta mala, saque bueno
    ]
    assert set(xp_previo(filas, 13, saque(13))) == {"3", "5"}


def test_media_previa_cuenta_ceros_y_omite_aplazados_y_futuro():
    semanas = {1: 6.0, 2: 0.0, 3: 3.0, 4: 100.0, 5: 50.0}
    assert media_previa(semanas, 5, {4}) == pytest.approx(3.0)
    assert media_previa({1: 6.0, 2: 3.0}, 5, set()) is None


def test_parecidos_no_incluye_nombrados_ni_otra_posicion_ni_partidos_sin_acabar():
    datos = _jornada(fuera={"4"})
    datos.posicion["6"] = "2"
    assert set(parecidos_xp("5", datos, {"5", "7"})) == {"0", "1", "2", "3", "8", "9"}


def test_parecidos_exige_un_minimo():
    datos = _jornada(xp={"0": 9.0, "1": 1.0, "2": 1.1, "3": 1.2})
    assert parecidos_xp("0", datos, {"0"}) == []
    assert parecidos_xp("5", datos, {"5"}) == []


def test_parecidos_por_precio_y_favorito():
    datos = _jornada(
        precio={str(i): 10.0 + i for i in range(10)}, gana={str(i): 0.8 if i > 4 else 0.2 for i in range(10)}
    )
    assert parecidos_precio("0", datos, {"0"}) == []  # solo dos a menos del 25 %
    assert set(parecidos_precio("5", datos, {"5"})) == {"2", "3", "4", "6", "7", "8"}
    assert set(parecidos_precio("5", datos, {"5"}, favorito=True)) == {"6", "7", "8"}


def test_mejores_respeta_el_cupo_por_posicion():
    datos = _jornada(fuera={"9"})
    datos.posicion["8"] = "2"
    assert mejores(datos.media, datos, Counter({"3": 2, "2": 1})) == ["7", "6", "8"]


def test_quien_no_juega_cuenta_cero_en_las_varas():
    datos = _jornada()
    del datos.puntos["5"]
    res = examinar(datos, [_pick("5")], {"liga"})
    assert res["puntos"] == 0
    assert res["sin_acta"] == ["5"]
    assert res["b"] == pytest.approx(-9)
    assert res["c"] == pytest.approx(-9)
    assert res["a"] == pytest.approx(-sum(i for i in range(10) if i != 5) / 9)


def test_un_comparable_que_no_juega_tambien_cuenta_cero():
    datos = _jornada(fuera={"8"})
    del datos.puntos["9"], datos.puntos["8"]
    datos.ausente("9")
    datos.ausente("8")  # su partido no ha acabado: no es un cero
    assert datos.puntos["9"] == 0 and "8" not in datos.puntos
    res = examinar(datos, [_pick("5")], {"liga"})
    assert res["a"] == pytest.approx(5 - (0 + 1 + 2 + 3 + 4 + 6 + 7 + 0) / 8)
    assert examinar(datos, [_pick("9")], {"liga"})["sin_acta"] == ["9"]


def test_examinar_separa_categorias_y_no_compara_con_los_evitar():
    datos = _jornada()
    res = examinar(datos, [_pick("5", "dazn"), _pick("9", "evitar")], {"dazn"})
    assert res["n"] == 1
    assert res["a"] == pytest.approx(5 - (0 + 1 + 2 + 3 + 4 + 6 + 7 + 8) / 8)


def test_sin_xp_no_hay_varas_a_ni_b():
    res = examinar(_jornada(xp={}, horas={}), [_pick("5")], {"liga"})
    assert res["a"] is None and res["b"] is None and res["puntos_sin_xp"] is None
    assert res["c"] == pytest.approx(-4)


def test_resumir_cuenta_videos_no_jugadores():
    varas = dict.fromkeys(("puntos", "a", "b", "c", "c_activos", "d", "e"))
    filas = [{**varas, "jornada": j, "a": v} for j, v in ((12, 1.0), (13, 2.0), (14, 3.0), (17, None))]
    res = resumir(filas)
    assert res["a"]["videos"] == 3 and res["a"]["media"] == pytest.approx(2.0)
    assert res["a"]["ic"][0] == pytest.approx(2 - 4.303 / 3**0.5, abs=0.01)
    assert resumir(filas, {12})["a"]["ic"] is None
    assert "b" not in res
