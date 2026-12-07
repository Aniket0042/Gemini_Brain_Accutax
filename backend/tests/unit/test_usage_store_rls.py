"""Owner-wide usage queries read companies one at a time (row-level security on organizations and collaborators)."""
import datetime as dt

import pytest

from gemini_brain.usage import store

# company -> owner, and company -> collaborator rows (accepted_by_user_id, email, status, joined)
ORGS = {1: 7, 2: 7, 3: 9}
COLLAB = {1: [(50, "a@x.com", "ACTIVE", dt.datetime(2026, 1, 1)), (51, "b@x.com", "INVITED", None)],
          2: [(50, "a@x.com", "ACTIVE", dt.datetime(2025, 6, 1))],
          3: [(60, "c@x.com", "ACTIVE", None)]}


@pytest.fixture(autouse=True)
def fake_db(monkeypatch):
    store._org_map.update(at=0.0, owners={})
    calls = []

    def scoped(org_ids, sql, params_of):
        out = []
        for oid in sorted(set(org_ids)):
            calls.append((oid, sql))
            if "FROM public.organizations" in sql:
                if oid in ORGS:
                    out.append((oid, ORGS[oid]))
            elif "SELECT DISTINCT c.accepted_by_user_id" in sql:
                out += [(r[0],) for r in COLLAB.get(oid, []) if r[2] == "ACTIVE" and r[0] != ORGS[oid]]
            elif "MIN(COALESCE" in sql:
                out += [(r[0], r[1], r[2], r[3]) for r in COLLAB.get(oid, [])]
        return out

    monkeypatch.setattr(store, "_known_org_ids", lambda: [1, 3])
    monkeypatch.setattr(store, "_scoped", scoped)
    monkeypatch.setattr(store, "ORG_PROBE_MARGIN", 2)
    yield calls
    store._org_map.update(at=0.0, owners={})


def test_owners_found_by_probing_known_ids_and_a_margin(fake_db):
    assert store.org_owners() == {1: 7, 2: 7, 3: 9}
    assert sorted({oid for oid, _ in fake_db}) == [1, 2, 3, 4, 5]  # known [1, 3] plus every id up to 3 + 2


def test_owned_by_seats_and_collaborators_cover_every_company_of_the_owner():
    assert store.owned_by(7) == [1, 2]
    assert store.seats(7) == 2  # owner + person 50 (counted once across companies 1 and 2)
    people = {(p["user_id"], p["status"]): p["joined_at"] for p in store.collaborators_of(7)}
    assert people == {(50, "ACTIVE"): dt.datetime(2025, 6, 1), (51, "INVITED"): None}
    assert store.seats(9) == 2 and store.owned_by(42) == []


def test_the_map_is_kept_between_calls(fake_db):
    store.org_owners()
    n = len(fake_db)
    store.owned_by(7)
    assert len(fake_db) == n
