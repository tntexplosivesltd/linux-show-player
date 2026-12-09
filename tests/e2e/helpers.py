"""Shared helpers for E2E tests.

Provides connection config, LiSP lifecycle management, JSON-RPC
helpers, audio generation, setup utilities, and a test tracker.

Typical usage in a test file::

    from tests.e2e.helpers import run_suite, call, setup_with_tones

    def run_tests(t):
        ids = setup_with_tones()
        t.check("cue added", len(ids) == 4)
        ...

    if __name__ == "__main__":
        run_suite("My Test Suite", run_tests)
"""

import argparse
import atexit
import json
import math
import os
import signal
import struct
import subprocess
import sys
import tempfile
import time
import wave
from collections import namedtuple
from contextlib import contextmanager

# Allow importing the test harness client without installing
sys.path.insert(
    0,
    os.path.join(
        os.path.dirname(__file__), "..", "..", "lisp", "plugins",
        "test_harness",
    ),
)
from client import send_request  # noqa: E402
import portfile  # noqa: E402  (from the test_harness dir on sys.path)

# ── Connection config ──────────────────────────────────────────

HOST = "127.0.0.1"
PORT = None  # resolved at startup from the discovery file
STARTUP_TIMEOUT = 15
_PORTFILE = portfile.resolve_portfile_path(__file__)

# ── Audio config ───────────────────────────────────────────────

AUDIO_DIR = "/tmp/lisp_test_audio"

# ── Generated-media cache ──────────────────────────────────────
# Lives in media_cache.py (no import-time side effects, so unit tests
# can import it alone); re-exported here for the E2E scripts. helpers
# is imported both as tests.e2e.helpers and, by scripts that put
# tests/e2e on sys.path, as plain `helpers`.
try:
    from tests.e2e.media_cache import (  # noqa: F401
        make_media, media_cache_dir, media_path,
    )
except ImportError:
    from media_cache import (  # noqa: F401
        make_media, media_cache_dir, media_path,
    )

try:
    from tests.e2e.tracker import EXIT_SKIP, TestTracker  # noqa: F401
except ImportError:
    from tracker import EXIT_SKIP, TestTracker  # noqa: F401


# ── Internal state ─────────────────────────────────────────────

_lisp_proc = None


# ── LiSP lifecycle ─────────────────────────────────────────────

def _create_empty_session(layout="ListLayout"):
    """Create a minimal session file with the given layout type."""
    session = {
        "meta": {"version": "0.6"},
        "session": {"layout_type": layout},
        "cues": [],
    }
    fd, path = tempfile.mkstemp(suffix=".lspe")
    with os.fdopen(fd, "w") as f:
        json.dump(session, f)
    return path


