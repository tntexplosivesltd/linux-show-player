# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Linux Show Player (LiSP) is a cue player for stage productions, built with Python/PyQt5/GStreamer. Licensed under GPLv3.

## Development Commands

```bash
# Install dependencies (uses Poetry)
poetry install

# Run the application
poetry run linux-show-player
# or with debug logging
poetry run linux-show-player -l debug

# Run with a session file
poetry run linux-show-player -f /path/to/session.lspe   # .lsp (upstream LiSP shows) opens too

# Lint (Ruff, configured in pyproject.toml: 80 char lines, py39 target)
poetry run ruff check lisp/

# Update i18n translation files
python i18n_update.py
```

### Unit Tests

```bash
# Run unit tests (pytest, requires PyQt5 — uses pytest-qt for QApplication)
poetry run pytest tests/

# Run a specific test file
poetry run pytest tests/core/test_signal.py

# Run with verbose output
poetry run pytest tests/ -v
```

Tests live in `tests/` and mirror the `lisp/` package structure (`tests/core/`, `tests/cues/`, `tests/command/`). A `mock_app` fixture in `tests/conftest.py` provides a lightweight mock of the `Application` singleton — never instantiate the real singleton in unit tests.

### Test Harness Plugin (E2E Testing)

The `test_harness` plugin (`lisp/plugins/test_harness/`) exposes LiSP internals over a JSON-RPC 2.0 TCP socket for automated end-to-end testing. Disabled by default.

```bash
# Enable the plugin (set _enabled_ to true in its config or via LiSP settings UI)
# Then start LiSP:
poetry run linux-show-player -l debug

# Use the standalone CLI client (zero LiSP dependencies):
python lisp/plugins/test_harness/client.py ping
python lisp/plugins/test_harness/client.py session.info
python lisp/plugins/test_harness/client.py cue.list
python lisp/plugins/test_harness/client.py cue.add '{"type": "StopAll", "properties": {"name": "My Cue"}}'
python lisp/plugins/test_harness/client.py signals.subscribe '{"signal": "cue_model.item_added"}'
python lisp/plugins/test_harness/client.py signals.wait_for '{"subscription_id": "...", "timeout": 5.0}'
python lisp/plugins/test_harness/client.py cue.seek '{"id": "abc-123", "position": 160000}'
python lisp/plugins/test_harness/client.py cue.add_from_uri '{"uri": "/path/to/audio.wav"}'
python lisp/plugins/test_harness/client.py layout.move_cue '{"from_index": 5, "to_index": 2}'
python lisp/plugins/test_harness/client.py layout.context_action '{"action": "Group selected", "cue_ids": ["id1", "id2"]}'
python lisp/plugins/test_harness/client.py layout.selection_mode '{"enable": true}'
python lisp/plugins/test_harness/client.py layout.select_cues '{"indices": [1, 2, 3]}'
```

The harness provides 42 methods across 7 namespaces: `session.*`, `cue.*`, `layout.*`, `commands.*`, `signals.*`, `plugin.*`, and utilities (`ping`, `app.cue_types`). Key features:

- **Full introspection**: Query and mutate cues, sessions, layout, and the undo/redo stack
- **Signal subscriptions**: Subscribe to any LiSP signal, buffer events, and use `wait_for` to block until an expected event arrives (avoids fragile `sleep()` calls)
- **Thread-safe**: Mutations dispatch to the Qt main thread via `invoke_on_main_thread`; reads are safe under the GIL
- **Localhost only**: Binds to `127.0.0.1:8070` by default

### Running E2E Test Scripts

Standalone E2E tests live in `tests/e2e/` and run as scripts (not via pytest — they launch their own LiSP subprocess via `tests/e2e/helpers.py`). Helper code uses `sys.executable` to spawn LiSP, so the script's interpreter must be the poetry venv:

```bash
# CORRECT — uses the poetry venv interpreter for both the script
# AND the LiSP subprocess it spawns.
poetry run python tests/e2e/test_pre_arm_e2e.py

# WRONG — bare `python` resolves to system Python, which lacks the
# lisp dependencies. The script imports succeed (helpers don't pull
# in lisp directly) but the spawned LiSP subprocess crashes immediately
# and the test reports "LiSP did not start within 15s".
python tests/e2e/test_pre_arm_e2e.py
```

