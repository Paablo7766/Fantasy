-- DDL de LALIGA Fantasy para PostgreSQL / Supabase.
-- Ejecutar en el SQL Editor del proyecto (o `supabase db query -f scripts/init_supabase.sql`).
-- El backend usa la service role key: RLS queda activo y el rol service_role lo omite.

create table if not exists public.player_links (
    player_id text not null,
    source text not null,
    external_id text,
    external_name text not null,
    club text,
    position text,
    confidence double precision not null,
    manual boolean not null default false,
    updated_at double precision not null,
    primary key (player_id, source)
);

create index if not exists player_links_source_idx
    on public.player_links (source);

create table if not exists public.match_audits (
    player_id text not null,
    source text not null,
    external_name text,
    candidate_name text,
    confidence double precision not null,
    reason text not null,
    created_at double precision not null,
    primary key (player_id, source)
);

create index if not exists match_audits_source_idx
    on public.match_audits (source);

create table if not exists public.scraper_cache (
    cache_key text primary key,
    url text not null,
    kind text not null,
    status_code integer not null,
    stored_at double precision not null,
    expires_at double precision not null,
    body text not null
);

create index if not exists scraper_cache_expires_idx
    on public.scraper_cache (expires_at);

create table if not exists public.cash_ledgers (
    league_id text not null,
    team_id text not null,
    manager_name text,
    initial_budget_eur bigint,
    premiums_eur bigint not null default 0,
    purchases_eur bigint not null default 0,
    clauses_eur bigint not null default 0,
    sales_eur bigint not null default 0,
    reconstructed_cash_eur bigint,
    observed_cash_eur bigint,
    balanced boolean,
    gap_eur bigint,
    ignored_events integer not null default 0,
    events jsonb not null default '[]'::jsonb,
    fingerprint text,
    updated_at double precision not null,
    primary key (league_id, team_id)
);

create index if not exists cash_ledgers_league_idx
    on public.cash_ledgers (league_id);

create table if not exists public.price_snapshots (
    player_id text not null,
    day text not null,
    league_id text,
    market_value bigint,
    market_value_change bigint,
    stored_at double precision not null,
    primary key (player_id, day)
);

create index if not exists price_snapshots_league_day_idx
    on public.price_snapshots (league_id, day);

create index if not exists price_snapshots_day_idx
    on public.price_snapshots (day);

alter table public.player_links enable row level security;
alter table public.match_audits enable row level security;
alter table public.scraper_cache enable row level security;
alter table public.cash_ledgers enable row level security;
alter table public.price_snapshots enable row level security;

-- Copia de la foto del tablero: sobrevive a los despliegues de Render (toolbox/snapshot_remote.py).
create table if not exists public.dashboard_snapshots (
    key text primary key,
    saved_unix double precision not null,
    payload text not null,
    updated_at timestamptz not null default now()
);

alter table public.dashboard_snapshots enable row level security;

-- Diario de subastas (toolbox/auction_journal.py). Una fila por anuncio y día
-- de cierre, y el resultado cuando la actividad ya pasa de esa hora.
create table if not exists public.market_board (
    league_id text not null,
    day text not null,
    market_id text not null,
    player_id text,
    player_name text,
    position text,
    market_value bigint,
    sale_price bigint,
    seller_team_id text,
    bid_count integer,
    offer_count integer,
    direct_offer boolean,
    expires_at text,
    own_bid_eur bigint,
    league_auction boolean not null default true,
    stored_at double precision not null,
    primary key (league_id, day, market_id)
);

create index if not exists market_board_league_day_idx
    on public.market_board (league_id, day);

create table if not exists public.auction_results (
    league_id text not null,
    day text not null,
    market_id text not null,
    player_id text,
    status text not null,
    winner_team_id text,
    amount_eur bigint,
    own_bid_eur bigint,
    own_result text not null,
    resolved_at double precision not null,
    primary key (league_id, day, market_id)
);

create index if not exists auction_results_league_day_idx
    on public.auction_results (league_id, day);

alter table public.market_board enable row level security;
alter table public.auction_results enable row level security;

-- Cuaderno de consejos (toolbox/consejo_log.py). Una fila por plan distinto:
-- la recarga del mismo día no pisa la anterior. El once propio es una fila
-- por jornada y se reescribe solo mientras el primer saque no ha llegado.
create table if not exists public.advice_events (
    league_id text not null,
    day text not null,
    kind text not null,
    fingerprint text not null,
    stored_at double precision not null,
    payload text not null,
    primary key (league_id, kind, fingerprint)
);

create index if not exists advice_events_day_idx
    on public.advice_events (league_id, day);

create table if not exists public.xi_locks (
    league_id text not null,
    season text not null,
    jornada integer not null,
    kickoff text not null,
    stored_at double precision not null,
    payload text not null,
    primary key (league_id, season, jornada)
);

alter table public.advice_events enable row level security;
alter table public.xi_locks enable row level security;

-- Consejos de creadores (scripts/consejos_creadores.py). Solo registro y
-- medición: ni el xP, ni la puja máxima ni el plan leen estas tablas.
create table if not exists public.creator_videos (
    video_id text primary key,
    creator text not null,
    published_on text not null,
    title text,
    url text,
    scope text not null default 'mercado',
    transcript text,
    stored_at double precision not null
);

-- Una fila por consejo. subject_id es el player_id de LaLiga, o el nombre del
-- club cuando el creador opina de equipos.
create table if not exists public.creator_picks (
    video_id text not null references public.creator_videos (video_id) on delete cascade,
    subject_kind text not null default 'player',
    subject_id text not null,
    mention text not null,
    kind text not null,
    category text,
    premium_min_eur bigint,
    premium_max_eur bigint,
    predicted_points double precision,
    value_eur bigint,
    change_1d_eur bigint,
    reviewed boolean not null default false,
    stored_at double precision not null,
    primary key (video_id, subject_kind, subject_id)
);

create index if not exists creator_picks_subject_idx
    on public.creator_picks (subject_id);

alter table public.creator_videos enable row level security;
alter table public.creator_picks enable row level security;