def start_lisp(
    layout="ListLayout",
    log_level=None,
    log_file=None,
    session_path=None,
    expected_cues=None,
    timeout=STARTUP_TIMEOUT,
):
    """Start LiSP with the given layout and wait for the harness.

    ``log_level`` overrides the default: ``$LISP_E2E_LOG_LEVEL`` if
    set, else ``warning`` (e.g. ``info`` surfaces ``UriAvInput: no
    audio stream found`` lines).

    ``log_file`` redirects the subprocess' stderr (where Python
    logging and GStreamer-CRITICAL warnings both land) to the
    given path.  Use this when a test needs to assert on log
    lines.  ``None`` (default) discards output as before.

    ``session_path`` opens an existing .lspe or .lsp (e.g. to relaunch against
    a saved session) instead of a synthesised empty one; ``layout`` is
    then ignored and the file is left in place.  Restart tests must go
    through here rather than spawning LiSP themselves: the harness
    port is only known via the discovery file this function wires up.

    Returns once ``session.info`` reports ``has_session``, which (being
    answered on the main thread) means the load and its
    ``session_loaded`` handlers have finished.  ``expected_cues``
    additionally sanity-checks the reloaded cue count (see
    ``wait_cues_loaded``).  ``timeout`` overrides the startup budget.

    Exits with status 2 if LiSP doesn't come up in time, or as soon as
    the process dies during startup.
    """
    global _lisp_proc, PORT

    owns_session = session_path is None
    if owns_session:
        session_path = _create_empty_session(layout)
    # cwd must be this worktree's repo root so the child loads this
    # worktree's `lisp` (poetry venvs are shared by Python version).
    # Derive it from helpers' own location — not from _PORTFILE (which
    # may be an out-of-repo env override) or the caller's cwd.
    repo_root = portfile.find_repo_root(__file__) or os.getcwd()

    # Default: LISP_E2E_LOG_LEVEL for a whole run (e.g. debug for
    # timing / negotiation bugs), else warning. An explicit level wins.
    if log_level is None:
        log_level = os.environ.get("LISP_E2E_LOG_LEVEL") or "warning"

    if log_file is None and os.environ.get("LISP_E2E_LOG"):
        # Opt-in run-wide log (LISP_E2E_LOG=<file>): every LiSP launch
        # of the run is appended, each under a header, so a failure in
        # any one of them leaves a trace.
        path = os.path.expanduser(os.environ["LISP_E2E_LOG"])
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        stderr = open(path, "a")
        stderr.write(
            f"\n===== LiSP launch {time.strftime('%Y-%m-%d %H:%M:%S')} "
            f"log_level={log_level} session={session_path} =====\n"
        )
        stderr.flush()
    elif log_file is None:
        stderr = subprocess.DEVNULL
    else:
        # Truncate and open for append-only by the child.
        stderr = open(log_file, "w")

    portfile.remove_portfile(_PORTFILE)  # clear any stale file

    child_env = dict(os.environ)
    child_env[portfile.PORTFILE_ENV] = _PORTFILE

    _lisp_proc = subprocess.Popen(
        [
            sys.executable, "-m", "lisp.main",
            "-l", log_level,
            "-f", session_path,
        ],
        stdout=subprocess.DEVNULL,
        stderr=stderr,
        cwd=repo_root,
        env=child_env,
    )
    if stderr is not subprocess.DEVNULL:
        stderr.close()  # the child holds its own copy
    atexit.register(stop_lisp)

    deadline = time.time() + timeout
    while time.time() < deadline:
        if _lisp_proc.poll() is not None:
            # Died during startup (crash, import error): fail now
            # rather than polling a dead process until the deadline.
            print(
                f"ERROR: LiSP exited during startup "
                f"(code {_lisp_proc.returncode})",
                file=sys.stderr,
            )
            break
        found = portfile.read_port(_PORTFILE)
        if found is not None:
            PORT = found
            try:
                resp = send_request(HOST, PORT, "ping")
                if "result" in resp:
                    # Wait for session to fully load before proceeding.
                    # session.info returns {"has_session": False}
                    # before the session file loads — the harness
                    # registers before the session is attached, so a
                    # successful JSON-RPC result is not enough.
                    info = send_request(HOST, PORT, "session.info")
                    result = info.get("result") or {}
                    if result.get("has_session"):
                        if owns_session:
                            os.unlink(session_path)
                        _close_reopened_monitors()
                        if expected_cues:
                            wait_cues_loaded(expected_cues)
                        return
            except (
                ConnectionRefusedError,
                ConnectionError,
                OSError,
                json.JSONDecodeError,
            ):
                # All transient during the startup window: connection
                # refused/reset before the socket is up, or a partial
                # response that doesn't parse yet. Retry to the deadline.
                pass
        time.sleep(0.5)

    else:
        print(
            f"ERROR: LiSP did not start within {timeout}s",
            file=sys.stderr,
        )
    stop_lisp()
    sys.exit(2)


def stop_lisp():
    """Terminate LiSP gracefully."""
    global _lisp_proc
    if _lisp_proc is None:
        return
    if _lisp_proc.poll() is None:
        _lisp_proc.send_signal(signal.SIGTERM)
        try:
            _lisp_proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _lisp_proc.kill()
    _lisp_proc = None


# ── JSON-RPC helpers ───────────────────────────────────────────

def _close_reopened_monitors():
    """Start every test with both monitors closed, as on CI.

    LiSP reopens the playback and video monitors if they were open when
    it last exited, and a host run may use a copy of a real config. An
    open video monitor adds a second render sink to every video test.
    Tests that want a monitor open it themselves.
    """
    for ns in ("playback_monitor", "video_monitor"):
        state = send_request(HOST, PORT, f"{ns}.state").get("result") or {}
        if state.get("visible"):
            send_request(HOST, PORT, f"{ns}.toggle")


def call(method, params=None):
    """Call a harness method; return result or raise on error."""
    resp = send_request(HOST, PORT, method, params or {})
    if "error" in resp:
        raise RuntimeError(
            f"{method}: {resp['error']['message']}"
        )
    return resp.get("result")


