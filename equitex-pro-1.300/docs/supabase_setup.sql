-- ═══════════════════════════════════════════════════════════════════
-- EQUITEX PRO — Supabase setup (safe to run again after an update)
--
-- One row per user per table. Row Level Security makes Postgres itself
-- refuse to return or modify anyone else's row, even if app code has a bug.
--
-- Also required in the Supabase dashboard:
--   Authentication → Providers → Email → turn OFF "Confirm email"
--   (accounts use a synthetic address, so no email is ever sent)
--   Use the *anon* key in Streamlit secrets (SUPABASE_KEY) — NEVER the
--   service_role key, which bypasses RLS completely.
-- ═══════════════════════════════════════════════════════════════════

create table if not exists public.portfolios (
  user_id    uuid primary key references auth.users(id) on delete cascade,
  data       text not null default '[]',
  updated_at timestamptz not null default now()
);
create table if not exists public.profiles (
  user_id    uuid primary key references auth.users(id) on delete cascade,
  data       text not null default '{}',
  updated_at timestamptz not null default now()
);
create table if not exists public.mf_store (
  user_id    uuid primary key references auth.users(id) on delete cascade,
  data       text not null default '{}',
  updated_at timestamptz not null default now()
);

-- Tables created by an older version may lack updated_at. The app uses it to
-- detect that another tab or device saved first.
alter table public.portfolios add column if not exists updated_at timestamptz not null default now();
alter table public.profiles   add column if not exists updated_at timestamptz not null default now();
alter table public.mf_store   add column if not exists updated_at timestamptz not null default now();

-- Keep updated_at honest
create or replace function public.touch_updated_at() returns trigger
language plpgsql as $$
begin new.updated_at = now(); return new; end $$;

do $$
declare t text;
begin
  foreach t in array array['portfolios','profiles','mf_store'] loop
    execute format('drop trigger if exists trg_touch_%1$s on public.%1$s', t);
    execute format('create trigger trg_touch_%1$s before update on public.%1$s
                    for each row execute function public.touch_updated_at()', t);

    -- RLS on, and applied to the table owner too
    execute format('alter table public.%I enable row level security', t);
    execute format('alter table public.%I force row level security', t);

    -- Anonymous (not-logged-in) visitors get nothing at all
    execute format('revoke all on public.%I from anon', t);
    execute format('grant select, insert, update, delete on public.%I to authenticated', t);

    -- Policies: a user can only touch the row whose user_id is their own
    execute format('drop policy if exists "own_select" on public.%I', t);
    execute format('drop policy if exists "own_insert" on public.%I', t);
    execute format('drop policy if exists "own_update" on public.%I', t);
    execute format('drop policy if exists "own_delete" on public.%I', t);

    execute format('create policy "own_select" on public.%I for select to authenticated
                    using ((select auth.uid()) = user_id)', t);
    execute format('create policy "own_insert" on public.%I for insert to authenticated
                    with check ((select auth.uid()) = user_id)', t);
    execute format('create policy "own_update" on public.%I for update to authenticated
                    using ((select auth.uid()) = user_id)
                    with check ((select auth.uid()) = user_id)', t);
    execute format('create policy "own_delete" on public.%I for delete to authenticated
                    using ((select auth.uid()) = user_id)', t);
  end loop;
end $$;

-- Sanity check after running (should list 4 policies per table):
-- select tablename, policyname, cmd from pg_policies where schemaname = 'public' order by 1,2;
