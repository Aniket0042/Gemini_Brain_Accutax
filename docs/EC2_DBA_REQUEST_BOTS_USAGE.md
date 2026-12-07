# DBA request: tables for AI bots and AI usage on the production database

Date: 7 December 2026. Database: `accutax_db` (production, PostgreSQL 15). Requested by the AccuTax AI team.

## Why

The AI service connects as the role `accutax_ai`. That role cannot create tables in schema `public`, and four bot tables and six usage tables do not exist. Because of that:

- Creating a bot fails (the `ai_bots` table is missing).
- The usage meter, credits and limits are off (`USAGE_DB=off`). `GET /api/v1/usage` answers 503 "AI usage tracking is off."
- Chat sessions are not affected. `model_arena_chat_sessions` and its sibling tables already exist and work.

`accutax_ai` is not a superuser and cannot create roles. The AI service should keep it that way: it needs data rights on the new tables, not CREATE rights.

## What to run, and as which role

Run both scripts as the role that owns the tables in `public` (the schema owner, for example `accutax_admin`; the DBA decides). Do not run them as `accutax_ai`.

1. `backend/dba/ai_bot_tables.sql` creates `ai_bots`, `ai_bot_runs`, `ai_bot_findings`, `ai_bot_memory`.
2. `backend/scripts/ops/usage_limits.sql` creates `ai_owner_plans`, `ai_user_caps`, `ai_topups`, `ai_usage_events`, `ai_usage_charges`, `ai_usage_alerts`.

Both scripts are safe to run twice (`IF NOT EXISTS`). Both end with GRANT lines addressed to `gemini_brain_ro`. That role is the VM's role, and it may not exist on this database. Before running, replace `gemini_brain_ro` with `accutax_ai` in those GRANT lines, or skip the GRANT lines and run the block below.

## Permissions needed

| Role | Object | Permission | Reason |
|---|---|---|---|
| `accutax_ai` | `public.ai_bots`, `public.ai_bot_runs`, `public.ai_bot_findings`, `public.ai_bot_memory` | SELECT, INSERT, UPDATE, DELETE | Create, run, edit and delete bots |
| `accutax_ai` | sequence `public.ai_bot_memory_id_seq` | USAGE, SELECT | `ai_bot_memory.id` is a bigserial |
| `accutax_ai` | `public.ai_owner_plans`, `public.ai_user_caps`, `public.ai_topups`, `public.ai_usage_events`, `public.ai_usage_charges`, `public.ai_usage_alerts` | SELECT, INSERT, UPDATE, DELETE | Record each piece of AI spend; read it for limits and the usage pages |
| `accutax_ai` | sequences `public.ai_topups_id_seq`, `public.ai_usage_events_id_seq` | USAGE, SELECT | Both ids are serial |
| `accutax_ai` | `public.organizations` (columns `id`, `user_id`) | SELECT | Already granted. Used to find the owner of an organization |
| `accutax_ai` | `public.collaborators` (columns `organization_id`, `accepted_by_user_id`, `email`) | SELECT | Already granted. Used to count members |
| `accutax_ai` | `public.users` (columns `id`, `email`) | SELECT | Already granted at column level. Used to show member emails |

No other rights are requested: no CREATE on schema `public`, no write access to any existing Accutax table, no new role.

```sql
-- Run as the schema owner, after the two scripts above.
GRANT SELECT, INSERT, UPDATE, DELETE ON
    public.ai_bots, public.ai_bot_runs, public.ai_bot_findings, public.ai_bot_memory,
    public.ai_owner_plans, public.ai_user_caps, public.ai_topups,
    public.ai_usage_events, public.ai_usage_charges, public.ai_usage_alerts
TO accutax_ai;
GRANT USAGE, SELECT ON SEQUENCE
    public.ai_bot_memory_id_seq, public.ai_topups_id_seq, public.ai_usage_events_id_seq
TO accutax_ai;
```

## Decided: `users.is_super_admin` is not needed

The usage code used to read `public.users.is_super_admin`, to treat Accutax staff as "internal". That column does not exist on this database (`users` has `id` and `email`, and no admin or role column).

The AI team fixed this in code (commit 631fe1e on branch `ec2-prod`, deployed 7 December 2026). A missing column now means "not a super-admin", and staff are named in the `USAGE_ADMINS` setting. **The DBA does not need to add a column or grant anything for this.** Please do not add `is_super_admin` to `users`.

## What `accutax_ai` can already do, and what it still needs

Checked on 7 December 2026 as `accutax_ai`. S = SELECT, I = INSERT, U = UPDATE, D = DELETE.

| Table | Has now | Needs | Used for |
|---|---|---|---|
| `model_arena_chat_sessions`, `model_arena_chat_messages`, `model_arena_projects`, `model_arena_project_files` | S I U D | Nothing more | Chat history across devices |
| `organizations` | S | Nothing more (read only) | Owner of each organization |
| `collaborators` | S | Nothing more (read only) | Members of an organization |
| `user_organizations` | S | Nothing more (read only) | Which organizations a user may see |
| `income`, `expense` | S | Nothing more (read only) | Reading figures. Writing stays with the Accutax backend |
| `email_uploads`, `email_attachments` | S | Nothing more (read only) | Reading mail uploads |
| `users` | Column-level SELECT on `id`, `email` only | Nothing more | Showing member emails |
| `ai_bots`, `ai_bot_runs`, `ai_bot_findings`, `ai_bot_memory` | Do not exist | S I U D (see the table above) | Bots |
| `ai_owner_plans`, `ai_user_caps`, `ai_topups`, `ai_usage_events`, `ai_usage_charges`, `ai_usage_alerts` | Do not exist | S I U D (see the table above) | Usage and limits |

So `accutax_ai` needs read and write access only on the ten new `ai_*` tables and their three sequences. Everything else it needs, it has. It writes no invoices, bills or ledger rows to the database. Those changes go through the Accutax API.

One harmless warning remains. At every start the AI service tries to create its chat tables and logs "permission denied for schema public". The tables already exist, so nothing is lost. We do not ask for CREATE on the schema to silence it.

## Checks after the change

Run as `accutax_ai`:

```sql
SELECT count(*) FROM public.ai_bots;
SELECT count(*) FROM public.ai_usage_events;
INSERT INTO public.ai_bot_memory (bot_id, text, source) VALUES (gen_random_uuid(), 'x', 'note');  -- must FAIL on the foreign key, which proves INSERT is allowed to reach the constraint
```

Then the AI team sets `USAGE_DB=on` and restarts the AI service.

## Rollback

`backend/scripts/ops/usage_limits_rollback.sql` removes the usage tables. For the bot tables:

```sql
DROP TABLE IF EXISTS ai_bot_memory, ai_bot_findings, ai_bot_runs, ai_bots;
```

This deletes every bot, run, finding and memory line.

## What the tables hold

- Bot tables: a user's bot settings, its run history (counts only), its findings, and the user's notes. No ledger or invoice rows are copied, except a short detail on each finding (bill number, date, supplier, totals).
- Usage tables: who asked, which organization was charged, model, tokens, cost in credits. No question text or answers.