def cue_state(cue_id):
    """Return state name string for a cue."""
    return call("cue.state", {"id": cue_id})["state_name"]


def cue_prop(cue_id, prop):
    """Return a cue property value."""
    return call("cue.get_property", {
        "id": cue_id, "property": prop,
    })["value"]


def cue_at(index):
    """Return cue dict at model index."""
    return call("layout.cue_at", {"index": index})


def wait_state(cue_id, target, timeout=5.0):
    """Poll until cue reaches target state or timeout."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cue_state(cue_id) == target:
            return True
        time.sleep(0.2)
    return False


def wait_current_time(cue_id, min_ms=1, timeout=5.0):
    """Poll until a cue's current_time exceeds min_ms, or timeout.

    Robust replacement for ``sleep(N); assert current_time > X``: the
    GStreamer position clock can lag wall-clock during pipeline startup
    on a slow, software-rendered runner, so a fixed sleep is fragile.
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        if call("cue.state", {"id": cue_id})["current_time"] > min_ms:
            return True
        time.sleep(0.1)
    return False


def wait_cues_loaded(expected, timeout=10.0):
    """Poll until the cue model holds at least ``expected`` cues.

    ``session.info`` is answered on the Qt main thread, so once it
    reports ``has_session=True`` the synchronous session load -- cue
    insertion *and* every ``session_loaded`` handler -- has finished.
    This is now a cheap sanity check on the reloaded cue count (it also
    covers attaching to an older LiSP whose ``session.info`` ran off the
    main thread and flipped ``has_session`` at the start of the load).
    Note the cue count alone is NOT a "load finished" signal: it is
    reached before ``session_loaded`` handlers run.

    Returns True on success, False on timeout.
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        if len(call("cue.list")) >= expected:
            return True
        time.sleep(0.1)
    return False


# ── Signal-based waits (preferred over polling) ──────────────

def subscribe_cue(cue_id, signal_name):
    """Subscribe to a per-cue signal; return subscription id.

    Per-cue signals: started, stopped, paused, interrupted,
    error, end, next, fadein_start/end, fadeout_start/end,
    prewait_start/ended/paused/stopped,
    postwait_start/ended/paused/stopped, property_changed.
    """
    sub = call("signals.subscribe", {
        "signal": f"cue.{signal_name}",
        "cue_id": cue_id,
    })
    return sub["subscription_id"]


def subscribe(signal_path):
    """Subscribe to a global signal path (e.g. 'cue_model.item_added')."""
    sub = call("signals.subscribe", {"signal": signal_path})
    return sub["subscription_id"]


def wait_for_signal(sub_id, timeout=5.0, match=None):
    """Block until the subscribed signal fires, or timeout.

    Returns the event dict on success, or None on timeout.  All
    other harness errors propagate.  Use this instead of
    ``wait_state`` when the test has already subscribed BEFORE
    triggering the action that causes the state change.
    """
    params = {"subscription_id": sub_id, "timeout": timeout}
    if match is not None:
        params["match"] = match
    try:
        return call("signals.wait_for", params)
    except RuntimeError as e:
        msg = str(e).lower()
        if "timed out" in msg or "timeout" in msg:
            return None
        raise


def unsubscribe(sub_id):
    """Release a subscription; silently ignores 'not found'."""
    try:
        call("signals.unsubscribe", {"subscription_id": sub_id})
    except RuntimeError:
        pass


@contextmanager
def cue_signal(cue_id, signal_name):
    """Subscribe, yield the subscription id, unsubscribe on exit.

    Typical pattern::

        with cue_signal(cue_id, "started") as sub:
            call("cue.start", {"id": cue_id})
            assert wait_for_signal(sub, timeout=5)
    """
    sub_id = subscribe_cue(cue_id, signal_name)
    try:
        yield sub_id
    finally:
        unsubscribe(sub_id)


@contextmanager
def signal_sub(signal_path):
    """Context manager variant of ``subscribe`` for global signals."""
    sub_id = subscribe(signal_path)
    try:
        yield sub_id
    finally:
        unsubscribe(sub_id)


def projection_counts():
    """The projection sink's (rendered, dropped) frame counters and the
    monotonic time they were read at, or None when there is no
    projection or its sink reports no stats. Read before and after a
    capture window: see projection_load().
    """
    try:
        result = call("video.stats")
    except Exception:
        return None
    proj = result.get("projection") if result.get("exists") else None
    if not proj:
        return None
    return proj["rendered"], proj["dropped"], time.monotonic()


# The projection mixer's output rate (VideoCompositor's COMP_FPS): the
# rate at which frames reach its sink when the machine keeps up.
PROJECTION_FPS = 30

# A window with fewer frames than this is too short to judge load on.
MIN_LOAD_FRAMES = 10

ProjectionLoad = namedtuple("ProjectionLoad", "drop_rate arrival_fps")


def projection_load(before, after):
    """The projection's load over a window between two
    projection_counts() readings: the share of frames its sink dropped
    and the rate frames reached it at (arrived = rendered + dropped).

    None when it cannot be judged: a reading is missing, a counter went
    DOWN (the projection pipeline was rebuilt in the window, so its new
    sink counts from 0 — itself a LiSP failure, judge it strictly), or
    the window holds fewer than MIN_LOAD_FRAMES frames.
    """
    if before is None or after is None:
        return None
    rendered = after[0] - before[0]
    dropped = after[1] - before[1]
    elapsed = after[2] - before[2]
    if rendered < 0 or dropped < 0 or elapsed <= 0:
        return None
    arrived = rendered + dropped
    if arrived < MIN_LOAD_FRAMES:
        return None
    return ProjectionLoad(dropped / arrived, arrived / elapsed)


# Overload = the machine can't render the projection in real time
# (e.g. 4 cores of software GL decoding 1080p): the mixer produces
# frames slower than PROJECTION_FPS AND they reach the sink so late it
# drops them. Both must hold. A LiSP timing bug (frames mis-stamped)
# also makes the sink drop, but its frames still arrive at full rate,
# so it is never mistaken for overload.
# Measured in the CI image (2026-11-15) over the standalone (~1 s),
# parity (13 s) and flicker (7 s) windows: unthrottled 0.5-3.4%
# dropped at 29.1-30.4 frames/s; pinned to 4 cores (the GitHub runner's
# size) 11-91% dropped at 23.5-27.8 frames/s, and every pixel failure
# there had >= 14% dropped. 0.9 x PROJECTION_FPS (27) was too tight: a
# 23%-dropped window arriving at 27.2/s failed on an 83 ms gap. The
# GitHub runner itself measured 12-24% dropped, ~28-29 frames/s.
OVERLOAD_DROP_RATE = 0.10
OVERLOAD_ARRIVAL_FPS = 0.95 * PROJECTION_FPS


def is_overloaded(load):
    """True if a projection_load() reading shows overload (see
    OVERLOAD_*). None (no reading) is never overload."""
    return (load is not None
            and load.drop_rate > OVERLOAD_DROP_RATE
            and load.arrival_fps < OVERLOAD_ARRIVAL_FPS)


def describe_load(load):
    """One line for the test log."""
    if load is None:
        return "projection load: not measured"
    return (f"projection load: {load.drop_rate:.1%} dropped, "
            f"{load.arrival_fps:.1f} frames/s arrived "
            f"(overloaded={is_overloaded(load)})")


def check_pixels(t, name, ok, load):
    """Record a check judged from screen pixels.

    A pass always counts. A failure counts too, unless the projection
    was overloaded during the judged window (``load``, from
    projection_load(); see is_overloaded()): then the check is
    inconclusive and the run is marked skipped with the measurement.
    Without a reading (None) the check is judged strictly.
    Returns True if the check was judged (pass or fail).
    """
    if ok or not is_overloaded(load):
        t.check(name, ok)
        return True
    reason = (f"{name}: inconclusive, the projection was overloaded "
              f"({load.drop_rate:.0%} of frames dropped, "
              f"{load.arrival_fps:.1f}/{PROJECTION_FPS} frames/s; not "
              f"rendering in real time on this machine)")
    print(f"  INCONCLUSIVE: {reason}")
    t.skip(reason if t.skipped is None else f"{t.skipped}; {reason}")
    return False


def stop_all():
    """Stop all cues and wait briefly."""
    call("layout.stop_all")
    time.sleep(0.3)


# ── Test tracking ──────────────────────────────────────────────

# ── Audio generation ───────────────────────────────────────────

def make_tone(filename, freq, duration_s, sample_rate=44100):
    """Generate a sine wave WAV file."""
    n_samples = int(sample_rate * duration_s)
    with wave.open(filename, "w") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        for i in range(n_samples):
            t = i / sample_rate
            env = min(t / 0.1, 1.0, (duration_s - t) / 0.1)
            val = int(
                32767 * 0.5 * max(0, env)
                * math.sin(2 * math.pi * freq * t)
            )
            w.writeframes(struct.pack("<h", val))


def create_test_audio():
    """Create standard test tones A/B/C/D (8s each)."""
    os.makedirs(AUDIO_DIR, exist_ok=True)
    for name, freq in [
        ("tone_A", 440),
        ("tone_B", 554),
        ("tone_C", 659),
        ("tone_D", 784),
    ]:
        path = os.path.join(AUDIO_DIR, f"{name}.wav")
        if not os.path.exists(path):
            make_tone(path, freq, 8.0)


# ── Setup helpers ──────────────────────────────────────────────

def clear_cues():
    """Remove all cues from the session."""
    for cue in call("cue.list"):
        call("cue.remove", {"id": cue["id"]})
    time.sleep(0.3)


def add_test_tones():
    """Add 4 standard test tones and return {name: id} dict."""
    call("cue.add_from_uri", {"files": [
        os.path.join(AUDIO_DIR, "tone_A.wav"),
        os.path.join(AUDIO_DIR, "tone_B.wav"),
        os.path.join(AUDIO_DIR, "tone_C.wav"),
        os.path.join(AUDIO_DIR, "tone_D.wav"),
    ]})
    time.sleep(1)

    cues = call("cue.list")
    assert len(cues) == 4, f"Expected 4 cues, got {len(cues)}"
    return {c["name"]: c["id"] for c in cues}


def setup_with_tones():
    """Clear cues, add 4 standard test tones, return {name: id}."""
    clear_cues()
    return add_test_tones()


# ── CLI helpers ────────────────────────────────────────────────

def parse_args(description):
    """Parse --host, --port, --no-launch args. Return args namespace."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--host", default=HOST)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument(
        "--no-launch", action="store_true",
        help="Don't start/stop LiSP (attach to existing)",
    )
    return parser.parse_args()


