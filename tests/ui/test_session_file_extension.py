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

import logging
from types import SimpleNamespace

import pytest

from lisp.ui import mainwindow as mainwindow_module


@pytest.fixture
def Application(qapp):
    # Importing lisp.application needs the QApplication.
    from lisp.application import Application

    return Application


def test_save_to_file_refuses_upstream_lsp(Application, tmp_path, caplog):
    show = tmp_path / "show.lsp"
    show.write_text("original")
    fake = SimpleNamespace(session=SimpleNamespace(session_file=str(show)))

    with caplog.at_level(logging.ERROR):
        Application._Application__save_to_file(fake, str(show))

    assert show.read_text() == "original"
    assert fake.session.session_file == str(show)
    assert ".lspe" in caplog.text


def _window(session_file, saved_with_name=True):
    emitted = []
    fake = SimpleNamespace(
        inspectorPanel=SimpleNamespace(flush=lambda: None),
        _app=SimpleNamespace(
            session=SimpleNamespace(session_file=session_file)
        ),
        save_session=SimpleNamespace(emit=emitted.append),
        _MainWindow__saveWithName=lambda: saved_with_name,
    )
    return fake, emitted


def test_save_writes_back_to_an_lspe_show():
    fake, emitted = _window("/shows/a.lspe")

    assert mainwindow_module.MainWindow._MainWindow__saveSession(fake)
    assert emitted == ["/shows/a.lspe"]


def test_save_on_an_upstream_show_asks_for_a_new_file():
    asked = []
    fake, emitted = _window("/shows/a.lsp")
    fake._MainWindow__saveWithName = lambda: asked.append(True) or True

    assert mainwindow_module.MainWindow._MainWindow__saveSession(fake)
    assert emitted == []
    assert asked == [True]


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
    """Replace the Qt save dialog; record its arguments, return `answer`."""
    state = {"answer": "", "kwargs": None, "asked": []}

    def fake_get_save(**kwargs):
        state["kwargs"] = kwargs
        return state["answer"], ""

    def fake_question(*args):
        state["asked"].append(args)
        return state.get("replace", mainwindow_module.QMessageBox.No)

    monkeypatch.setattr(
        mainwindow_module.QFileDialog, "getSaveFileName", fake_get_save
    )
    monkeypatch.setattr(
        mainwindow_module.QMessageBox, "question", fake_question
    )
    return state


def test_save_dialog_suggests_lspe_for_an_upstream_show(qapp, save_dialog):
    save_dialog["answer"] = "/shows/a.lspe"
    fake = _dialog_window("/shows/a.lsp")

    path = mainwindow_module.MainWindow.getSaveSessionFile(fake)

    assert path == "/shows/a.lspe"
    assert save_dialog["kwargs"]["directory"] == "/shows/a.lspe"
    assert ".lsp file is not changed" in save_dialog["kwargs"]["caption"]


def test_save_dialog_turns_a_typed_lsp_name_into_lspe(qapp, save_dialog):
    save_dialog["answer"] = "/shows/new.lsp"

    path = mainwindow_module.MainWindow.getSaveSessionFile(_dialog_window(""))

    assert path == "/shows/new.lspe"
    assert save_dialog["asked"] == []


def test_save_dialog_asks_before_replacing_the_renamed_file(
    qapp, save_dialog, tmp_path
):
    # The dialog confirmed "b.lsp"; the fork would write "b.lspe",
    # which already exists, so it must ask again.
    (tmp_path / "b.lspe").write_text("other show")
    save_dialog["answer"] = str(tmp_path / "b.lsp")

    path = mainwindow_module.MainWindow.getSaveSessionFile(_dialog_window(""))

    assert path is None
    assert len(save_dialog["asked"]) == 1


def test_save_dialog_cancelled(qapp, save_dialog):
    save_dialog["answer"] = ""

    assert (
        mainwindow_module.MainWindow.getSaveSessionFile(_dialog_window(""))
        is None
    )
