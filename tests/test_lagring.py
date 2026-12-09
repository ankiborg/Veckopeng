"""Spärrsidan, ingående saldo och påminnelsen om säkerhetskopia.

Bakgrund: saldona har försvunnit två gånger för att Railway saknade volym.
Första gången upptäcktes det efteråt; andra gången satt en röd varningsruta
högst upp i appen – och den gick att skrolla förbi. Testerna här vaktar att
varningen nu står i vägen i stället för bredvid.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import db  # noqa: E402

RAILWAY = {"RAILWAY_ENVIRONMENT_NAME": "production"}


@pytest.fixture()
def bygg(tmp_path, monkeypatch):
    """Bygg om appen med en viss miljö – lagringen läses när den startar."""

    def _bygg(**env):
        for k in (
            "VECKOPENG_DB",
            "VECKOPENG_LOSENORD",
            "RAILWAY_ENVIRONMENT_NAME",
            "RAILWAY_PROJECT_ID",
            "RAILWAY_VOLUME_MOUNT_PATH",
        ):
            monkeypatch.delenv(k, raising=False)
        monkeypatch.setenv("VECKOPENG_DB", str(tmp_path / "test.db"))
        for k, v in env.items():
            monkeypatch.setenv(k, v)

        import app as app_modul

        importlib.reload(app_modul)
        app_modul.app.config["TESTING"] = True
        return app_modul.app.test_client()

    return _bygg


# --- spärren -------------------------------------------------------------


def test_osaker_lagring_sparrar_appen(bygg):
    """Railway utan volym: man ska inte komma in i appen alls."""
    c = bygg(**RAILWAY)
    sidan = c.get("/").data.decode()

    assert "Saldona sparas inte" in sidan
    assert "Add Volume" in sidan
    assert "Vi är skyldiga totalt" not in sidan


def test_saker_lagring_slapper_igenom(bygg, tmp_path):
    volym = tmp_path / "vol"
    volym.mkdir()
    c = bygg(
        **RAILWAY,
        RAILWAY_VOLUME_MOUNT_PATH=str(volym),
        VECKOPENG_DB=str(volym / "veckopeng.db"),
    )
    assert "Saldona sparas inte" not in c.get("/").data.decode()


def test_hemma_sparras_ingenting(bygg):
    """Utan Railway är disken beständig och spärren ska aldrig synas."""
    assert "Saldona sparas inte" not in bygg().get("/").data.decode()


def test_sparren_skriver_inte_i_databasen(bygg):
    """Spärren körs före påfyllningen – inga veckopengar ska bokföras."""
    c = bygg(**RAILWAY)
    c.get("/")

    conn = db.connect()
    db.init(conn)
    assert conn.execute("SELECT COUNT(*) n FROM txn").fetchone()["n"] == 0
    conn.close()


def test_sparren_stoppar_aven_andringar(bygg):
    """Ett POST som ändrar pengar ska inte slinka förbi spärrsidan."""
    c = bygg(**RAILWAY)
    c.post("/barn/ny", data={"name": "Elsa", "weekly": "25"})

    conn = db.connect()
    db.init(conn)
    assert conn.execute("SELECT COUNT(*) n FROM child").fetchone()["n"] == 0
    conn.close()


def test_sakerhetskopian_gar_att_hamta_trots_sparren(bygg):
    """Man ska hinna rädda det som finns innan volymen är på plats."""
    c = bygg(**RAILWAY)
    svar = c.get("/sakerhetskopia")

    assert svar.status_code == 200
    assert "Saldona sparas inte" not in svar.data.decode(errors="ignore")


def test_sparren_svarar_200_inte_felkod(bygg):
    """En felkod skulle få Railways healthcheck att starta om i loop."""
    assert bygg(**RAILWAY).get("/").status_code == 200


def test_fortsatt_anda_slapper_in_men_bara_den_sessionen(bygg):
    c = bygg(**RAILWAY)
    assert "Saldona sparas inte" in c.get("/").data.decode()

    c.post("/lagring/fortsatt")
    assert "Vi är skyldiga totalt" in c.get("/").data.decode()

    # En ny webbläsare (ny session) möter spärren igen – problemet kvarstår.
    c2 = bygg(**RAILWAY)
    assert "Saldona sparas inte" in c2.get("/").data.decode()


# --- ingående saldo ------------------------------------------------------


def test_ingaende_saldo_bokfors(bygg):
    """Efter en förlust ska barnen gå att lägga in med sitt saldo direkt."""
    c = bygg()
    c.post(
        "/barn/ny",
        data={"name": "Elsa", "weekly": "25", "start_date": "2026-12-09",
              "opening": "240"},
    )

    conn = db.connect()
    barn = db.list_children(conn)[0]
    assert barn["balance_ore"] == 24000
    assert "Ingående saldo" in [t["note"] for t in db.list_transactions(conn, barn["id"])]
    conn.close()


def test_utan_ingaende_saldo_bokfors_ingen_post(bygg):
    c = bygg()
    c.post("/barn/ny", data={"name": "Elsa", "weekly": "25",
                             "start_date": "2026-12-09"})

    conn = db.connect()
    barn = db.list_children(conn)[0]
    assert barn["balance_ore"] == 0
    conn.close()


def test_skrap_i_ingaende_saldo_skapar_inget_barn(bygg):
    c = bygg()
    c.post("/barn/ny", data={"name": "Elsa", "weekly": "25",
                             "start_date": "2026-12-09", "opening": "abc"})

    conn = db.connect()
    assert db.list_children(conn) == []
    conn.close()


# --- påminnelse om säkerhetskopia ----------------------------------------


def test_utan_barn_ingen_paminnelse(bygg):
    """En tom app har inget att förlora."""
    assert "ingen tagen" not in bygg().get("/").data.decode()


def test_med_barn_men_utan_kopia_paminns_man(bygg):
    c = bygg()
    c.post("/barn/ny", data={"name": "Elsa", "weekly": "25",
                             "start_date": "2026-12-09"})
    assert "ingen tagen" in c.get("/").data.decode()


def test_nedladdning_nollstaller_paminnelsen(bygg):
    c = bygg()
    c.post("/barn/ny", data={"name": "Elsa", "weekly": "25",
                             "start_date": "2026-12-09"})
    c.get("/sakerhetskopia")

    sidan = c.get("/").data.decode()
    assert "ingen tagen" not in sidan
    assert "i dag" in sidan


def test_gammal_kopia_paminner_igen(bygg):
    import app as app_modul

    c = bygg()
    c.post("/barn/ny", data={"name": "Elsa", "weekly": "25",
                             "start_date": "2026-12-09"})

    conn = db.connect()
    db.set_setting(conn, app_modul.SENASTE_BACKUP, "2026-01-01")
    conn.close()

    assert "dagar sedan" in c.get("/").data.decode()


# --- diagnosen på spärrsidan --------------------------------------------


def test_sparrsidan_visar_var_databasen_hamnar(bygg, tmp_path):
    """Utan sökvägarna blir "varför är spärren kvar?" en gissningslek."""
    c = bygg(**RAILWAY)
    sidan = c.get("/").data.decode()

    assert str(tmp_path / "test.db") in sidan
    assert "Volym hittad" in sidan


def test_sparrsidan_varnar_nar_veckopeng_db_vinner_over_volymen(bygg, tmp_path):
    """Fällan från första deployen: VECKOPENG_DB pekar bredvid volymen."""
    volym = tmp_path / "vol"
    volym.mkdir()
    c = bygg(**RAILWAY, RAILWAY_VOLUME_MOUNT_PATH=str(volym))  # VECKOPENG_DB = tmp_path
    sidan = c.get("/").data.decode()

    assert "VECKOPENG_DB är satt" in sidan
    assert "vinner över volymen" in sidan


def test_instruktionerna_gar_att_na_efter_fortsatt_anda(bygg):
    """Har man klickat förbi ska vägen tillbaka till stegen finnas kvar."""
    c = bygg(**RAILWAY)
    c.post("/lagring/fortsatt")

    assert "Så fixar du det" in c.get("/").data.decode()
    assert "Add Volume" in c.get("/lagring").data.decode()
