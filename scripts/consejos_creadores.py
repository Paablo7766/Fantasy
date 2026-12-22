"""Registro y examen de los consejos de creadores de Fantasy.

    python scripts/consejos_creadores.py cargar .cache/consejos_creadores/*.json
    python scripts/consejos_creadores.py informe [--dias 9] [ficheros…]

``cargar`` sube a Supabase (``creator_videos`` y ``creator_picks``) y se puede
repetir: la misma pareja vídeo-jugador se reescribe, no se duplica. ``informe``
solo lee, de Supabase o de los ficheros que se le pasen. Nada de esto toca el xP, la puja máxima ni el plan.

El examen compra al valor del primer día con catálogo completo desde la fecha
del vídeo y mira la ganancia ``--dias`` después. La compara con dos varas:

- «parecidos»: los jugadores con subida diaria y valor más cercanos ese día.
  Solo se excluye al propio jugador; quitar a los demás recomendados deja
  vecinos peores e infla el resultado.
- «los que más suben»: los N que más suben ese día, con N igual al número de
  compras del vídeo. Para las ventas, los N que más bajan.

Las compras de categoría «estrella» van aparte: el creador las propone para
quedárselas, no para ganar dinero. El resumen por creador trata cada vídeo como
una sola observación, porque los jugadores de un mismo vídeo no son
independientes.
"""

from __future__ import annotations

import argparse
import glob
import json
import random
import statistics
import sys
import time
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# «observar»: el creador avisa, pero no pide comprar ni vender. Se guarda y no se examina.
TIPOS = {"compra", "venta", "evitar", "observar", "equipo"}
CATALOGO_MINIMO = 400  # por debajo, la foto de precios de ese día está a medias
VALOR_MINIMO = 2_000_000
VECINOS = 8
ESPERA_MAXIMA = 4  # días de margen para encontrar una foto completa
HUECO_MAXIMO = 3  # días que puede faltar la foto anterior o retrasarse la de venta
PRIMA_MINIMA = 1_000_000  # por debajo es «a valor de mercado»: casi cualquier subida la recupera
VIDEOS_MINIMOS = 3  # con menos no se da intervalo
# t de Student al 95 % por grados de libertad (1 a 10; a partir de ahí, el último).
T_95 = (12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228)

Precios = dict[str, dict[str, int]]


def _mas(day: str, days: int) -> str:
    return (date.fromisoformat(day) + timedelta(days=days)).isoformat()


# ── Carga ────────────────────────────────────────────────────────────────


def _euros(value: Any) -> int | None:
    return None if value is None else round(float(value) * 1_000_000)


