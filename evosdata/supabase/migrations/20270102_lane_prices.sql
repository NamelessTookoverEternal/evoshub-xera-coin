-- v31: prices for the MTN Express and MashUp lanes, kept apart from the hand-managed `prices` table
create table if not exists public.lane_prices (
  network     text          not null,
  bundle      text          not null,
  price       numeric(10,2) not null,
  cost        numeric(10,2),
  details     jsonb,
  updated_at  timestamptz   not null default now(),
  primary key (network, bundle)
);

alter table public.lane_prices enable row level security;
-- no policies on purpose: only the backend (service key) reads and writes it

-- Run ONLY after v31 is deployed and working, to remove the rows v29/v30 put into `prices`:
-- delete from public.prices where network in ('MTN_EXPRESS', 'MASHUP');