The harness auto-selects a port per worktree: it tries `8070`, falls
back to an OS-assigned free port if that's taken, and writes the actual
port to `.lisp-test-harness-port` at the worktree root (gitignored). The
CLI client and the E2E helpers read that file automatically, so multiple
worktrees can run LiSP at once without clashing — no `--port` or env var
needed. (`pgrep -af "lisp.main"` is still handy to spot a *same-worktree*
instance you forgot to stop.)

## Architecture

### Entry Point & Lifecycle

`lisp/main.py:main()` bootstraps the app: parses CLI args, sets up logging, loads config, creates QApplication, initializes `Application` singleton, loads plugins, then enters the Qt event loop. On exit, plugins are finalized before the application.

### Core Design Patterns

- **Singleton** (`lisp/core/singleton.py`): `Application`, `MainWindow`, and `PluginsManager` are singletons.
- **Custom Signal/Slot** (`lisp/core/signal.py`): Event system using weak references (not Qt signals). Signals are used throughout for decoupled communication (e.g., `session_created`, `session_loaded`).
- **Command Pattern** (`lisp/command/`): All undoable user actions go through `CommandsStack` for undo/redo support.
- **Plugin System** (`lisp/core/plugin.py`, `lisp/plugins/`): Plugins declare `Name`, `Depends`, `OptDepends`, `CorePlugin`. Loaded dynamically by `PluginsManager` with dependency resolution. Each plugin is a directory under `lisp/plugins/` with its own `__init__.py` exporting a `Plugin` subclass.
- **CueFactory** (`lisp/cues/cue_factory.py`): Registry pattern for creating cue types by name.
- **Cue Groups** (`lisp/plugins/action_cues/group_cue.py`): `GroupCue` provides QLab-style grouping with two modes — **parallel** (start all children simultaneously) and **playlist** (sequential playback with optional crossfade and looping). The model stays flat: all cues live in `CueModel`; hierarchy is expressed via a `group_id` property on each child cue pointing to its parent `GroupCue`. Grouping/ungrouping is done via `GroupCuesCommand`/`UngroupCuesCommand` (`lisp/command/group.py`), available from the list layout's right-click menu ("Group selected" / "Ungroup").

### Package Layout

- `lisp/core/` - Framework essentials: signals, configuration (JSON-based with default/user fallback), plugin infrastructure, session management, decorators, singleton
- `lisp/cues/` - `Cue` base class (has `group_id` property for group membership), `MediaCue` subclass, `CueModel` (flat `{id: cue}` dict), `CueFactory`
- `lisp/backend/` - Abstract `Backend` interface for audio/video playback; concrete implementation lives in `lisp/plugins/gst_backend/`
- `lisp/layout/` - `CueLayout` base for organizing/displaying cues (concrete: `cart_layout`, `list_layout` plugins)
- `lisp/command/` - Undo/redo command infrastructure (includes `group.py` for group/ungroup commands)
- `lisp/ui/` - Qt5 widgets, main window, settings dialogs, themes, icon themes
- `lisp/plugins/` - All functionality beyond core: GStreamer backend, MIDI, OSC, action cues, layouts, network control, timecode, presets, etc.

### Configuration

- Default config: `lisp/default.json`
- User config: `~/.config/LinuxShowPlayer/0.6/lisp.json` (JSON, layered over defaults via `JSONFileConfiguration`)
- Plugins store their own config in the user config directory

### i18n

Uses Qt Linguist `.ts`/`.qm` files. Source translations in `lisp/i18n/ts/`, compiled in `lisp/i18n/qm/`. Use `translate()` from `lisp.ui.ui_utils` for translatable strings. Crowdin is used for community translations.

### Themes

Custom theme system in `lisp/ui/themes/` with icon theme support in `lisp/ui/icons/`. Default is a dark theme with Numix-style icons.

### Concurrency

LiSP runs on the Qt main loop with worker threads for cue start/stop, fades, pre-arm pipeline init, GStreamer bus callbacks, and the test-harness JSON-RPC server. Anything that touches Qt widgets, the layout's selection cursor, or the cue model's row order belongs on the main thread; cross-thread invocations use `Connection.QtQueued` slots or `invoke_on_main_thread()`. `GstMedia.__init_pipeline` is serialised with a deliberately non-reentrant `threading.Lock` (`__init_lock`) — see `docs/threading.md` for the full model, including the `Signal.emit` snapshot pattern, the standby-vs-parallel-start race that motivated the lock, and the rules for adding new signal handlers without re-introducing races.

## Code Style

- Ruff enforced: 80 char line length, Python 3.9+ target
- F401 (unused imports) and E402 (module-level import order) are globally ignored
- GPLv3 license header on all source files
