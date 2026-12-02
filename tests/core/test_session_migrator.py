import json
import textwrap

import pytest

from lisp import APP_DIR
from lisp.core.session import SessionMigrator, backup_session_file


# --- backup_session_file ----------------------------------------------------


def _write_show(path, payload):
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_backup_uses_first_free_name_and_keeps_original(tmp_path):
    show = tmp_path / "show.lsp"
    _write_show(show, {"v": 1})

    backup = backup_session_file(str(show))

    assert backup == str(tmp_path / "show.old.lsp")
    assert json.loads((tmp_path / "show.old.lsp").read_text()) == {"v": 1}
    # Copy, not move: if re-saving the migrated session then fails, the
    # user's original file must still be where they left it.
    assert json.loads(show.read_text()) == {"v": 1}


@pytest.mark.timeout(5)
def test_backup_skips_every_existing_backup(tmp_path):
    """Upstream's inline loop never incremented its counter, so with both
    .old and .old1 present it spun forever on load."""
    show = tmp_path / "show.lsp"
    _write_show(show, {"v": 3})
    _write_show(tmp_path / "show.old.lsp", {"v": 1})
    _write_show(tmp_path / "show.old1.lsp", {"v": 2})

    backup = backup_session_file(str(show))

    assert backup == str(tmp_path / "show.old2.lsp")
    assert json.loads((tmp_path / "show.old.lsp").read_text()) == {"v": 1}
    assert json.loads((tmp_path / "show.old1.lsp").read_text()) == {"v": 2}


# --- SessionMigrator: application-level migrations --------------------------


def _session_0_6(version="0.6.5"):
    return {
        "meta": {"version": version, "plugins": {}},
        "session": {"layout_type": "ListLayout"},
        "cues": [],
    }


def test_current_session_is_not_migrated():
    session = _session_0_6()
    before = json.dumps(session, sort_keys=True)

    migrated = SessionMigrator("0.6.5", APP_DIR, ()).migrate("x.lsp", session)

    assert migrated is False
    assert json.dumps(session, sort_keys=True) == before


def test_older_0_6_session_has_no_migrations_to_run():
    # The only app migration is from_0_5_99; a 0.6.x file needs none,
    # so loading it must not trigger the backup + "upgraded" dialog.
    session = _session_0_6(version="0.6.0")

    assert (
        SessionMigrator("0.6.5", APP_DIR, ()).migrate("x.lsp", session)
        is False
    )


def test_session_without_meta_but_with_session_key_is_treated_as_0_6():
    session = _session_0_6()
    del session["meta"]

    assert SessionMigrator.guess_missing_version(session) == "0.6.0"
    assert (
        SessionMigrator("0.6.5", APP_DIR, ()).migrate("x.lsp", session)
        is False
    )


def test_0_5_session_is_upgraded():
    session = {
        "application": {"layout": "List Layout"},
        "cues": [
            {"_type_": "StopAll", "next_action": "AutoNext"},
            {"_type_": "StopAll", "next_action": "AutoFollow"},
            {"_type_": "StopAll", "next_action": "DoNothing"},
        ],
    }

    migrated = SessionMigrator("0.6.5", APP_DIR, ()).migrate("x.lsp", session)

    assert migrated is True
    assert "application" not in session
    assert session["session"] == {"layout_type": "ListLayout"}
    # Upstream wrote these to a "next-action" key that no Cue property
    # reads, leaving the stale 0.5 values in next_action.
    assert [c["next_action"] for c in session["cues"]] == [
        "TriggerAfterWait",
        "TriggerAfterEnd",
        "DoNothing",
    ]
    assert all("next-action" not in c for c in session["cues"])


# --- SessionMigrator: plugin migrations -------------------------------------


@pytest.fixture
def fake_plugin(tmp_path, monkeypatch):
    """An importable plugin package with two migrations that log their
    names into session["log"], so tests can see which ran and in what
    order."""
    pkg = tmp_path / "fake_migrating_plugin"
    (pkg / "migrations").mkdir(parents=True)
    (pkg / "__init__.py").write_text(
        textwrap.dedent(
            """
            class FakePlugin:
                Version = "2.0"
            """
        )
    )
    (pkg / "migrations" / "__init__.py").write_text("")
    for name in ("from_1_0", "from_1_5", "from_1_10"):
        (pkg / "migrations" / f"{name}.py").write_text(
            textwrap.dedent(
                f"""
                def migrate(filename, session):
                    session["log"].append("{name}")
                """
            )
        )

    monkeypatch.syspath_prepend(str(tmp_path))
    import fake_migrating_plugin

    yield fake_migrating_plugin.FakePlugin

    import sys

    for mod in list(sys.modules):
        if mod.startswith("fake_migrating_plugin"):
            del sys.modules[mod]


def _plugin_session(plugin_version):
    return {
        "meta": {
            "version": "0.6.5",
            "plugins": {"Fake": plugin_version}
            if plugin_version
            else {},
        },
        "session": {"layout_type": "ListLayout"},
        "cues": [],
        "log": [],
    }


def _migrate(plugin, session):
    migrator = SessionMigrator("0.6.5", APP_DIR, (("Fake", plugin),))
    return migrator.migrate("x.lsp", session)


def test_plugin_migrations_run_from_saved_version_in_numeric_order(
    fake_plugin,
):
    session = _plugin_session("1.0")

    assert _migrate(fake_plugin, session) is True
    # from_X migrates data saved at version X, so a 1.0 file runs
    # from_1_0 too; 1.10 sorts after 1.5 (numeric, not lexicographic).
    assert session["log"] == ["from_1_0", "from_1_5", "from_1_10"]


def test_plugin_migrations_skip_those_older_than_saved_version(fake_plugin):
    session = _plugin_session("1.2")

    assert _migrate(fake_plugin, session) is True
    assert session["log"] == ["from_1_5", "from_1_10"]


def test_plugin_up_to_date_is_not_migrated(fake_plugin):
    session = _plugin_session("2.0")

    assert _migrate(fake_plugin, session) is False
    assert session["log"] == []


def test_plugin_missing_from_session_meta_is_not_migrated(fake_plugin):
    session = _plugin_session(None)

    assert _migrate(fake_plugin, session) is False
    assert session["log"] == []
