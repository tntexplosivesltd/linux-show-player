# This file is part of Linux Show Player
#
# Copyright 2018 Francesco Ceruti <ceppofrancy@gmail.com>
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

import json
import logging
from os.path import exists, dirname, abspath, basename, realpath

from PyQt5.QtWidgets import QDialog, qApp

from lisp import layout, __version__ as lisp_version, APP_DIR
from lisp.command.stack import CommandsStack
from lisp.core.configuration import Configuration, DummyConfiguration
from lisp.core.exclusive_manager import ExclusiveManager
from lisp.core.session import (
    Session,
    SessionMigrator,
    backup_session_file,
    is_legacy_session_file,
)
from lisp.core.signal import Signal
from lisp.core.singleton import Singleton
from lisp.core.util import filter_live_properties
from lisp.cues.cue import Cue
from lisp.cues.cue_factory import CueFactory
from lisp.cues.cue_model import CueModel
from lisp.cues.cue_number import is_collision, next_cue_number
from lisp.cues.media_cue import MediaCue
from lisp.cues.pre_arm_manager import PreArmManager
from lisp.layout.cue_layout import CueLayout
from lisp.plugins import get_plugins
from lisp.ui.layoutselect import LayoutSelect
from lisp.ui.mainwindow import MainWindow
from lisp.ui.settings.app_configuration import AppConfigurationDialog
from lisp.ui.settings.app_pages.cue import CueAppSettings
from lisp.ui.settings.app_pages.general import AppGeneral
from lisp.ui.settings.app_pages.layouts import LayoutsSettings
from lisp.ui.settings.app_pages.plugins import PluginsSettings
from lisp.ui.settings.cue_pages.cue_general import (
    CueGeneralSettingsPage,
    CueTimingPage,
)
from lisp.ui.settings.cue_pages.media_cue import MediaCueSettings
from lisp.ui.settings.cue_settings import CueSettingsRegistry
from lisp.ui.ui_utils import translate

logger = logging.getLogger(__name__)