def resolve_suite_port(args):
    """Resolve the port for ``run_suite`` from parsed args.

    Attach mode (``--no-launch``): an explicit ``--port`` wins,
    otherwise the discovery file is read (exit 2 if absent).

    Launch mode: the child LiSP auto-selects its own port and
    ``start_lisp`` reads it back from the discovery file, so an
    explicit ``--port`` cannot take effect on this path — warn and
    ignore it, returning ``None`` so ``start_lisp`` does the resolving.
    """
    if args.no_launch:
        if args.port is not None:
            return args.port
        found = portfile.read_port(_PORTFILE)
        if found is None:
            print(
                "ERROR: --no-launch but no discovery file at "
                f"{_PORTFILE}; is LiSP running in this worktree?",
                file=sys.stderr,
            )
            sys.exit(2)
        return found
    if args.port is not None:
        print(
            "WARNING: --port is ignored when launching LiSP; the child "
            "auto-selects its port. Pass --port only with --no-launch.",
            file=sys.stderr,
        )
    return None


def run_suite(
    description,
    test_fn,
    layout="ListLayout",
    log_level=None,
    log_file=None,
):
    """Full lifecycle: parse args, start LiSP, run test_fn, exit.

    Parses --host/--port/--no-launch, generates test audio, starts
    (or attaches to) LiSP, calls test_fn(tracker), prints summary,
    and exits with code 0 (all passed), 1 (any failures) or
    EXIT_SKIP (``t.skip()`` was called and nothing failed).

    ``log_level`` / ``log_file`` are forwarded to ``start_lisp``
    for tests that need to assert on log content.

    test_fn receives a single TestTracker argument.
    """
    global HOST, PORT

    args = parse_args(description)
    HOST = args.host
    resolved = resolve_suite_port(args)
    if resolved is not None:
        PORT = resolved

    print("Generating test audio files...")
    create_test_audio()

    if args.no_launch:
        print("Connecting to existing LiSP...")
        try:
            call("ping")
        except Exception as e:
            print(f"Cannot connect: {e}")
            print("Is LiSP running with TestHarness enabled?")
            sys.exit(2)
    else:
        print("Starting LiSP...")
        start_lisp(layout, log_level=log_level, log_file=log_file)
        print("LiSP ready.")

    t = TestTracker()
    try:
        test_fn(t)
    finally:
        stop_all()
        if not args.no_launch:
            print("\nStopping LiSP...")
            stop_lisp()

    sys.exit(t.summary())
