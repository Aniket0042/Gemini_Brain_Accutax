# Accutax AI

AI assistant for UAE bookkeeping and VAT. FastAPI backend (`backend/src/gemini_brain`), React + Vite frontend (`frontend/`), Cube semantic layer (`semantic/`). Design and settings: `README.md`.

## Setting it up locally

Follow `docs/LOCAL_SETUP.md` in order. Before starting, ask the user for the values in its "Ask the team for these first" table. Do not invent them, and do not print them back. Have the user type passwords and keys into `.env` and `semantic/cube.env` themselves. Finish with the checks in its step 5 and report any that fail.

## Rules

- This repository is public. Never commit `.env`, `cube.env`, keys, passwords or customer data.
- Do not point a local copy at the production database: the service creates its chat tables at startup.
- Figures come only from tools (Cube). Never let the model write SQL, and never take the organization scope from the model.
- `.env` lives in the repository root, not in `backend/`.

## Checks before a pull request

- Backend, from `backend/`: `python -m pytest tests/unit -q` with `JWT_SECRET` set to any value. On Windows 7 tests in `test_gateway_authority.py` fail; they pass in CI.
- Frontend, from `frontend/`: `node --test`, and `npm run build` with `VITE_BFF_API_URL` set to an https address.
- Pull requests go to `main`; CI runs both.