def filas(doc: dict[str, Any], now: float) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Valida un fichero de consejos. Un dato dudoso para la carga, no se adivina."""
    video = doc["video"]
    date.fromisoformat(video["published_on"])
    cabecera = {
        "video_id": video["video_id"],
        "creator": video["creator"],
        "published_on": video["published_on"],
        "title": video.get("title"),
        "url": video.get("url"),
        "scope": video.get("scope") or "mercado",
        "transcript": video.get("transcript"),
        "stored_at": now,
    }
    vistos: set[tuple[str, str]] = set()
    picks = []
    for pick in doc["picks"]:
        clase, sujeto = pick.get("subject_kind") or "player", str(pick.get("subject_id") or "")
        if pick["kind"] not in TIPOS:
            raise ValueError(f"{pick['mention']}: tipo desconocido «{pick['kind']}»")
        if not sujeto:
            raise ValueError(f"{pick['mention']}: sin identificador")
        if (clase, sujeto) in vistos:
            raise ValueError(f"{pick['mention']}: repetido en el mismo vídeo ({sujeto})")
        vistos.add((clase, sujeto))
        minimo, maximo = _euros(pick.get("premium_min_meur")), _euros(pick.get("premium_max_meur"))
        if minimo is not None and maximo is not None and minimo > maximo:
            raise ValueError(f"{pick['mention']}: la prima mínima supera a la máxima")
        picks.append(
            {
                "video_id": video["video_id"],
                "subject_kind": clase,
                "subject_id": sujeto,
                "mention": pick["mention"],
                "kind": pick["kind"],
                "category": pick.get("category"),
                "premium_min_eur": minimo,
                "premium_max_eur": maximo,
                "predicted_points": pick.get("predicted_points"),
                "value_eur": pick.get("value_eur"),
                "change_1d_eur": pick.get("change_1d_eur"),
                "reviewed": bool(pick.get("reviewed")),
                "stored_at": now,
            }
        )
    return cabecera, picks


def cargar(client: Any, rutas: list[Path]) -> None:
    # Se valida todo antes de escribir nada.
    documentos = [filas(json.loads(ruta.read_text(encoding="utf-8")), time.time()) for ruta in rutas]
    for video, picks in documentos:
        client.table("creator_videos").upsert(video, on_conflict="video_id").execute()
        client.table("creator_picks").upsert(picks, on_conflict="video_id,subject_kind,subject_id").execute()
        print(f"{video['video_id']}: {len(picks)} consejos")


# ── Examen ───────────────────────────────────────────────────────────────


def completos(precios: Precios) -> set[str]:
    cuenta: dict[str, int] = defaultdict(int)
    for serie in precios.values():
        for day in serie:
            cuenta[day] += 1
    return {day for day, n in cuenta.items() if n >= CATALOGO_MINIMO}


def dia_de_compra(dias_completos: set[str], publicado: str) -> tuple[str, str] | None:
    """``(foto anterior, día de compra)``: hacen falta las dos para saber cuánto subía."""
    for espera in range(ESPERA_MAXIMA + 1):
        day = _mas(publicado, espera)
        if day not in dias_completos:
            continue
        for hueco in range(1, HUECO_MAXIMO + 1):
            if _mas(day, -hueco) in dias_completos:
                return _mas(day, -hueco), day
    return None


def dia_de_venta(dias_completos: set[str], compra: str, dias: int) -> str | None:
    posibles = (_mas(compra, dias + retraso) for retraso in range(HUECO_MAXIMO + 1))
    return next((day for day in posibles if day in dias_completos), None)


def movimientos(precios: Precios, previo: str, compra: str, venta: str) -> dict[str, tuple[float, int, int]]:
    """``player_id -> (subida diaria, valor, ganancia)`` del día de compra al de venta."""
    entre = (date.fromisoformat(compra) - date.fromisoformat(previo)).days
    return {
        pid: ((serie[compra] - serie[previo]) / entre, serie[compra], serie[venta] - serie[compra])
        for pid, serie in precios.items()
        if previo in serie and compra in serie and venta in serie and serie[compra] >= VALOR_MINIMO
    }


def exceso(mov: dict[str, tuple[float, int, int]], pid: str) -> float:
    subida, valor, ganancia = mov[pid]
    cerca = sorted(
        (abs(s - subida) / 300_000 + abs(v - valor) / 25_000_000, g) for otro, (s, v, g) in mov.items() if otro != pid
    )[:VECINOS]
    return ganancia - statistics.fmean(g for _, g in cerca)


def intervalo(valores: list[float], vueltas: int = 4000) -> tuple[float, float]:
    azar = random.Random(0)
    medias = sorted(statistics.fmean(azar.choices(valores, k=len(valores))) for _ in range(vueltas))
    return medias[int(vueltas * 0.025)], medias[int(vueltas * 0.975)]


def intervalo_t(valores: list[float]) -> tuple[float, float] | None:
    """Intervalo al 95 % de la media con pocas observaciones (una por vídeo)."""
    n = len(valores)
    if n < VIDEOS_MINIMOS:
        return None
    media = statistics.fmean(valores)
    margen = T_95[min(n - 1, len(T_95)) - 1] * statistics.stdev(valores) / n**0.5
    return media - margen, media + margen


def _grupo(pick: dict[str, Any]) -> str:
    return "estrella" if pick["kind"] == "compra" and pick.get("category") == "estrella" else pick["kind"]


def examinar(precios: Precios, publicado: str, picks: list[dict[str, Any]], dias: int) -> dict[str, Any]:
    dias_completos = completos(precios)
    entrada = dia_de_compra(dias_completos, publicado)
    if entrada is None:
        return {"estado": "sin precios completos en esa fecha"}
    previo, compra = entrada
    venta = dia_de_venta(dias_completos, compra, dias)
    if venta is None:
        margen = f"{_mas(compra, dias)} al {_mas(compra, dias + HUECO_MAXIMO)}"
        return {"estado": f"pendiente: hace falta una foto de precios del {margen}", "compra": compra}
    mov = movimientos(precios, previo, compra, venta)
    out: dict[str, Any] = {"estado": "medido", "compra": compra, "venta": venta, "grupos": {}, "ingenuas": {}, "detalle": []}
    por_tipo: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for pick in picks:
        if pick["subject_kind"] == "player":
            por_tipo[_grupo(pick)].append(pick)
    for tipo in ("compra", "estrella", "venta", "evitar"):
        dentro = [pick for pick in por_tipo[tipo] if pick["subject_id"] in mov]
        if not dentro:
            continue
        filas_tipo = [
            {
                "tipo": tipo,
                "categoria": pick.get("category") or "sin categoría",
                "prima": pick.get("premium_max_eur"),
                "ganancia": mov[pick["subject_id"]][2],
                "exceso": exceso(mov, pick["subject_id"]),
            }
            for pick in dentro
        ]
        out["detalle"] += filas_tipo
        excesos = [f["exceso"] for f in filas_tipo]
        out["grupos"][tipo] = {
            "n": len(dentro),
            "sin_precio": len(por_tipo[tipo]) - len(dentro),
            "suben": sum(f["ganancia"] > 0 for f in filas_tipo),
            "ganancia": statistics.fmean(f["ganancia"] for f in filas_tipo),
            "exceso": statistics.fmean(excesos),
            "ic": intervalo(excesos) if len(excesos) > 2 else None,
        }
    for tipo, signo in (("compra", -1), ("venta", 1)):
        if tipo in out["grupos"]:
            n = out["grupos"][tipo]["n"]
            top = sorted(mov, key=lambda pid: signo * mov[pid][0])[:n]
            out["ingenuas"][tipo] = {
                "n": n,
                "suben": sum(mov[pid][2] > 0 for pid in top),
                "ganancia": statistics.fmean(mov[pid][2] for pid in top),
            }
    return out


def _medida(valores: list[float]) -> dict[str, Any]:
    return {"media": statistics.fmean(valores), "ic": intervalo_t(valores), "videos": len(valores)}


def resumir(resultados: list[dict[str, Any]]) -> dict[str, Any]:
    """Junta los vídeos medidos de un creador. Cada vídeo pesa lo mismo."""
    medidos = [res for res in resultados if res["estado"] == "medido"]
    out: dict[str, Any] = {"videos": len(medidos), "tipos": {}, "categorias": {}, "primas": None}
    for tipo in ("compra", "estrella", "venta", "evitar"):
        con = [res for res in medidos if tipo in res["grupos"]]
        if not con:
            continue
        grupos = [res["grupos"][tipo] for res in con]
        out["tipos"][tipo] = {
            "n": sum(g["n"] for g in grupos),
            "suben": sum(g["suben"] for g in grupos),
            "ganancia": _medida([g["ganancia"] for g in grupos]),
            "exceso": _medida([g["exceso"] for g in grupos]),
            # Diferencia emparejada: se resta dentro de cada vídeo, no entre medias globales.
            "ingenua": _medida([res["grupos"][tipo]["ganancia"] - res["ingenuas"][tipo]["ganancia"] for res in con])
            if tipo in con[0]["ingenuas"]
            else None,
        }
    por_categoria: dict[tuple[str, str], list[list[dict[str, Any]]]] = defaultdict(list)
    for res in medidos:
        propias: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for fila in res["detalle"]:
            if fila["tipo"] in ("compra", "venta"):
                propias[fila["tipo"], fila["categoria"]].append(fila)
        for clave, filas_cat in propias.items():
            por_categoria[clave].append(filas_cat)
    for clave, videos in por_categoria.items():
        if len(videos) < VIDEOS_MINIMOS:
            continue
        out["categorias"][clave] = {
            "n": sum(map(len, videos)),
            "ganancia": _medida([statistics.fmean(f["ganancia"] for f in v) for v in videos]),
            "exceso": _medida([statistics.fmean(f["exceso"] for f in v) for v in videos]),
        }
    con_prima = [
        fila
        for res in medidos
        for fila in res["detalle"]
        if fila["tipo"] == "compra" and (fila["prima"] or 0) >= PRIMA_MINIMA
    ]
    if con_prima:
        out["primas"] = {
            "n": len(con_prima),
            "recuperadas": sum(f["ganancia"] >= f["prima"] for f in con_prima),
            "prima": statistics.fmean(f["prima"] for f in con_prima),
            "ganancia": statistics.fmean(f["ganancia"] for f in con_prima),
        }
    return out


def _m(value: float) -> str:
    return f"{value / 1e6:+.1f} M€".replace(".", ",")


def pintar(video: dict[str, Any], picks: list[dict[str, Any]], res: dict[str, Any]) -> None:
    print(f"\n{video['creator']} · {video['published_on']} · {video.get('title') or video['video_id']} · {len(picks)} consejos")
    if res["estado"] != "medido":
        print(f"  {res['estado']}")
        return
    print(f"  del {res['compra']} al {res['venta']}")
    for tipo, g in res["grupos"].items():
        ic = f" [{_m(g['ic'][0])}; {_m(g['ic'][1])}]" if g["ic"] else ""
        print(f"  {tipo:7} suben {g['suben']}/{g['n']} · media {_m(g['ganancia'])} · frente a parecidos {_m(g['exceso'])}{ic}")
        if g["sin_precio"]:
            print(f"          {g['sin_precio']} fuera (sin precio o por debajo de 2 M€)")
    for tipo, g in res["ingenuas"].items():
        cuales = "subían" if tipo == "compra" else "bajaban"
        print(f"  los {g['n']} que más {cuales}: suben {g['suben']}/{g['n']} · media {_m(g['ganancia'])}")


def _con_ic(medida: dict[str, Any]) -> str:
    ic = medida["ic"]
    return _m(medida["media"]) + (f" [{_m(ic[0])}; {_m(ic[1])}]" if ic else " (sin intervalo: pocos vídeos)")


def pintar_resumen(creador: str, resumen: dict[str, Any]) -> None:
    print(f"\n═ {creador} · {resumen['videos']} vídeos medidos, cada uno cuenta como una observación")
    for tipo, g in resumen["tipos"].items():
        print(f"  {tipo:8} {g['n']} consejos en {g['ganancia']['videos']} vídeos, suben {g['suben']} · media {_con_ic(g['ganancia'])}")
        print(f"           frente a parecidos {_con_ic(g['exceso'])}")
        if g["ingenua"]:
            cuales = "suben" if tipo == "compra" else "bajan"
            print(f"           frente a los que más {cuales} {_con_ic(g['ingenua'])}")
        if tipo == "venta":
            print("           (en ventas, negativo es acierto: cayeron más)")
    for (tipo, categoria), g in sorted(resumen["categorias"].items(), key=lambda kv: (kv[0][0], -kv[1]["ganancia"]["media"])):
        print(f"    {tipo}/{categoria} ({g['n']}): media {_m(g['ganancia']['media'])} · frente a parecidos {_con_ic(g['exceso'])}")
    if primas := resumen["primas"]:
        print(
            f"  primas máximas recuperadas solo con la subida: {primas['recuperadas']}/{primas['n']}"
            f" (prima media {_m(primas['prima'])}, subida media {_m(primas['ganancia'])})"
        )


def _paginas(client: Any, tabla: str, columnas: str, orden: list[str], filtro: Any = None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    while True:
        query = client.table(tabla).select(columnas)
        if filtro is not None:
            query = filtro(query)
        for col in orden:
            query = query.order(col)
        page = query.range(len(rows), len(rows) + 999).execute().data
        rows += page
        if len(page) < 1000:
            return rows


def leer_precios(client: Any, dias: set[str]) -> Precios:
    precios: Precios = defaultdict(dict)
    for row in _paginas(
        client, "price_snapshots", "player_id,day,market_value", ["day", "player_id"], lambda q: q.in_("day", sorted(dias))
    ):
        if isinstance(row["market_value"], int):
            precios[str(row["player_id"])][row["day"]] = row["market_value"]
    return precios


def informe(client: Any, dias: int, rutas: list[Path]) -> None:
    por_video: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if rutas:
        videos = []
        for ruta in rutas:
            video, por_video[video["video_id"]] = filas(json.loads(ruta.read_text(encoding="utf-8")), 0.0)
            videos.append(video)
        videos.sort(key=lambda v: (v["creator"], v["published_on"]))
    else:
        videos = _paginas(client, "creator_videos", "video_id,creator,published_on,title,scope", ["creator", "published_on"])
        for pick in _paginas(client, "creator_picks", "*", ["video_id", "subject_id"]):
            por_video[pick["video_id"]].append(pick)
    hacen_falta = {_mas(v["published_on"], d) for v in videos for d in range(-HUECO_MAXIMO, ESPERA_MAXIMA + 1)}
    hacen_falta |= {_mas(v["published_on"], d + dias) for v in videos for d in range(ESPERA_MAXIMA + HUECO_MAXIMO + 1)}
    precios = leer_precios(client, hacen_falta) if videos else {}
    por_creador: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for video in videos:
        picks = por_video[video["video_id"]]
        if video["scope"] == "equipos":
            res = {"estado": "opina de clubes: se mide con los puntos de la J18 a la J22"}
        else:
            res = examinar(precios, video["published_on"], picks, dias)
        por_creador[video["creator"]].append(res)
        pintar(video, picks, res)
    resumenes = {creador: resumir(resultados) for creador, resultados in sorted(por_creador.items())}
    for creador, resumen in resumenes.items():
        if resumen["videos"]:
            pintar_resumen(creador, resumen)
    print("\nVídeos medidos por creador: " + (", ".join(f"{c} {r['videos']}" for c, r in resumenes.items()) or "ninguno"))
    print("Hacen falta unos 5 por creador, de semanas distintas, para detectar 1 M€ por jugador.")
    print("El intervalo de cada vídeo trata a los jugadores como independientes: es optimista. El del creador, no,")
    print("pero dos vídeos a menos de --dias días comparten fechas y jugadores.")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Consejos de creadores: registro y examen")
    sub = parser.add_subparsers(dest="orden", required=True)
    carga = sub.add_parser("cargar")
    carga.add_argument("ficheros", nargs="+")
    examen = sub.add_parser("informe")
    examen.add_argument("ficheros", nargs="*")
    examen.add_argument("--dias", type=int, default=9)
    args = parser.parse_args()

    from dotenv import dotenv_values
    from supabase import create_client

    env = dotenv_values(ROOT / ".env")
    client = create_client(env["SUPABASE_URL"].strip(), env["SUPABASE_KEY"].strip())
    rutas = [Path(p) for patron in args.ficheros for p in sorted(glob.glob(patron))]
    if args.orden == "cargar":
        if not rutas:
            print("No hay ficheros que cargar.")
            return 1
        cargar(client, rutas)
    else:
        informe(client, args.dias, rutas)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
