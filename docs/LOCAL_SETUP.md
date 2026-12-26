# Local setup

How to run Accutax AI on your own computer. Written so a person or an AI coding assistant can follow it step by step.
This uses **legacy** sign-in, which needs neither the Nest API nor the Hub. Production uses gateway sign-in (see the README).

## Ask the team for these first

Nothing below can be guessed, and none of it is in this repository. Never commit it or paste it in an issue.

| What | Goes in |
|---|---|
| PostgreSQL host, name, user and password for a **development** Accutax database | `.env` (`DB_*`) |
| Password of the read-only `cube_reader` role on that database (`semantic/dba/cube_reader.sql` creates it) | `semantic/cube.env` |
| Which schema the database has: `v1` (accutax_bk_1_5) or `v2` (accutax_db) | `semantic/cube.env` |
| AWS credentials that may call Bedrock in `ap-south-1` | your AWS profile, not `.env` |
| An Accutax login for that environment, and its API address | `.env` (`ACCUTAX_BASE_URL`) |

Use a development database, not production. On start the service creates its own `model_arena_*` chat tables if they are
missing, and it **drops and recreates** chat tables that have the old pre-UUID layout.

An empty database is not enough: the figures come from the Accutax tables (`organizations`, `journal_entries`, `income`, ...).

## Tools

Python 3.11 (3.10 or newer works), Node 20 or newer, Docker (for Cube), Git.

## 1. Backend

From the repository root.

Windows PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e "backend[vat_kb,mcp,dev]"
.venv\Scripts\python -m spacy download en_core_web_sm
Copy-Item .env.example .env
```

Linux or macOS:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e "backend[vat_kb,mcp,dev]"
.venv/bin/python -m spacy download en_core_web_sm
cp .env.example .env
```

Edit `.env` in the repository root (not `backend/.env`). Change these and leave the rest:

```ini
AI_AUTH_MODE=legacy
API_HOST=127.0.0.1
JWT_SECRET=<any long random text>
ACCUTAX_BASE_URL=<the Accutax API of your environment>
DB_HOST=
DB_PORT=5432
DB_NAME=
DB_USER=
DB_PASSWORD=
CUBE_API_SECRET=<64 hex characters, the same as in step 2>
```

`.env.example` starts with `AI_AUTH_MODE=gateway`. Left like that, the backend refuses to start until a gateway key
file exists. Gateway mode also cannot run directly on Windows, because it checks the key file's 0600 mode.

Generate a secret with `python -c "import secrets; print(secrets.token_hex(32))"`.

## 2. Cube (the figures)

```bash
cd semantic
cp cube.env.example cube.env
docker compose -f docker-compose.cube.yml up -d
```

Fill in `cube.env` before starting: the database, the `cube_reader` password, `ACCUTAX_SCHEMA`, and `CUBEJS_API_SECRET` (the same
value as `CUBE_API_SECRET`). Inside the container `127.0.0.1` is the container itself: for a database or SSH tunnel on your own
computer use `host.docker.internal`.

## 3. Frontend

Create `frontend/.env.local` with one line, which selects the matching sign-in and sends `/api` to port 8000:

```ini
VITE_AUTH_MODE=legacy
```

Then:

```bash
cd frontend
npm ci
```

## 4. Start it

Two terminals, from the repository root:

```bash
.venv/bin/python backend/server.py          # Windows: .venv\Scripts\python backend\server.py
```

```bash
cd frontend && npm run dev
```

Open http://localhost:5175 and sign in with the Accutax login.

## 5. Check it

| Check | Expected |
|---|---|
| http://localhost:8000/api/v1/health | answers with JSON |
| http://localhost:8000/docs | the API page opens |
| http://localhost:5175 | the sign-in page opens |
| Sign in, then ask "What was my revenue last month?" | an answer with a figure: database, Cube and Bedrock all work |

## Tests

No database, Cube or AWS needed.

```powershell
cd backend
$env:JWT_SECRET = "any-local-test-value"
..\.venv\Scripts\python -m pytest tests/unit -q
```

```bash
cd backend && JWT_SECRET=any-local-test-value ../.venv/bin/python -m pytest tests/unit -q
```

On Windows, 7 tests in `test_gateway_authority.py` fail because of the 0600 check; they pass in CI. Frontend: `node --test` in `frontend/`.

## When something fails

| Symptom | Cause |
|---|---|
| Backend stops at start with "AI gateway requires private configuration" | `AI_AUTH_MODE` is still `gateway` |
| "JWT_SECRET is ..." error | `JWT_SECRET` is empty, or `.env` is in `backend/` instead of the root |
| Log says database unavailable, or chats do not save | `DB_*` is wrong, or the tunnel or VPN is down |
| The assistant offers only law and app-guide answers | Cube is not running, or the two Cube secrets differ |
| AccessDenied or missing-credentials error from Bedrock | the AWS profile lacks Bedrock access in `BEDROCK_REGION` |
| Sign-in page sends you to a Hub on port 5176 | `frontend/.env.local` is missing; restart `npm run dev` after adding it |
