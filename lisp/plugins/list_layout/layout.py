# This file is part of Linux Show Player
#
# Copyright 2024 Francesco Ceruti <ceppofrancy@gmail.com>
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

import logging

from PyQt5.QtCore import QT_TRANSLATE_NOOP, Qt, QTimer
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import QAction

from lisp.command.group import GroupCuesCommand, UngroupCuesCommand
from lisp.command.model import ModelInsertItemsCommand
from lisp.core.configuration import DummyConfiguration
from lisp.core.properties import ProxyProperty
from lisp.core.signal import Connection
from lisp.cues.cue import Cue, CueAction, CueNextAction
from lisp.layout.cue_layout import CueLayout
from lisp.layout.cue_menu import (
    MENU_PRIORITY_CUE,
    MenuActionsGroup,
    SimpleMenuAction,
)
from lisp.plugins.list_layout.list_view import CueListView
from lisp.plugins.list_layout.models import CueListModel, RunningCueModel
from lisp.plugins.list_layout.view import ListLayoutView
from lisp.plugins.list_layout.find import (
    advance_match,
    find_matches,
    first_match_at_or_after,
)
from lisp.ui.ui_utils import translate
from lisp.ui.widgets.hotkeyedit import keyEventKeySequence


logger = logging.getLogger(__name__)

def _upgrade_legacy_properties(properties):
    """Translate layout properties saved before columns could be toggled.

    Older shows (upstream <= 0.6.5 and this fork until the column
    feature landed) store ``index_column_visible``; map a hidden index
    column onto ``hidden_columns`` unless the show already has that.
    """
    if "index_column_visible" not in properties:
        return properties

    properties = dict(properties)
    visible = properties.pop("index_column_visible")
    if not visible and "hidden_columns" not in properties:
        properties["hidden_columns"] = ["cue_index"]

    return properties


