create extension if not exists pgcrypto;

create table if not exists public.repositories (
  id uuid primary key default gen_random_uuid(),
  repository_name text not null,
  repository_url text not null unique,
  owner text not null,
  created_at timestamptz not null default now()
);

create table if not exists public.issues (
  id uuid primary key default gen_random_uuid(),
  github_issue_number integer not null,
  repository_id uuid not null references public.repositories(id) on delete cascade,
  title text not null,
  description text not null default '',
  author text not null default 'Unknown',
  status text not null check (status in ('open', 'closed')),
  github_url text,
  created_at timestamptz,
  updated_at timestamptz,
  unique (repository_id, github_issue_number)
);

create table if not exists public.issue_analysis (
  id uuid primary key default gen_random_uuid(),
  issue_id uuid not null unique references public.issues(id) on delete cascade,
  category text not null,
  priority text not null,
  summary text not null,
  keywords jsonb not null default '[]'::jsonb,
  suggested_solution text not null default '',
  recommendations jsonb not null default '[]'::jsonb,
  analysed_at timestamptz not null default now()
);

create index if not exists issues_repository_status_idx on public.issues(repository_id, status);
create index if not exists issue_analysis_analysed_at_idx on public.issue_analysis(analysed_at desc);

alter table public.repositories enable row level security;
alter table public.issues enable row level security;
alter table public.issue_analysis enable row level security;

-- The backend uses the Supabase service role key. Never expose it to the browser.
