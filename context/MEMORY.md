# MEMORY

Bitácora persistente. Se añade al final. No se reescriben entradas cerradas. Una entrada es un hecho del ciclo o una auditoría; las previsiones que aún no ocurrieron viven en el plan, no como resultado.

## Formato

```text
## YYYY-MM-DD HH:MM Europe/Madrid · jornada N · ciclo

- liga: <id>
- hechos: <comando JSON, cifra, hora de desbloqueo si aplica>
- supuestos: <lo que no vino en el JSON>
- plan: <acción, euros, puntos esperados, caja resultante>
- gobierno: silencio | telegram pendiente | rechazada
- ejecutado: no | sí · <id de orden>
```

Auditoría, cuando la jornada ya tiene puntos reales:

```text
## AUDITORÍA YYYY-MM-DD · jornada N

- previsto: <puntos esperados y variación de patrimonio>
- realizado: <puntos y patrimonio observados>
- error: <realizado - previsto>
- causa: <dato que faltaba o regla mal aplicada>
- corrección: <qué cambia en el siguiente ciclo>
```

## Registro

_Sin ciclos todavía._

## AUDITORÍA 2026-11-07 18:30 Europe/Madrid · jornada última

- previsto: 69.75 puntos del XI
- realizado: 79.0 (último weekPoints de cada titular)
- error: 9.25
- causa: la serie oficial no trae número de jornada; se usa el último weekPoints de cada titular
- corrección: no se cambian los pesos del solver en este ciclo
- auditoria-xi:69.75:79.0:2206,2384,2418,2680,2703,2713,2933,3023,3082,3090,3260

## AUDITORÍA 2026-11-08 14:09 Europe/Madrid · jornada última

- previsto: 70.51 puntos del XI
- realizado: 82.0 (último weekPoints de cada titular)
- error: 11.49
- causa: la serie oficial no trae número de jornada; se usa el último weekPoints de cada titular
- corrección: no se cambian los pesos del solver en este ciclo
- auditoria-xi:70.51:82.0:2206,2384,2418,2680,2703,2713,2933,3023,3082,3090,3260

## AUDITORÍA 2026-12-06 12:51 Europe/Madrid · jornada 15

- previsto: 54.41 puntos del XI (guardado 2026-11-15T22:08:25.346974+00:00)
- realizado: 0 (actas de la jornada 15)
- error: -54.41
- causa: previsión guardada antes del bloqueo y actas de la misma jornada; sin acta (0 pts): 2362, 2703, 2713, 2772, 2923, 2933, 3023, 3026, 3082, 3090, 3260
- corrección: no se cambian los pesos del solver en este ciclo
- auditoria-xi-j15:54.41:0:2362,2703,2713,2772,2923,2933,3023,3026,3082,3090,3260
