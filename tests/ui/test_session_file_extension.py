# This file is part of Linux Show Player
#
# Linux Show Player is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Linux Show Player is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Linux Show Player.  If not, see <http://www.gnu.org/licenses/>.

"""The fork saves .lspe and never writes an upstream .lsp file.

The methods under test use only a few attributes of Application and
MainWindow, so they are called unbound on stand-ins instead of
building the real singletons.
"""

import json
import logging
from types import SimpleNamespace

import pytest

from lisp.ui import mainwindow as mainwindow_module

MainWindow = mainwindow_module.MainWindow
QMessageBox = mainwindow_module.QMessageBox
QFileDialog = mainwindow_module.QFileDialog


@pytest.fixture
def Application(qapp, monkeypatch):
    # Importing lisp.application needs the QApplication.
    from lisp import application

    # The saved "meta" lists plugin versions; unit tests load none.
    monkeypatch.setattr(application, "get_plugins", lambda: [])
    return application.Application


# ── Application.__save_to_file ─────────────────────────────────


def _saving_app(session_file):
    """A stand-in with what __save_to_file touches; records set_saved."""
    saved = []
    conf = {}
    fake = SimpleNamespace(
        session=SimpleNamespace(
            session_file=session_file,
            properties=lambda: {"layout_type": "ListLayout"},
        ),
        layout=SimpleNamespace(cues=lambda: []),
        conf=SimpleNamespace(
            get=lambda key, default=None: default,
            set=conf.__setitem__,
            write=lambda: None,
        ),
        commands_stack=SimpleNamespace(set_saved=lambda: saved.append(1)),
        window=SimpleNamespace(updateWindowTitle=lambda: None),
    )
    return fake, saved


@pytest.mark.parametrize("name", ["show.lsp", "show.LSP"])
def test_save_to_file_refuses_upstream_lsp(Application, tmp_path, caplog, name):
    show = tmp_path / name
    show.write_text("original")
    fake, saved = _saving_app(str(show))

    with caplog.at_level(logging.ERROR):
        ok = Application._Application__save_to_file(fake, str(show))

    assert ok is False
    assert show.read_text() == "original"
    assert fake.session.session_file == str(show)
    assert saved == []
    assert ".lspe" in caplog.text


def test_save_to_file_writes_lspe(Application, tmp_path):
    target = tmp_path / "show.lspe"
    fake, saved = _saving_app(str(tmp_path / "show.lsp"))

    ok = Application._Application__save_to_file(fake, str(target))

    assert ok is True
    assert json.loads(target.read_text())["session"] == {
        "layout_type": "ListLayout"
    }
    assert fake.session.session_file == str(target)
    assert saved == [1]


def test_save_to_file_failed_write_does_not_raise(
    Application, tmp_path, caplog
):
    # E.g. the folder of an opened .lsp show is read-only: the new
    # .lspe can't be created. Raising here would abort LiSP (Qt slot).
    previous = str(tmp_path / "show.lsp")
    target = str(tmp_path / "missing-folder" / "show.lspe")
    fake, saved = _saving_app(previous)

    with caplog.at_level(logging.ERROR):
        ok = Application._Application__save_to_file(fake, target)

    assert ok is False
    assert fake.session.session_file == previous
    assert saved == []
    assert "Unable to save" in caplog.text


# ── MainWindow.__saveSession ───────────────────────────────────


def _window(session_file, saved_after_emit=True):
    """A stand-in for __saveSession; Save As is recorded, not shown."""
    emitted = []
    asked = []
    fake = SimpleNamespace(
        inspectorPanel=SimpleNamespace(flush=lambda: None),
        _app=SimpleNamespace(
            session=SimpleNamespace(session_file=session_file),
            commands_stack=SimpleNamespace(
                is_saved=lambda: saved_after_emit
            ),
        ),
        save_session=SimpleNamespace(emit=emitted.append),
        _MainWindow__saveWithName=lambda: asked.append(True) or True,
    )
    fake._MainWindow__savedOk = lambda: MainWindow._MainWindow__savedOk(fake)
    return fake, emitted, asked


def test_save_writes_back_to_an_lspe_show():
    fake, emitted, asked = _window("/shows/a.lspe")

    assert MainWindow._MainWindow__saveSession(fake) is True
    assert emitted == ["/shows/a.lspe"]
    assert asked == []


@pytest.mark.parametrize("session_file", ["/shows/a.lsp", "/shows/a.LSP", ""])
def test_save_without_an_lspe_file_asks_for_one(session_file):
    # An upstream show, or a show never saved, goes to Save As.
    fake, emitted, asked = _window(session_file)

    assert MainWindow._MainWindow__saveSession(fake) is True
    assert emitted == []
    assert asked == [True]


