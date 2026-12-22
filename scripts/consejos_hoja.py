"""Hoja de los creadores: qué vender, qué fichar y por qué equipos apostar.

    python scripts/consejos_hoja.py --api https://<backend> [--vigencia 7]
    python scripts/consejos_hoja.py --api https://<backend> --buscar "romero, niño"

Segunda opinión, aparte de la app: solo lee y no toca el xP, la puja máxima ni el
plan. Junta los consejos guardados con ``consejos_creadores.py cargar`` y se queda con
lo último que dijo cada creador de cada jugador. Un consejo de mercado caduca a los
``--vigencia`` días; el calendario de un club, cuando se le da otro o a los 35 días.

Cómo entra un vídeo nuevo:

1. De la transcripción se saca un consejo por jugador: compra, venta, evitar u
   observar (avisa, pero no pide mover nada). ``category`` guarda sus palabras:
   prioritario, urgente, si hay recambio, puede caer… En los clubes, el matiz del
   calendario («fuerte J18-J19, luego se complica»), y ``predicted_points``.
2. ``--buscar`` da el identificador. Los homónimos se deciden por el club del que
   habla el vídeo, nunca por parecido del nombre. Si la frase se contradice, el
   consejo se guarda como «observar» con categoría «dudoso» y se pregunta.
3. ``consejos_creadores.py cargar`` lo sube y esta hoja se vuelve a sacar.

Las plantillas, el mercado y los clubes salen de la app (la última foto de Actualizar).
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.consejos_creadores import Precios, _mas, _paginas, completos, leer_precios  # noqa: E402
from toolbox.matching import normalize_club, normalize_name  # noqa: E402

VIGENCIA_CLUB = 35
A_FAVOR, EN_CONTRA = {"compra"}, {"venta", "evitar"}
# Medido el 21-dic-2026: en 9 días se gana unas 6 veces la subida diaria. Por debajo de
# SUBIDA_FIABLE es orientativo y se pinta con «~».
VECES_SUBIDA, SUBIDA_FIABLE = 6, 800_000
CALENDARIO_BUENO, CALENDARIO_MALO = 10, 5  # puntos previstos en cinco jornadas; cortes a ojo, sin medir


def vigentes(videos: list[dict], picks: list[dict], hoy: str, vigencia: int) -> dict[tuple[str, str], dict[str, dict]]:
    """(clase, sujeto) → creador → su último consejo en plazo, con ``antes`` si ha cambiado.

    El cambio se mira contra todo lo guardado, aunque lo anterior ya haya caducado.
    """
    por_id = {v["video_id"]: v for v in videos}
    out: dict[tuple[str, str], dict[str, dict]] = defaultdict(dict)
    ultimo: dict[tuple[str, str, str], str] = {}
    for pick in sorted(picks, key=lambda p: por_id[p["video_id"]]["published_on"]):
        video = por_id[pick["video_id"]]
        if video["published_on"] > hoy:
            continue
        clave = (pick["subject_kind"], str(pick["subject_id"]))
        previo = ultimo.get((*clave, video["creator"]))
        ultimo[(*clave, video["creator"])] = pick["kind"]
        plazo = VIGENCIA_CLUB if pick["subject_kind"] == "club" else vigencia
        if video["published_on"] >= _mas(hoy, -plazo):
            cambio = previo if previo != pick["kind"] else None
            out[clave][video["creator"]] = {**pick, "dia": video["published_on"], "antes": cambio}
    return dict(out)


def veredicto(opiniones: dict[str, dict]) -> str:
    tipos = [o["kind"] for o in opiniones.values()]
    favor, contra = sum(t in A_FAVOR for t in tipos), sum(t in EN_CONTRA for t in tipos)
    if favor and contra:
        return "chocan"
    if favor:
        return "compra dudosa" if "observar" in tipos else "compra"
    if contra:
        return "venta"
    return "observar"


def tope_prima(opiniones: dict[str, dict], subida: float) -> tuple[float | None, float]:
    """(la prima máxima más baja que dan los creadores, la que devuelve la subida en 9 días)."""
    primas = [o["premium_max_eur"] for o in opiniones.values() if o["kind"] == "compra" and o.get("premium_max_eur") is not None]
    return (min(primas) if primas else None), max(0.0, subida) * VECES_SUBIDA


def subidas(precios: Precios) -> dict[str, tuple[int, float]]:
    """Valor de la última foto completa y subida diaria desde la completa anterior."""
    dias = sorted(completos(precios))[-2:]
    if len(dias) < 2:
        return {}
    hueco = (date.fromisoformat(dias[1]) - date.fromisoformat(dias[0])).days
    return {p: (s[dias[1]], (s[dias[1]] - s[dias[0]]) / hueco) for p, s in precios.items() if all(d in s for d in dias)}


def equipos(vig: dict[tuple[str, str], dict[str, dict]], club_de: dict[str, str]) -> list[dict[str, Any]]:
    """Calendario por club y qué jugadores suyos piden comprar o vender.

    La lectura sale del calendario y de si hay alguien a quien comprar. Las ventas van
    aparte: un vídeo de ventas repasa todos los clubes y habla de precio, no de puntos.
    """
    filas: dict[str, dict[str, Any]] = defaultdict(lambda: {"calendario": None, "nota": "", "compras": [], "ventas": [], "dudas": []})
    for (clase, sujeto), ops in vig.items():
        if clase == "club":
            puntos = [o["predicted_points"] for o in ops.values() if o.get("predicted_points") is not None]
            if puntos:
                f = filas[normalize_club(sujeto)]
                f["calendario"] = sum(puntos) / len(puntos)
                f["nota"] = " / ".join(o["category"] for o in ops.values() if o.get("category"))
        elif club := normalize_club(club_de.get(sujeto)):
            filas[club][{"compra": "compras", "venta": "ventas"}.get(veredicto(ops), "dudas")].append(sujeto)
    out = []
    for club, f in filas.items():
        cal = f["calendario"]
        if cal is None:
            lectura = "sin calendario"
        elif cal >= CALENDARIO_BUENO:
            lectura = "apostar" if f["compras"] else "buen calendario, nadie pide comprar aún"
        elif cal <= CALENDARIO_MALO:
            lectura = "solo por precio" if f["compras"] else "evitar"
        else:
            lectura = "intermedio"
        out.append({"club": club, **f, "lectura": lectura})
    return sorted(out, key=lambda f: (-(f["calendario"] or 0), -len(f["compras"]), f["club"]))


# ── Salida ───────────────────────────────────────────────────────────────


def _n(euros: float | None, signo: bool = False) -> str:
    return "—" if euros is None else f"{euros / 1e6:{'+' if signo else ''}.1f}".replace(".", ",")


def _dichos(ops: dict[str, dict]) -> str:
    trozos = []
    for creador, o in sorted(ops.items()):
        antes = f", antes {o['antes']}" if o["antes"] else ""
        trozos.append(f"{creador} {o['dia'][8:]}/{o['dia'][5:7]} {o['kind']} ({o.get('category') or 'sin matiz'}{antes})")
    return " · ".join(trozos)


def pintar(vig: dict, precio: dict[str, tuple[int, float]], squads: dict, plan: dict, club_de: dict[str, str], nombre: dict[str, str]) -> None:
    jug = {s: ops for (clase, s), ops in vig.items() if clase == "player"}
    mios = {str(p["player_id"]): p for p in squads["self"]["players"]}
    ajenos = {str(p["player_id"]): (r["manager_name"], p) for r in squads["rivals"] for p in r["players"]}
    mercado = {str(d["player_id"]): d for d in plan["decisions"] if str(d["player_id"]) not in mios}

    def linea(pid: str, extra: str = "") -> str:
        valor, sube = precio.get(pid, (None, 0.0))
        diaria = f"{sube / 1e6:+.2f}".replace(".", ",")
        return f"  {nombre.get(pid, pid)[:16]:16} {club_de.get(pid, '')[:14]:14} {_n(valor):>6} {diaria}/día {extra}"

    print("TU PLANTILLA")
    orden = {"venta": 0, "chocan": 1, "observar": 2, "compra dudosa": 3, "compra": 4}
    for pid in sorted(mios, key=lambda p: (orden[veredicto(jug[p])] if p in jug else 9, -precio.get(p, (0, 0))[0])):
        print(linea(pid, f"| {veredicto(jug[pid]).upper()} | {_dichos(jug[pid])}" if pid in jug else "| nadie opina"))

    compras = sorted((p for p in jug if veredicto(jug[p]).startswith("compra") and p not in mios), key=lambda p: (-len(jug[p]), -precio.get(p, (0, 0))[1]))

    def compra(pid: str, donde: str) -> str:
        sube = precio.get(pid, (0, 0.0))[1]
        suya, recuperable = tope_prima(jug[pid], sube)
        aprox = "" if sube >= SUBIDA_FIABLE else "~"
        votos = sum(o["kind"] == "compra" for o in jug[pid].values())
        return linea(pid, f"| {votos} a favor | prima suya {_n(suya)}, recuperable {aprox}{_n(recuperable)} | {donde}")

    print("\nFICHAR: EN EL MERCADO")
    for pid in compras:
        if pid in mercado:
            d = mercado[pid]
            quien = "liga" if d.get("offer_source") == "liga" else d.get("seller_manager") or "?"
            print(compra(pid, f"pide {_n(d['sale_price'])}, vende {quien} | la app: {d.get('decision') or '—'}, tope {_n(d.get('max_bid'))}"))
    print("\nFICHAR: LO TIENE UN RIVAL Y NO LO VENDE")
    for pid in compras:
        if pid in ajenos and pid not in mercado:
            rival, p = ajenos[pid]
            cierre = p.get("clause_lock") or {}
            abre = "blindado" if p.get("is_shielded") else f"cerrada hasta {cierre.get('local_date')}" if cierre.get("is_locked") else "abierta"
            print(compra(pid, f"{rival}, cláusula {_n(p.get('buyout_clause'))} {abre}"))
    print("\nFICHAR CUANDO SALGA (libres, los dos creadores de acuerdo)")
    for pid in compras:
        if pid not in ajenos and pid not in mercado and sum(o["kind"] == "compra" for o in jug[pid].values()) > 1:
            print(compra(pid, "libre"))
    print("\nEQUIPOS (puntos previstos de 15)")
    for f in equipos(vig, club_de):
        cal = "—" if f["calendario"] is None else f"{f['calendario']:.0f}"
        print(f"  {f['club'][:16]:16} {cal:>3}  {f['lectura']} | {f['nota'] or 'sin matiz'} | ventas {len(f['ventas'])}, dudas {len(f['dudas'])}")
        if f["compras"]:
            print(f"{'':23}comprar: " + ", ".join(nombre.get(p, p) for p in sorted(f["compras"], key=lambda p: -precio.get(p, (0, 0))[1])))
    choques = [p for p in jug if veredicto(jug[p]) == "chocan" or any(o["antes"] for o in jug[p].values())]
    print("\nSE CONTRADICEN O HAN CAMBIADO DE OPINIÓN")
    for pid in choques:
        print(linea(pid, f"| {_dichos(jug[pid])}"))


def buscar(texto: str, libreta: dict[str, tuple[str, str]]) -> list[tuple[str, str, str]]:
    """Jugadores cuyo nombre contiene todas las palabras. Da todos: el homónimo lo decide quien lee."""
    palabras = normalize_name(texto).split()
    return [
        (pid, n, club)
        for pid, (n, club) in libreta.items()
        if palabras and all(any(x.startswith(w) for x in normalize_name(n).split()) for w in palabras)
    ]


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Hoja de los creadores")
    parser.add_argument("--api", required=True, help="origen del backend, sin /api")
    parser.add_argument("--vigencia", type=int, default=7)
    parser.add_argument("--buscar", help="nombres separados por comas; solo da identificadores")
    parser.add_argument("--hoy", default=date.today().isoformat())
    args = parser.parse_args()

    def pedir(ruta: str) -> Any:
        with urllib.request.urlopen(f"{args.api.rstrip('/')}/api/{ruta}", timeout=90) as r:
            return json.loads(r.read())

    with ThreadPoolExecutor(3) as pool:
        squads, plan, libres = pool.map(pedir, ("squads", "plan", "catalog/free-agents"))
    libreta: dict[str, tuple[str, str]] = {}
    for p in (*libres["free_agents"], *plan["decisions"], *(p for t in (squads["self"], *squads["rivals"]) for p in t["players"])):
        libreta[str(p["player_id"])] = (p.get("nickname") or p.get("name") or "", p.get("club") or "")
    if args.buscar:
        for texto in args.buscar.split(","):
            halladas = buscar(texto, libreta)
            print(f"{texto.strip()}: " + ("; ".join(f"{pid} {n} ({c})" for pid, n, c in halladas) or "NADA"))
        return 0

    from dotenv import dotenv_values
    from supabase import create_client

    env = dotenv_values(ROOT / ".env")
    client = create_client(env["SUPABASE_URL"].strip(), env["SUPABASE_KEY"].strip())

    desde = _mas(args.hoy, -VIGENCIA_CLUB)
    videos = _paginas(client, "creator_videos", "video_id,creator,published_on", ["video_id"], lambda q: q.gte("published_on", desde))
    ids = [v["video_id"] for v in videos]
    picks = _paginas(client, "creator_picks", "*", ["video_id", "subject_kind", "subject_id"], lambda q: q.in_("video_id", ids))
    hoy = date.fromisoformat(args.hoy)
    precio = subidas(leer_precios(client, {(hoy - timedelta(days=k)).isoformat() for k in range(6)}))
    club_de = {pid: club for pid, (_, club) in libreta.items()}
    nombre = {**{str(p["subject_id"]): p["mention"] for p in picks}, **{pid: n for pid, (n, _) in libreta.items()}}
    print(f"Foto de la app: {squads.get('dashboard_at')} · caja {_n(squads['self'].get('cash_eur'))} M€\n")
    pintar(vigentes(videos, picks, args.hoy, args.vigencia), precio, squads, plan, club_de, nombre)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
