import { Crest } from "@/components/ui/Crest";
import { ceroTexto, esDefensivo, golesTexto, proximoPartido } from "@/lib/core/partido";
import type { Player } from "@/lib/types";

/**
 * La cifra del próximo partido que cuenta para su puesto: portería a cero para
 * porteros y defensas, goles esperados del equipo para medios y delanteros.
 */
export function PartidoDato({
  player,
  className = "",
}: {
  player: Pick<Player, "proximos_rivales" | "position"> & Partial<Pick<Player, "own_calendar">>;
  className?: string;
}) {
  const partido = proximoPartido(player);
  if (!partido) return null;
  const defiende = esDefensivo(player.position);
  if ((defiende ? partido.cero : partido.goles) === null) return null;
  return (
    <span className={`flex min-w-0 items-center gap-1.5 text-[11.5px] tabular-nums text-white/60 ${className}`}>
      <span className="sr-only">Próximo partido contra {partido.rival}:</span>
      <span className="text-white/35" aria-hidden="true">vs</span>
      <Crest club={partido.rival} size={13} />
      <span className="truncate">{defiende ? `${ceroTexto(partido)} portería a 0` : `${golesTexto(partido)} goles equipo`}</span>
    </span>
  );
}