def test_failed_save_reports_failure():
    # New, Open and Quit discard the session when Save returns True.
    fake, emitted, _ = _window("/shows/a.lspe", saved_after_emit=False)

    assert MainWindow._MainWindow__saveSession(fake) is False
    assert emitted == ["/shows/a.lspe"]


# ── MainWindow.getSaveSessionFile ──────────────────────────────


def _dialog_window(session_file, session_dir="/shows", name="a"):
    return SimpleNamespace(
        _app=SimpleNamespace(
            session=SimpleNamespace(
                session_file=session_file,
                dir=lambda: session_dir,
                name=lambda: name,
            ),
            conf=SimpleNamespace(get=lambda key, default=None: "/last"),
        )
    )


@pytest.fixture
def save_dialog(monkeypatch):
    """Replace the Qt dialogs; record their arguments.

    Set ``answer`` to the path the user picks and ``replace`` to the
    answer to the replace question.
    """
    state = {"answer": "", "kwargs": None, "asked": [], "replace": None}

    def fake_get_save(**kwargs):
        state["kwargs"] = kwargs
        return state["answer"], ""

    def fake_question(parent, title, text, buttons, default):
        state["asked"].append(
            {"parent": parent, "text": text, "default": default}
        )
        return state["replace"]

    monkeypatch.setattr(QFileDialog, "getSaveFileName", fake_get_save)
    monkeypatch.setattr(QMessageBox, "question", fake_question)
    return state


def test_save_dialog_for_an_upstream_show(qapp, save_dialog):
    save_dialog["answer"] = "/shows/a.lspe"
    fake = _dialog_window("/shows/a.lsp")

    path = MainWindow.getSaveSessionFile(fake)

    assert path == "/shows/a.lspe"
    kwargs = save_dialog["kwargs"]
    assert kwargs["directory"] == "/shows/a.lspe"
    assert ".lsp file is not changed" in kwargs["caption"]


def test_save_dialog_for_an_lspe_show(qapp, save_dialog):
    save_dialog["answer"] = "/shows/a.lspe"
    fake = _dialog_window("/shows/a.lspe")

    MainWindow.getSaveSessionFile(fake)

    kwargs = save_dialog["kwargs"]
    assert kwargs["directory"] == "/shows/a.lspe"
    assert "not changed" not in kwargs["caption"]
    assert "*.lspe" in kwargs["filter"]
    assert "*.lsp)" not in kwargs["filter"]
    # Qt's own prompt would name the typed file, not the written one.
    assert kwargs["options"] & QFileDialog.DontConfirmOverwrite


def test_save_dialog_for_an_untitled_show(qapp, save_dialog):
    save_dialog["answer"] = "/shows/new"

    path = MainWindow.getSaveSessionFile(_dialog_window(""))

    assert path == "/shows/new.lspe"
    assert save_dialog["kwargs"]["directory"] == "/last"


def test_save_dialog_turns_a_typed_lsp_name_into_lspe(qapp, save_dialog):
    save_dialog["answer"] = "/shows/new.lsp"

    path = MainWindow.getSaveSessionFile(_dialog_window(""))

    assert path == "/shows/new.lspe"
    assert save_dialog["asked"] == []


@pytest.mark.parametrize("typed", ["b.lsp", "b.lspe", "b"])
@pytest.mark.parametrize("answer, expected", [("yes", True), ("no", False)])
def test_save_dialog_asks_before_replacing_the_written_file(
    qapp, save_dialog, tmp_path, typed, answer, expected
):
    # Whatever was typed, the question is about b.lspe, the file that
    # is really replaced, and it is asked exactly once.
    (tmp_path / "b.lspe").write_text("other show")
    save_dialog["answer"] = str(tmp_path / typed)
    save_dialog["replace"] = (
        QMessageBox.Yes if answer == "yes" else QMessageBox.No
    )
    fake = _dialog_window("")

    path = MainWindow.getSaveSessionFile(fake)

    assert path == (str(tmp_path / "b.lspe") if expected else None)
    assert len(save_dialog["asked"]) == 1
    question = save_dialog["asked"][0]
    assert '"b.lspe"' in question["text"]
    assert question["default"] == QMessageBox.No
    assert question["parent"] is fake


def test_save_dialog_cancelled(qapp, save_dialog):
    save_dialog["answer"] = ""

    assert MainWindow.getSaveSessionFile(_dialog_window("")) is None
    assert save_dialog["asked"] == []
