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

import pytest

from lisp.core.session import (
    is_legacy_session_file,
    is_session_file,
    with_session_extension,
)


@pytest.mark.parametrize(
    "path, expected",
    [
        ("/shows/a.lsp", True),
        ("/shows/a.LSP", True),
        ("/shows/a.lspe", False),
        ("/shows/a.json", False),
        ("/shows/lsp", False),
    ],
)
def test_is_legacy_session_file(path, expected):
    assert is_legacy_session_file(path) is expected


@pytest.mark.parametrize(
    "path, expected",
    [
        ("/shows/a.lspe", True),
        ("/shows/a.LSPE", True),
        ("/shows/a.lsp", True),
        ("/shows/a.json", False),
        ("/shows/a", False),
    ],
)
def test_is_session_file(path, expected):
    assert is_session_file(path) is expected


@pytest.mark.parametrize(
    "path, expected",
    [
        ("/shows/a.lspe", "/shows/a.lspe"),
        ("/shows/a.LSPE", "/shows/a.LSPE"),
        ("/shows/a", "/shows/a.lspe"),
        # A typed or inherited .lsp name becomes .lspe, never .lsp.lspe.
        ("/shows/a.lsp", "/shows/a.lspe"),
        ("/shows/a.LSP", "/shows/a.lspe"),
        ("/shows/my.show", "/shows/my.show.lspe"),
    ],
)
def test_with_session_extension(path, expected):
    assert with_session_extension(path) == expected
