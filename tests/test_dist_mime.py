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

"""The desktop files register both session types: .lspe, which the
fork saves, and upstream .lsp, which it only opens."""

import configparser
import xml.etree.ElementTree as ET
from pathlib import Path

DIST = Path(__file__).resolve().parent.parent / "dist"
NS = {"m": "http://www.freedesktop.org/standards/shared-mime-info"}

EXPECTED = {
    "application/x-linuxshowplayer-extended": "*.lspe",
    "application/x-linuxshowplayer": "*.lsp",
}


def test_mime_types_map_each_extension():
    root = ET.parse(DIST / "linuxshowplayer.xml").getroot()

    globs = {
        mime.get("type"): [g.get("pattern") for g in mime.findall("m:glob", NS)]
        for mime in root.findall("m:mime-type", NS)
    }

    assert globs == {mime: [glob] for mime, glob in EXPECTED.items()}


def test_desktop_file_lists_both_mime_types():
    desktop = configparser.ConfigParser(interpolation=None)
    desktop.optionxform = str
    desktop.read(DIST / "linuxshowplayer.desktop", encoding="utf-8")

    listed = desktop["Desktop Entry"]["MimeType"].strip(";").split(";")

    assert set(listed) == set(EXPECTED)
