"""services/memory.py core facts and the chat HOUSEHOLD line (2026-12-13)."""
import sqlite3

from langrobo_core.services import memory as store


def test_core_facts_are_kept_apart(tmp_path, monkeypatch):
    monkeypatch.setenv("LANGROBO_STATE_DIR", str(tmp_path))
    store.remember("The user's car keys are in the blue drawer.")
    store.remember("The household lives in Hyderabad.", core=True)
    assert store.core_facts() == ["The household lives in Hyderabad."]


def test_refresh_can_promote_but_never_demote(tmp_path, monkeypatch):
    monkeypatch.setenv("LANGROBO_STATE_DIR", str(tmp_path))
    store.remember("Amma speaks Telugu.")
    store.remember("Amma speaks Telugu.", core=True)
    store.remember("Amma speaks Telugu.")
    assert store.core_facts() == ["Amma speaks Telugu."]


def test_old_database_is_migrated(tmp_path, monkeypatch):
    monkeypatch.setenv("LANGROBO_STATE_DIR", str(tmp_path))
    con = sqlite3.connect(tmp_path / "memory.db")
    con.execute("CREATE TABLE facts (id INTEGER PRIMARY KEY, text TEXT NOT NULL, norm TEXT NOT NULL,"
                " who TEXT, created REAL NOT NULL, updated REAL NOT NULL, vec BLOB)")
    con.execute("INSERT INTO facts(text, norm, created, updated) VALUES ('x likes tea', 'x likes tea', 1, 1)")
    con.commit(); con.close()
    assert store.core_facts() == []
    store.remember("We live in Hyderabad.", core=True)
    assert store.core_facts() == ["We live in Hyderabad."]


def test_core_is_capped(tmp_path, monkeypatch):
    monkeypatch.setenv("LANGROBO_STATE_DIR", str(tmp_path))
    for i in range(30):
        store.remember(f"Fact number {i} is a fairly long sentence about the family.", core=True, now=i)
    got = store.core_facts()
    assert len(got) <= store.MAX_CORE and sum(map(len, got)) <= store.MAX_CORE_CHARS
    assert got[0].startswith("Fact number 29")


def test_household_line(tmp_path, monkeypatch):
    monkeypatch.setenv("LANGROBO_STATE_DIR", str(tmp_path))
    from langrobo_core.registry import _household_line
    assert "not known yet" in _household_line()
    store.remember("The household lives in Hyderabad.", core=True)
    line = _household_line()
    assert "Hyderabad" in line and "weather" in line
