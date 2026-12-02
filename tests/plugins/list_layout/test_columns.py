# This file is part of Linux Show Player
#
# Copyright 2026 Francesco Ceruti <ceppofrancy@gmail.com>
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

"""Column reorder/toggle (upstream #69) as integrated into the fork."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from lisp.core.has_properties import HasProperties
from lisp.cues.cue_model import CueModel
from lisp.plugins.list_layout.layout import ListLayout
from lisp.plugins.list_layout.list_view import CueListView
from lisp.plugins.list_layout.models import CueListModel
from lisp.ui.icons import IconTheme

IDS = [c.id for c in CueListView.COLUMNS]


@pytest.fixture(autouse=True)
def _icon_theme():
    if IconTheme._GlobalTheme is None:
        IconTheme.set_theme_name("lisp")
    yield


@pytest.fixture
def view(mock_app):
    cue_model = CueModel()
    mock_app.cue_model = cue_model
    fake_app = MagicMock()
    fake_app.pre_arm_manager = None

    with patch(
        "lisp.plugins.list_layout.list_view.Application",
        return_value=fake_app,
    ):
        yield CueListView(CueListModel(cue_model))


@pytest.fixture
def layout(view):
    """A bare ListLayout exposing only the column properties."""
    obj = ListLayout.__new__(ListLayout)
    HasProperties.__init__(obj)
    obj._view = SimpleNamespace(listView=view)
    return obj


def _logical(column_id):
    return IDS.index(column_id)


# --- column definitions -----------------------------------------------------


def test_column_ids_are_unique_and_status_is_first_and_fixed():
    assert len(IDS) == len(set(IDS))
    assert IDS[0] == "status"
    assert CueListView.COLUMNS[0].canHide is False
    # The fork's extra Q# column needs a stable id to be persisted.
    assert "cue_number" in IDS


def test_default_order_matches_definition(view):
    assert view.columnOrder() == IDS


# --- ordering ---------------------------------------------------------------


def test_set_column_order_reorders(view):
    order = ["status", "name", "cue_index"] + [
        i for i in IDS if i not in ("status", "name", "cue_index")
    ]
    view.setColumnOrder(order)
    assert view.columnOrder() == order


def test_partial_order_moves_listed_columns_first(view):
    view.setColumnOrder(["status", "post_wait_time"])
    assert view.columnOrder()[:2] == ["status", "post_wait_time"]
    assert sorted(view.columnOrder()) == sorted(IDS)


def test_status_column_cannot_leave_first_position(view):
    """Indent/branch gutter, pre-arm dots and group outlines are drawn
    relative to the first visual column — status must stay there even
    if a show file says otherwise."""
    view.setColumnOrder(["name", "status", "cue_index"])
    assert view.columnOrder()[0] == "status"
    assert view.columnOrder()[1:3] == ["name", "cue_index"]
    assert view.header().isFirstSectionMovable() is False


def test_unknown_ids_do_not_shift_later_columns(view):
    """Upstream enumerated the raw list, so an unknown id consumed a
    target slot and pushed every later column one place right."""
    view.setColumnOrder(["status", "from_a_newer_build", "name", "cue_index"])
    assert view.columnOrder()[:3] == ["status", "name", "cue_index"]


# --- ListLayout properties --------------------------------------------------


def test_hidden_columns_roundtrip_ignores_unhideable(layout, view):
    layout.hidden_columns = ["cue_index", "post_wait_time", "name", "status"]

    assert view.isColumnHidden(_logical("cue_index"))
    assert view.isColumnHidden(_logical("post_wait_time"))
    assert not view.isColumnHidden(_logical("name"))
    assert not view.isColumnHidden(_logical("status"))
    assert layout.hidden_columns == ["cue_index", "post_wait_time"]


def test_hidden_columns_setter_shows_columns_not_listed(layout, view):
    layout.hidden_columns = ["cue_number"]
    layout.hidden_columns = []
    assert not view.isColumnHidden(_logical("cue_number"))


def test_columns_order_property_roundtrip(layout):
    order = ["status", "action_time"] + [
        i for i in IDS if i not in ("status", "action_time")
    ]
    layout.columns_order = order
    assert layout.columns_order == order


# --- shows saved before the column feature ----------------------------------


def test_legacy_hidden_index_column_is_honoured(layout, view):
    layout.update_properties({"index_column_visible": False})
    assert view.isColumnHidden(_logical("cue_index"))
    assert layout.hidden_columns == ["cue_index"]


def test_legacy_visible_index_column_is_honoured(layout, view):
    layout.update_properties({"index_column_visible": True})
    assert not view.isColumnHidden(_logical("cue_index"))


def test_new_hidden_columns_win_over_legacy_key(layout, view):
    layout.update_properties(
        {"index_column_visible": False, "hidden_columns": ["cue_number"]}
    )
    assert not view.isColumnHidden(_logical("cue_index"))
    assert view.isColumnHidden(_logical("cue_number"))


def test_legacy_key_is_not_saved_back(layout):
    assert "index_column_visible" not in layout.properties_names()