class ListLayout(CueLayout):
    NAME = QT_TRANSLATE_NOOP("LayoutName", "List Layout")
    DESCRIPTION = QT_TRANSLATE_NOOP(
        "LayoutDescription", "Organize the cues in a list"
    )
    DETAILS = [
        QT_TRANSLATE_NOOP(
            "LayoutDetails", "SHIFT + Space or Double-Click to edit a cue"
        ),
        QT_TRANSLATE_NOOP(
            "LayoutDetails", "To copy cues drag them while pressing CTRL"
        ),
        QT_TRANSLATE_NOOP("LayoutDetails", "To move cues drag them"),
    ]
    Config = DummyConfiguration()

    auto_continue = ProxyProperty()
    dbmeters_visible = ProxyProperty()
    volume_indicators_visible = ProxyProperty()
    seek_sliders_visible = ProxyProperty()
    hidden_columns = ProxyProperty()
    columns_order = ProxyProperty()
    accurate_time = ProxyProperty()
    selection_mode = ProxyProperty()
    view_sizes = ProxyProperty()
    go_key_disabled_while_playing = ProxyProperty()

    def __init__(self, application):
        super().__init__(application)
        self._list_model = CueListModel(self.cue_model)
        self._list_model.item_added.connect(self.__cue_added)
        self._running_model = RunningCueModel(self.cue_model)
        self._go_timer = QTimer()
        self._go_timer.setSingleShot(True)
        # Coalesce rubber-band / multi-range selection changes into one
        # selection_changed emit per event-loop tick.
        self._selection_emit_timer = QTimer()
        self._selection_emit_timer.setSingleShot(True)
        self._selection_emit_timer.setInterval(0)
        self._selection_emit_timer.timeout.connect(
            self.selection_changed.emit
        )

        self._view = ListLayoutView(
            self._list_model, self._running_model, self.Config
        )
        self._view.setResizeHandlesEnabled(False)
        # GO button
        self._view.goButton.clicked.connect(self.__go_slot)
        # Global actions
        self._view.controlButtons.stopButton.clicked.connect(self.stop_all)
        self._view.controlButtons.pauseButton.clicked.connect(self.pause_all)
        self._view.controlButtons.fadeInButton.clicked.connect(self.fadein_all)
        self._view.controlButtons.fadeOutButton.clicked.connect(
            self.fadeout_all
        )
        self._view.controlButtons.resumeButton.clicked.connect(self.resume_all)
        self._view.controlButtons.interruptButton.clicked.connect(
            self.interrupt_all
        )
        # Cue list
        self._view.listView.contextMenuInvoked.connect(self._context_invoked)
        self._view.listView.keyPressed.connect(self._key_pressed)
        self._view.listView.itemSelectionChanged.connect(
            self._selection_emit_timer.start
        )
        self._view.listView.standbyChanged.connect(
            self._on_standby_changed_index
        )

        # Find & jump bar
        self._find_matches = []
        self._find_pos = -1
        # After a recompute the pointer is *positioned* on the first
        # match at/after standby but has not yet jumped there. The first
        # next/prev lands on that match; only subsequent presses advance.
        self._find_landed = False
        self._view.findBar.queryChanged.connect(self._on_find_input_changed)
        self._view.findBar.colorChanged.connect(self._on_find_input_changed)
        self._view.findBar.findNext.connect(self._find_next)
        self._view.findBar.findPrev.connect(self._find_prev)
        self._view.findBar.closed.connect(self._close_find)
        # Keep matches/dimming coherent while the bar is open.
        self._list_model.item_added.connect(self._on_model_changed_find)
        self._list_model.item_moved.connect(self._on_model_changed_find)
        self._list_model.item_removed.connect(self._on_model_changed_find)

        # Layout menu
        layout_menu = self.app.window.menuLayout

        self.show_dbmeter_action = QAction(layout_menu)
        self.show_dbmeter_action.setCheckable(True)
        self.show_dbmeter_action.triggered.connect(self._set_dbmeters_visible)
        layout_menu.addAction(self.show_dbmeter_action)

        self.show_volume_indicator_action = QAction(layout_menu)
        self.show_volume_indicator_action.setCheckable(True)
        self.show_volume_indicator_action.triggered.connect(
            self._set_volume_indicators_visible
        )
        layout_menu.addAction(self.show_volume_indicator_action)

        self.show_seek_action = QAction(layout_menu)
        self.show_seek_action.setCheckable(True)
        self.show_seek_action.triggered.connect(self._set_seeksliders_visible)
        layout_menu.addAction(self.show_seek_action)

        self.show_accurate_action = QAction(layout_menu)
        self.show_accurate_action.setCheckable(True)
        self.show_accurate_action.triggered.connect(self._set_accurate_time)
        layout_menu.addAction(self.show_accurate_action)

        self.auto_continue_action = QAction(layout_menu)
        self.auto_continue_action.setCheckable(True)
        self.auto_continue_action.triggered.connect(self._set_auto_continue)
        layout_menu.addAction(self.auto_continue_action)

        self.selection_mode_action = QAction(layout_menu)
        self.selection_mode_action.setCheckable(True)
        self.selection_mode_action.triggered.connect(self._set_selection_mode)
        self.selection_mode_action.setShortcut(QKeySequence("Ctrl+Alt+S"))
        layout_menu.addAction(self.selection_mode_action)

        self.go_key_disabled_while_playing_action = QAction(layout_menu)
        self.go_key_disabled_while_playing_action.setCheckable(True)
        self.go_key_disabled_while_playing_action.triggered.connect(
            self._set_go_key_disabled_while_playing
        )
        layout_menu.addAction(self.go_key_disabled_while_playing_action)

        self.collapse_all_action = QAction(layout_menu)
        self.collapse_all_action.setShortcut(
            QKeySequence("Ctrl+Shift+[")
        )
        self.collapse_all_action.triggered.connect(
            self._collapse_all_groups
        )
        layout_menu.addAction(self.collapse_all_action)

        self.expand_all_action = QAction(layout_menu)
        self.expand_all_action.setShortcut(
            QKeySequence("Ctrl+Shift+]")
        )
        self.expand_all_action.triggered.connect(
            self._expand_all_groups
        )
        layout_menu.addAction(self.expand_all_action)

        self.find_action = QAction(layout_menu)
        self.find_action.setShortcut(QKeySequence("Ctrl+F"))
        self.find_action.triggered.connect(self._toggle_find)
        layout_menu.addAction(self.find_action)

        layout_menu.addSeparator()

        self.enable_view_resize_action = QAction(layout_menu)
        self.enable_view_resize_action.setCheckable(True)
        self.enable_view_resize_action.triggered.connect(
            self._set_view_resize_enabled
        )
        layout_menu.addAction(self.enable_view_resize_action)

        self.reset_size_action = QAction(layout_menu)
        self.reset_size_action.triggered.connect(self._view.resetSize)
        layout_menu.addAction(self.reset_size_action)

        # Load settings
        self._set_seeksliders_visible(ListLayout.Config["show.seekSliders"])
        self._set_accurate_time(ListLayout.Config["show.accurateTime"])
        self._set_dbmeters_visible(ListLayout.Config["show.dBMeters"])
        # .get() with default: users whose saved list_layout.json
        # predates this feature have a "show" block without the new
        # key, and path-style Config[...] lookup does not layer over
        # plugin defaults for nested keys.
        self._set_volume_indicators_visible(
            ListLayout.Config.get("show.volumeIndicators", False)
        )
        self._set_selection_mode(ListLayout.Config["selectionMode"])
        self._set_auto_continue(ListLayout.Config["autoContinue"])
        self._set_go_key_disabled_while_playing(
            ListLayout.Config["goKeyDisabledWhilePlaying"]
        )

        self._view.listView.setAutoExpand(
            ListLayout.Config.get("autoExpandOnPlay", True)
        )

        # Context menu actions
        self._edit_actions_group = MenuActionsGroup(priority=MENU_PRIORITY_CUE)
        self._edit_actions_group.add(
            SimpleMenuAction(
                translate("ListLayout", "Clone cue"),
                self._clone_cue,
                translate("ListLayout", "Clone selected"),
                self._clone_cues,
            ),
            SimpleMenuAction(
                translate("ListLayout", "Remove cue"),
                self._remove_cue,
                translate("ListLayout", "Remove selected"),
                self._remove_cues,
            ),
        )

        self.CuesMenu.add(self._edit_actions_group)

        # Group/Ungroup context menu actions
        self._group_actions_group = MenuActionsGroup(
            priority=MENU_PRIORITY_CUE
        )
        self._group_actions_group.add(
            SimpleMenuAction(
                translate("ListLayout", "Ungroup"),
                self._ungroup_cue,
                translate("ListLayout", "Ungroup"),
                self._ungroup_cues,
            ),
            SimpleMenuAction(
                translate("ListLayout", "Group selected"),
                self._group_single_cue,
                translate("ListLayout", "Group selected"),
                self._group_cues,
            ),
        )
        self.CuesMenu.add(self._group_actions_group)

        self.retranslate()

    def retranslate(self):
        self.show_dbmeter_action.setText(
            translate("ListLayout", "Show dB-meters")
        )
        self.show_volume_indicator_action.setText(
            translate("ListLayout", "Show volume indicators")
        )
        self.show_seek_action.setText(translate("ListLayout", "Show seek-bars"))
        self.show_accurate_action.setText(
            translate("ListLayout", "Show accurate time")
        )
        self.auto_continue_action.setText(
            translate("ListLayout", "Auto-select next cue")
        )
        self.selection_mode_action.setText(
            translate("ListLayout", "Selection mode")
        )
        self.enable_view_resize_action.setText(
            translate("ListLayout", "Show resize handles")
        )
        self.reset_size_action.setText(
            translate("ListLayout", "Restore default size")
        )
        self.go_key_disabled_while_playing_action.setText(
            translate("ListLayout", "Disable GO Key While Playing")
        )
        self.collapse_all_action.setText(
            translate("ListLayout", "Collapse all groups")
        )
        self.expand_all_action.setText(
            translate("ListLayout", "Expand all groups")
        )
        self.find_action.setText(translate("ListLayout", "Find cue…"))

    @property
    def model(self):
        return self._list_model

    @property
    def view(self):
        return self._view

    def cues(self, cue_type=Cue):
        yield from self._list_model

    def standby_index(self):
        return self._view.listView.standbyIndex()

    def set_standby_index(self, index):
        self._view.listView.setStandbyIndex(index)

    def go(self, action=CueAction.Default, advance=1):
        standby_cue = self.standby_cue()
        if standby_cue is None:
            return

        # Child cues are triggered by their group, not by GO
        if (
            standby_cue.group_id
            and self.app.cue_model.get(standby_cue.group_id)
            is not None
        ):
            return

        # GO on a disabled standby is a no-op — do not fire the
        # cue, do not advance standby. The operator must manually
        # move standby off the disabled row. (Auto-continue AFTER
        # a successful GO still skips disabled cues, below.)
        if standby_cue.effective_disabled:
            return

        if standby_cue.execute(action) is False:
            return

        self.cue_executed.emit(standby_cue)

        if self.auto_continue:
            self._advance_standby_past_children(advance)

    def _advance_standby_past_children(self, advance=1):
        """Advance standby, skipping grouped children and disabled cues."""
        while True:
            prev = self.standby_index()
            self.set_standby_index(prev + advance)
            if self.standby_index() == prev:
                break  # End of list
            cue = self.standby_cue()
            if cue is None:
                break
            if (
                cue.group_id
                and self.app.cue_model.get(cue.group_id)
                is not None
            ):
                continue  # Skip grouped child
            if cue.effective_disabled:
                continue  # Skip disabled cue
            break

    def _on_standby_changed_index(self, index: int):
        """Bridge standbyChanged(int) → standby_changed(Cue | None)."""
        try:
            cue = self.cue_at(index) if index >= 0 else None
        except IndexError:
            cue = None
        self.standby_changed.emit(cue)

    def cue_at(self, index):
        return self._list_model.item(index)

    def selected_cues(self, cue_type=Cue):
        for item in self._view.listView.selectedItems():
            yield item.cue

    def finalize(self):
        # Clean layout menu
        self.app.window.menuLayout.clear()
        # Clean context-menu
        self.CuesMenu.remove(self._edit_actions_group)
        self.CuesMenu.remove(self._group_actions_group)
        # Remove reference cycle
        del self._edit_actions_group
        del self._group_actions_group

    def select_all(self, cue_type=Cue):
        if self.selection_mode:
            for item in self._view.listView.iterAllItems():
                if isinstance(item.cue, cue_type):
                    item.setSelected(True)

    def deselect_all(self, cue_type=Cue):
        for item in self._view.listView.iterAllItems():
            if isinstance(item.cue, cue_type):
                item.setSelected(False)

    def invert_selection(self):
        if self.selection_mode:
            for item in self._view.listView.iterAllItems():
                item.setSelected(not item.isSelected())

    def _key_pressed(self, event):
        event.ignore()
        if not event.isAutoRepeat():
            sequence = keyEventKeySequence(event)
            goSequence = QKeySequence(
                ListLayout.Config["goKey"], QKeySequence.NativeText
            )
            if sequence in goSequence:
                event.accept()
                if not (
                    self.go_key_disabled_while_playing
                    and len(self._running_model)
                ):
                    self.__go_slot()
            elif sequence == QKeySequence.Delete:
                event.accept()
                self._remove_cues(self.selected_cues())
            else:
                self.key_pressed.emit(event)

    @go_key_disabled_while_playing.set
    def _set_go_key_disabled_while_playing(self, enable):
        self.go_key_disabled_while_playing_action.setChecked(enable)

    @go_key_disabled_while_playing.get
    def _get_go_key_disabled_while_playing(self):
        return self.go_key_disabled_while_playing_action.isChecked()

    @accurate_time.set
    def _set_accurate_time(self, accurate):
        self.show_accurate_action.setChecked(accurate)
        self._view.runView.accurate_time = accurate

    @accurate_time.get
    def _get_accurate_time(self):
        return self.show_accurate_action.isChecked()

    @auto_continue.set
    def _set_auto_continue(self, enable):
        self.auto_continue_action.setChecked(enable)

    @auto_continue.get
    def _get_auto_select_next(self):
        return self.auto_continue_action.isChecked()

    @seek_sliders_visible.set
    def _set_seeksliders_visible(self, visible):
        self.show_seek_action.setChecked(visible)
        self._view.runView.seek_visible = visible

    @seek_sliders_visible.get
    def _get_seeksliders_visible(self):
        return self.show_seek_action.isChecked()

    @dbmeters_visible.set
    def _set_dbmeters_visible(self, visible):
        self.show_dbmeter_action.setChecked(visible)
        self._view.runView.dbmeter_visible = visible

    @dbmeters_visible.get
    def _get_dbmeters_visible(self):
        return self.show_dbmeter_action.isChecked()

    @volume_indicators_visible.set
    def _set_volume_indicators_visible(self, visible):
        self.show_volume_indicator_action.setChecked(visible)
        self._view.runView.volume_indicator_visible = visible

    @volume_indicators_visible.get
    def _get_volume_indicators_visible(self):
        return self.show_volume_indicator_action.isChecked()

    def update_properties(self, properties):
        super().update_properties(_upgrade_legacy_properties(properties))

    @hidden_columns.get
    def _get_hidden_columns(self):
        columns = []
        for i, column in enumerate(CueListView.COLUMNS):
            if column.canHide and self._view.listView.isColumnHidden(i):
                columns.append(column.id)

        return columns

    @columns_order.get
    def _get_column_order(self):
        return self._view.listView.columnOrder()

    @columns_order.set
    def _set_column_order(self, column_order):
        if not isinstance(column_order, list):
            logger.warning(f"Ignoring invalid columns_order: {column_order!r}")
            return

        self._view.listView.setColumnOrder(column_order)

    @hidden_columns.set
    def _set_hidden_columns(self, hidden_columns: list):
        if not isinstance(hidden_columns, list):
            logger.warning(
                f"Ignoring invalid hidden_columns: {hidden_columns!r}"
            )
            hidden_columns = []

        for i, column in enumerate(CueListView.COLUMNS):
            if column.canHide and column.id in hidden_columns:
                self._view.listView.hideColumn(i)
            else:
                self._view.listView.showColumn(i)

    @selection_mode.set
    def _set_selection_mode(self, enable):
        self.selection_mode_action.setChecked(enable)
        if enable:
            self._view.listView.setSelectionMode(CueListView.ExtendedSelection)

            standby = self.standby_index()
            if standby >= 0:
                item = self._view.listView.cueItemAt(standby)
                if item is not None:
                    item.setSelected(True)
        else:
            self.deselect_all()
            self._view.listView.setSelectionMode(CueListView.NoSelection)

    @selection_mode.get
    def _get_selection_mode(self):
        return self.selection_mode_action.isChecked()

    @view_sizes.get
    def _get_view_sizes(self):
        return self._view.getSplitterSizes()

    @view_sizes.set
    def _set_view_sizes(self, sizes):
        self._view.setSplitterSize(sizes)

    def _set_view_resize_enabled(self, enabled):
        self.enable_view_resize_action.setChecked(enabled)
        self._view.setResizeHandlesEnabled(enabled)

    def _collapse_all_groups(self):
        from lisp.plugins.action_cues.group_cue import GroupCue

        self._view.listView.blockSignals(True)
        try:
            for i in range(
                self._view.listView.topLevelItemCount()
            ):
                item = self._view.listView.topLevelItem(i)
                if isinstance(item.cue, GroupCue):
                    item.setExpanded(False)
                    item.cue.collapsed = True
        finally:
            self._view.listView.blockSignals(False)

    def _expand_all_groups(self):
        from lisp.plugins.action_cues.group_cue import GroupCue

        self._view.listView.blockSignals(True)
        try:
            for i in range(
                self._view.listView.topLevelItemCount()
            ):
                item = self._view.listView.topLevelItem(i)
                if isinstance(item.cue, GroupCue):
                    item.setExpanded(True)
                    item.cue.collapsed = False
        finally:
            self._view.listView.blockSignals(False)

    def _on_find_input_changed(self, _value=None):
        self._recompute_find()

    def _on_model_changed_find(self, *_args):
        if self._view.findBar.isVisible():
            self._recompute_find()

    def _on_cue_prop_changed_find(self, _cue, property_name, _value):
        # Only the properties a search can match on matter; ignore the
        # flood of other property_changed emissions (position, volume…).
        if property_name in ("name", "cue_number", "color_name") and (
            self._view.findBar.isVisible()
        ):
            self._recompute_find()

    def _recompute_find(self):
        bar = self._view.findBar
        text = bar.query()
        color = bar.color()
        self._find_matches = find_matches(self._list_model, text, color)
        active = bool(text or color)

        match_ids = set()
        for index in self._find_matches:
            cue = self.cue_at(index)
            if cue is not None:
                match_ids.add(cue.id)
        # Only dim when there is at least one match to highlight: a query
        # (or colour) that matches nothing must leave the list fully
        # readable rather than greying every row.
        self._view.listView.set_search_dim(
            match_ids, active and bool(self._find_matches)
        )

        if self._find_matches:
            self._find_pos = first_match_at_or_after(
                self._find_matches, self.standby_index()
            )
        else:
            self._find_pos = -1
        # Pointer is positioned but no jump has happened yet.
        self._find_landed = False
        self._update_find_counter()

    def _update_find_counter(self):
        total = len(self._find_matches)
        current = self._find_pos + 1 if self._find_pos >= 0 else 0
        self._view.findBar.setMatchCounter(current, total)

    def _find_next(self):
        self._find_step(1)

    def _find_prev(self):
        self._find_step(-1)

    def _find_step(self, step):
        if not self._find_matches:
            return
        count = len(self._find_matches)
        if not self._find_landed:
            # First jump after a recompute: land on the already-seeded
            # position (the first match at/after standby) for "next";
            # for "prev" step one back so we land on the match before
            # the cursor. Only later presses advance from there.
            self._find_landed = True
            if step < 0:
                self._find_pos = advance_match(self._find_pos, count, step)
        else:
            self._find_pos = advance_match(self._find_pos, count, step)
        index = self._find_matches[self._find_pos]
        self._expand_find_ancestors(index)
        self.set_standby_index(index)
        self._update_find_counter()

    def _expand_find_ancestors(self, index):
        """Expand any collapsed groups that contain the target cue so
        the jumped-to row is actually visible."""
        cue = self.cue_at(index)
        if cue is None:
            return
        gid = cue.group_id
        seen = set()
        while gid and gid not in seen:
            seen.add(gid)
            group = self.app.cue_model.get(gid)
            if group is None:
                break
            item = self._view.listView.cueItemAt(group.index)
            if item is not None:
                item.setExpanded(True)
            gid = group.group_id

    def _toggle_find(self):
        bar = self._view.findBar
        if bar.isVisible():
            self._close_find()
        else:
            bar.show()
            bar.focusQuery()
            self._recompute_find()

    def _close_find(self):
        self._view.findBar.hide()
        self._view.listView.set_search_dim(set(), False)
        self._find_matches = []
        self._find_pos = -1
        self._find_landed = False
        self._view.listView.setFocus()

    def _context_invoked(self, event):
        # This is called in response to CueListView context-events
        if self._view.listView.itemAt(event.pos()) is not None:
            cues = list(self.selected_cues())
            if not cues:
                item = self._view.listView.itemAt(event.pos())
                if item is not None:
                    cues.append(item.cue)
                else:
                    return

            self.show_cue_context_menu(cues, event.globalPos())
        else:
            self.show_context_menu(event.globalPos())

    def _clone_cue(self, cue):
        self._clone_cues((cue,))

    def _clone_cues(self, cues):
        for pos, cue in enumerate(cues, cues[-1].index + 1):
            clone = self.app.cue_factory.clone_cue(cue)
            clone.name = translate("ListLayout", "Copy of {}").format(
                clone.name
            )

            self.app.commands_stack.do(
                ModelInsertItemsCommand(self.model, pos, clone)
            )

    def _group_single_cue(self, cue):
        """Wrap a single cue in a group."""
        self._group_cues([cue])

    def _group_cues(self, cues):
        # Filter out cues that are already in a live group. Stale
        # group_id (parent deleted) is allowed. GroupCues are
        # accepted as children to support nested groups.
        cues = [
            c for c in cues
            if not c.group_id
            or self.app.cue_model.get(c.group_id) is None
        ]
        if len(cues) < 1:
            return

        # Cycle guard: abort if any cue's ancestor chain contains
        # another selected cue. Covers both corrupted sessions
        # (group_id loops) and direct callers that bypass the
        # live-parent filter above. Walk each cue's group_id chain;
        # abort if any ancestor is in the selection set.
        selection_ids = {c.id for c in cues}
        for cue in cues:
            gid = cue.group_id
            visited = set()
            while gid and gid not in visited:
                if gid in selection_ids:
                    # ancestor of `cue` is also in the selection -
                    # silent abort, mirroring the empty-filter case.
                    return
                visited.add(gid)
                parent = self.app.cue_model.get(gid)
                if parent is None:
                    break
                gid = parent.group_id

        self.app.commands_stack.do(
            GroupCuesCommand(self.app, self._list_model, cues)
        )

    def _find_group_cue(self, cue):
        """Return the GroupCue for a cue (itself or its parent)."""
        from lisp.plugins.action_cues.group_cue import GroupCue

        if isinstance(cue, GroupCue):
            return cue
        if cue.group_id:
            group = self.app.cue_model.get(cue.group_id)
            if isinstance(group, GroupCue):
                return group
        return None

    def _ungroup_cue(self, cue):
        group = self._find_group_cue(cue)
        if group is not None:
            self.app.commands_stack.do(
                UngroupCuesCommand(
                    self.app, self._list_model, group
                )
            )

    def _ungroup_cues(self, cues):
        seen = set()
        for cue in cues:
            group = self._find_group_cue(cue)
            if group is not None and group.id not in seen:
                seen.add(group.id)
                self.app.commands_stack.do(
                    UngroupCuesCommand(
                        self.app, self._list_model, group
                    )
                )

    def __go_slot(self):
        if not self._go_timer.isActive():
            action = CueAction(ListLayout.Config.get("goAction"))
            self.go(action=action)

            self._go_timer.setInterval(ListLayout.Config.get("goDelay"))
            self._go_timer.start()

    def __cue_added(self, cue):
        cue.next.connect(self.__cue_next, Connection.QtQueued)
        # Keep an open find coherent when a cue's searchable properties
        # are edited in place (e.g. renamed/recoloured via the inspector).
        # Queued so the recompute (which touches Qt widgets) always runs on
        # the main thread, even if a property is mutated from a worker
        # thread (e.g. an OSC/MIDI controller renaming a cue).
        cue.property_changed.connect(
            self._on_cue_prop_changed_find, Connection.QtQueued
        )

    def __cue_next(self, cue):
        try:
            # If this cue is a child of a group, the group manages
            # sequencing — don't advance in the main list.
            if (
                cue.group_id
                and self.app.cue_model.get(cue.group_id) is not None
            ):
                return

            # Find the next playable cue, skipping both grouped
            # children (the group manages them) and disabled cues.
            next_index = cue.index + 1
            next_cue = None
            while next_index < len(self._list_model):
                candidate = self._list_model.item(next_index)
                if (
                    candidate.group_id
                    and self.app.cue_model.get(
                        candidate.group_id
                    ) is not None
                ):
                    next_index += 1
                    continue
                if candidate.effective_disabled:
                    next_index += 1
                    continue
                next_cue = candidate
                break

            if next_cue is None:
                return  # No more playable cues

            action = CueNextAction(cue.next_action)
            if (
                action == CueNextAction.SelectAfterEnd
                or action == CueNextAction.SelectAfterWait
            ):
                self.set_standby_index(next_index)
            else:
                if next_cue.execute() is False:
                    return

                if self.auto_continue and next_cue is self.standby_cue():
                    self._advance_standby_past_children()
        except (IndexError, KeyError):
            pass
