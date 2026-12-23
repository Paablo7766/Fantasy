import type { Player } from "@/lib/types";

/** Datos del próximo partido que más separan a unos jugadores de otros. Informativos: el xP no sale de aquí. */
export type Partido = {
  rival: string;
  casa: boolean | null;
  /** Probabilidad (0-1) de que su equipo no encaje. */
  cero: number | null;
  /** Goles esperados de su equipo. */
  goles: number | null;
  /** False: aún no hay cuotas y las cifras son del cálculo propio. */
  conCuotas: boolean;
};

type ConPartido = Pick<Player, "proximos_rivales"> & Partial<Pick<Player, "own_calendar">>;

function num(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/** Próximo partido con sus cifras; null si el servidor no las trae. */
export function proximoPartido(player: ConPartido): Partido | null {
  const next = player.proximos_rivales?.[0];
  if (next) {
    // Las fotos guardadas antes de este cambio traen el rival sin cifras: se buscan en el calendario propio.
    const cell = player.own_calendar?.find((row) => row.opponent === next.rival);
    const cero = num(next.porteria_cero) ?? num(cell?.p_cs_for);
    const goles = num(next.goles_equipo) ?? num(cell?.lambda_for);
    if (cero === null && goles === null) return null;
    return { rival: next.rival, casa: next.casa, cero, goles, conCuotas: next.con_cuotas ?? (num(cell?.market_weight) ?? 0) > 0 };
  }
  const cell = player.own_calendar?.[0];
  const cero = num(cell?.p_cs_for);
  const goles = num(cell?.lambda_for);
  if (!cell?.opponent || (cero === null && goles === null)) return null;
  return { rival: cell.opponent, casa: cell.is_home ?? null, cero, goles, conCuotas: (num(cell.market_weight) ?? 0) > 0 };
}

export function ceroTexto(partido: Partido): string {
  return partido.cero === null ? "—" : `${Math.round(partido.cero * 100)} %`;
}

export function golesTexto(partido: Partido): string {
  return partido.goles === null ? "—" : partido.goles.toLocaleString("es-ES", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
}

export function esDefensivo(position: string | null | undefined): boolean {
  const value = (position || "").toUpperCase();
  return value === "POR" || value === "DEF";
}

/** De dónde salen las cifras, en pocas palabras. */
export function origenPartido(partido: Partido): string {
  return partido.conCuotas ? "con cuotas" : "sin cuotas aún";
}