class Application(metaclass=Singleton):
    def __init__(self, app_conf=DummyConfiguration()):
        self.session_created = Signal()
        self.session_loaded = Signal()
        self.session_before_finalize = Signal()
        self.notify = Signal()

        self.__conf = app_conf
        self.__cue_factory = CueFactory(self)
        self.__cue_model = CueModel()
        self.__cue_model.item_added.connect(self.__assign_cue_number)
        self.__exclusive_manager = ExclusiveManager(self)
        self.__session = None
        self.pre_arm_manager = PreArmManager(self)
        self.session_created.connect(self.__wire_layout_for_pre_arm)
        self.__commands_stack = CommandsStack()
        self.__main_window = MainWindow(self)

        # Register general settings widget
        AppConfigurationDialog.registerSettingsPage(
            "general", AppGeneral, self.__conf
        )
        AppConfigurationDialog.registerSettingsPage(
            "general.cue", CueAppSettings, self.__conf
        )
        AppConfigurationDialog.registerSettingsPage(
            "layouts", LayoutsSettings, self.__conf
        )
        AppConfigurationDialog.registerSettingsPage(
            "plugins", PluginsSettings, self.__conf
        )

        # Register common cue-settings widgets
        CueSettingsRegistry().add(CueGeneralSettingsPage, Cue)
        CueSettingsRegistry().add(CueTimingPage, Cue)
        CueSettingsRegistry().add(MediaCueSettings, MediaCue)

        # Connect mainWindow actions
        self.__main_window.new_session.connect(self.__new_session_dialog)
        self.__main_window.save_session.connect(self.__save_to_file)
        self.__main_window.open_session.connect(self.__load_from_file)

    @property
    def conf(self) -> Configuration:
        return self.__conf

    @property
    def session(self) -> Session:
        return self.__session

    @property
    def window(self) -> MainWindow:
        return self.__main_window

    @property
    def layout(self) -> CueLayout:
        return self.__session.layout

    @property
    def cue_model(self) -> CueModel:
        return self.__cue_model

    @property
    def cue_factory(self) -> CueFactory:
        return self.__cue_factory

    @property
    def commands_stack(self) -> CommandsStack:
        return self.__commands_stack

    @property
    def exclusive_manager(self) -> ExclusiveManager:
        return self.__exclusive_manager

    def start(self, session_file=""):
        self.__main_window.showRestored()

        if exists(session_file):
            self.__load_from_file(session_file)
        else:
            layout_name = self.conf.get("layout.default", "nodefault")

            if layout_name.lower() != "nodefault":
                self.__new_session(layout.get_layout(layout_name))
            else:
                self.__new_session_dialog()

    def finalize(self):
        self.__delete_session()

        self.__cue_model = None
        self.__main_window = None

    def __assign_cue_number(self, cue):
        """Ensure the freshly-added `cue` has a unique `cue_number`.

        Three cases:
        - Empty: assign the next free integer.
        - Already unique: leave alone (covers session reload of a
          previously-numbered cue).
        - Collides with an existing entry: rewrite the freshly-added
          cue's number to the next free integer. Defensive against
          corrupt sessions or programmatic add paths that skip the
          inspector's per-key uniqueness check.
        """
        if not cue.cue_number:
            cue.cue_number = next_cue_number(self.__cue_model, exclude=cue)
        elif is_collision(self.__cue_model, cue.cue_number, exclude=cue):
            cue.cue_number = next_cue_number(self.__cue_model, exclude=cue)

    def __new_session_dialog(self):
        """Show the layout-selection dialog"""
        try:
            # Prompt the user for a new layout
            dialog = LayoutSelect(self, parent=self.window)
            if dialog.exec() == QDialog.Accepted:
                # If a file is selected load it, otherwise load the layout
                if dialog.sessionPath:
                    self.__load_from_file(dialog.sessionPath)
                else:
                    self.__new_session(dialog.selected())
            else:
                if self.__session is None:
                    # If the user close the dialog, and no layout exists
                    # the application is closed
                    qApp.quit()
        except Exception:
            logger.critical(
                translate("ApplicationError", "Startup error"), exc_info=True
            )
            qApp.quit()

    def __new_session(self, layout):
        self.__delete_session()
        self.__session = Session(layout(application=self))

        self.session_created.emit(self.session)

    def __delete_session(self):
        if self.__session is not None:
            self.session_before_finalize.emit(self.session)

            self.__session.finalize()
            self.__commands_stack.clear()

    def __save_to_file(self, session_file):
        """Save the current session into a file.

        :return: True if the file was written. Callers that connect
            through a Qt signal can't see this; they check
            ``commands_stack.is_saved()`` instead.
        """
        if is_legacy_session_file(session_file):
            # Upstream LiSP opens .lsp files and would drop the cues it
            # doesn't know; the fork only ever writes .lspe. Log, don't
            # raise: this runs as a Qt slot, where an exception aborts.
            logger.error(
                translate(
                    "ApplicationError",
                    'Not saving to "{}": Linux Show Player Extended saves '
                    "sessions as .lspe, so the original LiSP show is "
                    "left unchanged.",
                ).format(session_file)
            )
            return False

        # Cue properties store media paths relative to the session
        # file, so the new path must be set before serialising. Undo
        # it if the save fails, so the title and the next Save don't
        # point at a file that was never written.
        previous_file = self.session.session_file
        self.session.session_file = session_file

        # Get session settings
        session_props = self.session.properties()
        session_props.pop("session_file", None)

        # Get session cues
        session_cues = []
        for cue in self.layout.cues():
            session_cues.append(cue.properties(filter=filter_live_properties))

        session_dict = {
            "meta": {
                "version": lisp_version,
                "plugins": {
                    name: plugin.Version for name, plugin in get_plugins()
                },
            },
            "session": session_props,
            "cues": session_cues,
        }

        if self.conf.get("session.minSave", False):
            dump_options = {"separators": (",", ":")}
        else:
            dump_options = {"sort_keys": True, "indent": 4}

        # Serialize the session in a JSON string, and overwrite the active session file
        try:
            session_json = json.dumps(session_dict, **dump_options)
        except TypeError:
            logger.exception(
                translate(
                    "ApplicationError",
                    "Saving your session failed due to bad data.\n"
                    "The file still contains your last successful save and has not been overwritten.\n\n"
                    "This is likely because of corrupted data from a plugin."
                    " Try to revert recent changes to cues or settings, and save the file again.",
                ).format(session_file)
            )
            self.session.session_file = previous_file
            return False

        try:
            with open(session_file, mode="w", encoding="utf-8") as file:
                file.write(session_json)
        except OSError:
            # E.g. a read-only folder: Save on an upstream .lsp show
            # creates a new .lspe file next to it. Log, don't raise:
            # this runs as a Qt slot, where an exception aborts LiSP.
            logger.exception(
                translate(
                    "ApplicationError",
                    'Unable to save the session to "{}"',
                ).format(session_file)
            )
            self.session.session_file = previous_file
            return False

        # Save last session path
        self.conf.set("session.lastPath", dirname(session_file))
        self.conf.write()

        # Set the session as saved
        self.commands_stack.set_saved()
        self.window.updateWindowTitle()
        return True

    def __load_from_file(self, session_path):
        """Load a saved session from file"""
        try:
            with open(session_path, mode="r", encoding="utf-8") as file:
                session_dict = json.load(file)

            # Migrate the session data
            migrator = SessionMigrator(
                lisp_version, APP_DIR, tuple(get_plugins())
            )
            migrated = migrator.migrate(session_path, session_dict)

            # Create a new session (deleting the current, if any)
            self.__new_session(
                layout.get_layout(session_dict["session"]["layout_type"])
            )
            self.session.update_properties(session_dict["session"])
            # Save writes to the resolved path, so decide on backups
            # from it too: a show.lsp symlink to an old .lspe show must
            # still get the backup its next Save relies on.
            resolved_path = realpath(abspath(session_path))
            self.session.session_file = resolved_path

            # Load the cues
            for cues_dict in session_dict.get("cues", {}):
                cue_type = cues_dict.pop("_type_", "Undefined")
                cue_id = cues_dict.pop("id")
                try:
                    cue = self.cue_factory.create_cue(cue_type, cue_id=cue_id)
                    cue.update_properties(cues_dict)
                    self.cue_model.add(cue)
                except Exception:
                    name = cues_dict.get("name", "No name")
                    logger.exception(
                        translate(
                            "ApplicationError",
                            'Unable to create the cue "{}"',
                        ).format(name)
                    )

            if migrated and is_legacy_session_file(resolved_path):
                # Save never writes back to an upstream .lsp file (it
                # asks for a new .lspe one), so the original is safe
                # as it is and a backup copy would only be clutter.
                logger.warning(
                    translate(
                        "ApplicationWarning",
                        "Session upgraded from an older version. Saving "
                        "writes a new .lspe file; the original .lsp file "
                        "is not changed.",
                    )
                )
            elif migrated:
                # Never rewrite the file during load: a cue that failed
                # to load above would be dropped from it, and a
                # read-only location would fail the whole load. The
                # upgrade is written by the user's next save; keep a
                # copy of the original for that, best effort.
                try:
                    backup = basename(backup_session_file(resolved_path))
                except OSError:
                    logger.exception(
                        translate(
                            "ApplicationError",
                            'Unable to back up the session file "{}"',
                        ).format(session_path)
                    )
                    backup = None

                # A status-bar message, not a modal dialog: a dialog here
                # blocks the load (and harness/automation callers) and
                # runs a nested event loop before session_loaded fires.
                if backup is not None:
                    logger.warning(
                        translate(
                            "ApplicationWarning",
                            "Session upgraded from an older version. It is "
                            "saved in the new format when you save it; the "
                            "original is kept as '{}'.",
                        ).format(backup)
                    )
                else:
                    logger.warning(
                        translate(
                            "ApplicationWarning",
                            "Session upgraded from an older version. It is "
                            "saved in the new format when you save it.",
                        )
                    )

            # Inform plugins that a new session has been loaded
            self.session_loaded.emit(self.session)
        except Exception:
            logger.exception(
                translate(
                    "ApplicationError",
                    'Error while loading the session file "{}"',
                ).format(session_path)
            )
            self.__new_session_dialog()

    def __wire_layout_for_pre_arm(self, *_args):
        """Re-wire the active layout's signals to PreArmManager when
        a session is created. The manager was constructed before any
        session existed, so its initial _wire_layout(None) was a no-op.
        Idempotent — safe to call multiple times in one app run.
        """
        try:
            self.pre_arm_manager._wire_layout(self.layout)
        except Exception:
            logger.exception(
                "Application: failed to wire layout for pre-arm"
            )
