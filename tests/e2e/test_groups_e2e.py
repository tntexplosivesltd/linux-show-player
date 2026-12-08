#!/usr/bin/env python3
"""End-to-end tests for cue groups via the test harness.

Starts LiSP automatically, runs all group tests, then shuts down.

Run:
    poetry run python tests/e2e/test_groups_e2e.py

Options:
    --no-launch    Don't start/stop LiSP (attach to existing)
    --host HOST    Harness host (default: 127.0.0.1)
    --port PORT    Harness port (with --no-launch; default: read
                   from the worktree's discovery file)
"""

import math
import os
import struct
import sys
import time
import wave

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from tests.e2e import helpers as _h  # noqa: E402
from tests.e2e.helpers import (  # noqa: E402
    call,
    parse_args,
    resolve_suite_port,
    start_lisp,
    stop_lisp,
)

AUDIO_DIR = "/tmp/lisp_test_audio"

_pass = 0
_fail = 0
_errors = []


# ── Helpers ──────────────────────────────────────────────────

def cue_state(cue_id):
    return call("cue.state", {"id": cue_id})["state_name"]


def cue_prop(cue_id, prop):
    return call("cue.get_property", {
        "id": cue_id, "property": prop
    })["value"]


def cue_at(index):
    return call("layout.cue_at", {"index": index})


def wait_state(cue_id, target, timeout=5.0):
    """Poll until cue reaches target state or timeout."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cue_state(cue_id) == target:
            return True
        time.sleep(0.2)
    return False


def _wait_prop(cue_id, prop, value, timeout=5.0):
    """Poll until a cue property equals value, or timeout."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cue_prop(cue_id, prop) == value:
            return True
        time.sleep(0.1)
    return False


def stop_all():
    call("layout.stop_all")
    time.sleep(0.3)


def check(name, condition):
    global _pass, _fail
    if condition:
        _pass += 1
        print(f"  PASS: {name}")
    else:
        _fail += 1
        _errors.append(name)
        print(f"  FAIL: {name}")


# ── Audio file generation ────────────────────────────────────

def make_tone(filename, freq, duration_s, sample_rate=44100):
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


# ── Setup ────────────────────────────────────────────────────

def setup():
    """Remove all existing cues and add 4 fresh test tones."""
    for cue in call("cue.list"):
        call("cue.remove", {"id": cue["id"]})
    time.sleep(0.3)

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


# ── Tests ────────────────────────────────────────────────────

def test_1_creating_groups(ids):
    print("\n═══ Test 1: Creating Groups ═══")

    A, B, C, D = (
        ids["tone_A"], ids["tone_B"],
        ids["tone_C"], ids["tone_D"],
    )

    # 1a: Group 3 cues
    call("layout.context_action", {
        "action": "Group selected",
        "cue_ids": [A, B, C],
    })
    time.sleep(0.3)

    cues = call("cue.list")
    cues_sorted = sorted(cues, key=lambda c: c["index"])
    check("1a: Group created at front",
          cues_sorted[0]["_type_"] == "GroupCue")
    check("1a: 5 cues total", len(cues) == 5)

    group_id = cues_sorted[0]["id"]
    check("1a: Icon is cue-group",
          cue_prop(group_id, "icon") == "cue-group")
    check("1a: Children have group_id",
          all(cue_prop(x, "group_id") == group_id
              for x in [A, B, C]))
    check("1a: D not grouped", cue_prop(D, "group_id") == "")

    # 1b: Undo
    call("commands.undo")
    time.sleep(0.3)
    check("1b: Undo removes group",
          call("cue.count")["count"] == 4)
    check("1b: Children ungrouped",
          cue_prop(A, "group_id") == "")

    # 1c: Redo
    call("commands.redo")
    time.sleep(0.3)
    check("1c: Redo restores group",
          call("cue.count")["count"] == 5)
    check("1c: Same group ID reused",
          cue_prop(A, "group_id") == group_id)

    # 1d: Group single cue
    call("layout.context_action", {
        "action": "Group selected", "cue_ids": [D],
    })
    time.sleep(0.3)
    check("1d: Single-cue group created",
          call("cue.count")["count"] == 6)

    # Undo single group for clean state
    call("commands.undo")
    time.sleep(0.3)
    return group_id


def test_2_ungrouping(ids, group_id):
    print("\n═══ Test 2: Ungrouping ═══")

    A = ids["tone_A"]

    call("layout.context_action", {
        "action": "Ungroup", "cue_ids": [group_id],
    })
    time.sleep(0.3)
    check("2a: Group removed",
          call("cue.count")["count"] == 4)
    check("2a: Children ungrouped",
          cue_prop(A, "group_id") == "")

    call("commands.undo")
    time.sleep(0.3)
    check("2b: Group restored",
          call("cue.count")["count"] == 5)
    check("2b: Children re-grouped",
          cue_prop(A, "group_id") == group_id)


def test_3_parallel_mode(ids, group_id):
    print("\n═══ Test 3: Parallel Mode ═══")

    A, B, C, D = (
        ids["tone_A"], ids["tone_B"],
        ids["tone_C"], ids["tone_D"],
    )

    call("cue.set_property", {
        "id": group_id, "property": "group_mode",
        "value": "parallel",
    })

    # 3a: All children start
    call("cue.execute", {"id": group_id, "action": "Start"})
    time.sleep(0.5)
    check("3a: Group running",
          cue_state(group_id) == "Running")
    check("3a: A running", cue_state(A) == "Running")
    check("3a: B running", cue_state(B) == "Running")
    check("3a: C running", cue_state(C) == "Running")
    check("3a: D not started", cue_state(D) == "Stop")

    # 3b: Stop group
    call("cue.execute", {"id": group_id, "action": "Stop"})
    time.sleep(0.5)
    check("3b: Group stopped",
          cue_state(group_id) == "Stop")
    check("3b: All children stopped",
          all(cue_state(x) == "Stop" for x in [A, B, C]))

    # 3c: Group ends when last child finishes
    call("cue.execute", {"id": group_id, "action": "Start"})
    time.sleep(0.5)
    for cid in [A, B, C]:
        call("cue.seek", {"id": cid, "position": 7500})
    check("3c: Group stops after children end",
          wait_state(group_id, "Stop", timeout=3))


def test_4_playlist_mode(ids, group_id):
    print("\n═══ Test 4: Playlist Mode ═══")

    A, B, C = ids["tone_A"], ids["tone_B"], ids["tone_C"]

    call("cue.set_property", {
        "id": group_id, "property": "group_mode",
        "value": "playlist",
    })

    # 4a: Only first child starts
    call("cue.execute", {"id": group_id, "action": "Start"})
    time.sleep(0.5)
    check("4a: A running", cue_state(A) == "Running")
    check("4a: B not started", cue_state(B) == "Stop")
    check("4a: Group running",
          cue_state(group_id) == "Running")

    # 4b: Advances when first child ends (poll for the transition
    # rather than sampling once after a fixed sleep).
    call("cue.seek", {"id": A, "position": 7500})
    check("4b: A ended", wait_state(A, "Stop", timeout=5))
    check("4b: B running", wait_state(B, "Running", timeout=5))
    check("4b: Group still running",
          cue_state(group_id) == "Running")

    # 4c: Stop mid-playlist
    call("cue.execute", {"id": group_id, "action": "Stop"})
    time.sleep(0.5)
    check("4c: Group stopped",
          cue_state(group_id) == "Stop")
    check("4c: B stopped", cue_state(B) == "Stop")
    check("4c: C never started", cue_state(C) == "Stop")


def test_5_playlist_loop(ids, group_id):
    print("\n═══ Test 5: Playlist + Loop ═══")

    A, B, C = ids["tone_A"], ids["tone_B"], ids["tone_C"]

    call("cue.set_property", {
        "id": group_id, "property": "loop", "value": True,
    })

    call("cue.execute", {"id": group_id, "action": "Start"})
    wait_state(A, "Running", timeout=5)

    # Drive each child to its end; the playlist advances to the next,
    # then loops back to A after C ends. Wait for each transition.
    call("cue.seek", {"id": A, "position": 7500})
    wait_state(B, "Running", timeout=5)
    call("cue.seek", {"id": B, "position": 7500})
    wait_state(C, "Running", timeout=5)
    call("cue.seek", {"id": C, "position": 7500})

    check("5a: Looped back to A",
          wait_state(A, "Running", timeout=6))
    check("5a: Group still running",
          cue_state(group_id) == "Running")

    call("cue.execute", {"id": group_id, "action": "Stop"})
    time.sleep(0.3)
    check("5b: Group stopped",
          cue_state(group_id) == "Stop")

    call("cue.set_property", {
        "id": group_id, "property": "loop", "value": False,
    })


def test_6_crossfade(ids, group_id):
    print("\n═══ Test 6: Playlist + Crossfade ═══")

    A, B, C = ids["tone_A"], ids["tone_B"], ids["tone_C"]

    call("cue.set_property", {
        "id": group_id, "property": "crossfade",
        "value": 2.0,
    })

    call("cue.execute", {"id": group_id, "action": "Start"})
    wait_state(A, "Running", timeout=5)
    call("cue.seek", {"id": A, "position": 5500})
    check("6a: Crossfade started B",
          wait_state(B, "Running", timeout=5))

    # 6b: After crossfade completes, fadein_duration should be
    # restored to its original value (0) once the fade-in has read
    # it — not permanently modified (H25: it gets saved).
    # The fade cannot finish before its 2.0s duration, so wait that
    # out first (a poll alone could read the pre-crossfade 0 and
    # false-pass), then poll for the restore so a slow runner can't
    # miss it.
    time.sleep(2.0)
    _wait_prop(B, "fadein_duration", 0, timeout=5)
    check("6b: B fadein_duration restored after crossfade",
          cue_prop(B, "fadein_duration") == 0)
    check("6b: B still running after fade-in",
          cue_state(B) == "Running")
    # The outgoing cue's temporary fadeout_duration comes back once
    # it has faded out and stopped.
    check("6b: A stopped after fade-out",
          wait_state(A, "Stop", timeout=5))
    _wait_prop(A, "fadeout_duration", 0, timeout=5)
    check("6b: A fadeout_duration restored after crossfade",
          cue_prop(A, "fadeout_duration") == 0)

    call("cue.seek", {"id": B, "position": 5500})
    check("6c: Crossfade started C",
          wait_state(C, "Running", timeout=5))

    time.sleep(2.0)
    _wait_prop(C, "fadein_duration", 0, timeout=5)
    check("6c: C fadein_duration restored after crossfade",
          cue_prop(C, "fadein_duration") == 0)
    check("6c: C still running after fade-in",
          cue_state(C) == "Running")
    check("6c: B stopped after fade-out",
          wait_state(B, "Stop", timeout=5))
    _wait_prop(B, "fadeout_duration", 0, timeout=5)
    check("6c: B fadeout_duration restored after crossfade",
          cue_prop(B, "fadeout_duration") == 0)

    stop_all()

    # 6d: Stopping the group mid-crossfade leaves both durations
    # restored, not the crossfade value to be saved. Here the
    # children's own stop signals restore them; the group's flush
    # (for children that never emit one) is covered by the unit
    # tests in tests/plugins/action_cues/.
    call("cue.execute", {"id": group_id, "action": "Start"})
    wait_state(A, "Running", timeout=5)
    call("cue.seek", {"id": A, "position": 5500})
    check("6d: Crossfade started B",
          wait_state(B, "Running", timeout=5))
    call("cue.execute", {"id": group_id, "action": "Stop"})
    check("6d: Group stopped",
          wait_state(group_id, "Stop", timeout=5))
    _wait_prop(A, "fadeout_duration", 0, timeout=5)
    _wait_prop(B, "fadein_duration", 0, timeout=5)
    check("6d: A fadeout_duration back to 0 after group stop",
          cue_prop(A, "fadeout_duration") == 0)
    check("6d: B fadein_duration back to 0 after group stop",
          cue_prop(B, "fadein_duration") == 0)

    stop_all()
    call("cue.set_property", {
        "id": group_id, "property": "crossfade",
        "value": 0.0,
    })


def _live_volume(cue_id, prop="live_volume"):
    return call("cue.get_element_property", {
        "id": cue_id, "element": "Volume", "property": prop,
    })["value"]


def _go_on_group(group_id):
    """Press GO with the group as standby — the operator's path,
    which runs the group's Default action (not FadeInStart)."""
    call("layout.set_standby_index", {"index": 0})
    check("16: group is the standby cue",
          cue_at(0)["id"] == group_id)
    call("layout.go")


def _position_ms(cue_id):
    return call("cue.state", {"id": cue_id})["current_time"]


def _saw_mid_ramp(cue_id, fade_s, fade_event):
    """Sample the Volume element during the fade: a linear fade sits
    under 60% of its target for its first 0.6 * fade_s of playback,
    so poll until the cue has played that far and accept any sample
    strictly inside (0, 60%). The 0 bound rules out the silent
    pre-fade state.

    The window follows the cue's playback position, not the wall
    clock: the ramp is anchored in stream time, and a sink that
    stalls after play() (over a second on CI's PulseAudio, M74)
    starts both the audio and the ramp late. A wall-clock bound keeps
    a stream that never moves from hanging the test."""
    if fade_event is None:
        return False
    target = _live_volume(cue_id, "volume")
    window_ms = 0.6 * fade_s * 1000
    deadline = fade_event["event"]["timestamp"] + 0.6 * fade_s + 5.0
    while time.time() < deadline:
        v = _live_volume(cue_id)
        if 0 < v < 0.6 * target:
            return True
        if _position_ms(cue_id) >= window_ms:
            return False
        time.sleep(0.05)
    return False


def _stays_stopped(cue_id, seconds):
    """True if the cue never leaves Stop during the window."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        if cue_state(cue_id) != "Stop":
            return False
        time.sleep(0.1)
    return True


def _stop_and_settle(*cue_ids):
    stop_all()
    return all(wait_state(c, "Stop", timeout=5) for c in cue_ids)


def test_16_child_fadein_on_go(ids, group_id):
    """H34: GO on a group must start each child with its OWN
    fade-in. Before the fix every child got a plain Start, so a
    grouped backdrop with a 1 s fade-in cut in instead."""
    print("\n═══ Test 16: Child Fade-in on Group GO ═══")

    A, B = ids["tone_A"], ids["tone_B"]
    saved = {
        (group_id, "group_mode"): cue_prop(group_id, "group_mode"),
        (group_id, "loop"): cue_prop(group_id, "loop"),
        (A, "fadein_duration"): cue_prop(A, "fadein_duration"),
        (B, "fadein_duration"): cue_prop(B, "fadein_duration"),
    }

    def set_prop(cue_id, prop, value):
        call("cue.set_property", {
            "id": cue_id, "property": prop, "value": value,
        })

    stop_all()
    fade_s = 3.0
    set_prop(A, "fadein_duration", fade_s)
    set_prop(B, "fadein_duration", 0)
    set_prop(group_id, "loop", False)
    set_prop(group_id, "group_mode", "parallel")

    subs = []

    def sub(cue_id, signal):
        sid = _h.subscribe_cue(cue_id, signal)
        subs.append(sid)
        return sid

    try:
        # ── Parallel ──
        a_fade = sub(A, "fadein_start")
        b_fade = sub(B, "fadein_start")
        a_started = sub(A, "started")
        b_started = sub(B, "started")

        _go_on_group(group_id)

        # 16a: A fades in. fadein_start only fires on the fade
        # path (MediaCue.__fadein), never for a plain Start.
        ev = _h.wait_for_signal(a_fade, timeout=5)
        check("16a: parallel GO fades in child with fadein",
              ev is not None)
        # 16b: ...and the fade is real, not just the signal.
        check("16b: A live_volume observed mid-ramp",
              _saw_mid_ramp(A, fade_s, ev))

        # 16c: B (no fade-in) starts plainly, alongside A. The gap
        # bound is a coarse sanity check (each child prerolls on its
        # own worker; cold CI runners are slow), not a sync spec.
        a_ev = _h.wait_for_signal(a_started, timeout=5)
        b_ev = _h.wait_for_signal(b_started, timeout=5)
        check("16c: A and B both started",
              a_ev is not None and b_ev is not None)
        if a_ev and b_ev:
            # wait_for_signal returns the RPC result: {"event": ...}
            gap = abs(
                a_ev["event"]["timestamp"] - b_ev["event"]["timestamp"]
            )
            check("16c: B started alongside A (<1.5 s apart)",
                  gap < 1.5)
        check("16c: B (fadein 0) did not fade in",
              _h.wait_for_signal(b_fade, timeout=0.5) is None)

        # 16d: the fade completes to the cue's saved volume.
        target = _live_volume(A, "volume")
        deadline = time.time() + fade_s + 3.0
        while time.time() < deadline:
            if abs(_live_volume(A) - target) < 0.01:
                break
            time.sleep(0.1)
        check("16d: A reached full volume after its fade",
              abs(_live_volume(A) - target) < 0.01)
        check("16d: A fadein_duration unchanged",
              cue_prop(A, "fadein_duration") == fade_s)
        check("16d: group and children stopped",
              _stop_and_settle(group_id, A, B))

        # ── Playlist GO: first child honours its own fade-in ──
        set_prop(group_id, "group_mode", "playlist")
        p_fade = sub(A, "fadein_start")

        _go_on_group(group_id)

        ev = _h.wait_for_signal(p_fade, timeout=5)
        check("16e: playlist GO fades in first child",
              ev is not None)
        check("16e: A live_volume observed mid-ramp",
              _saw_mid_ramp(A, fade_s, ev))
        check("16e: B not started by playlist GO",
              _stays_stopped(B, 1.0))

        # ── Playlist natural advance: next child fades in too ──
        # Goes through the real child.end -> QtQueued handler path.
        set_prop(B, "fadein_duration", 2.0)
        b_adv_fade = sub(B, "fadein_start")
        call("cue.seek", {"id": A, "position": 7500})
        ev = _h.wait_for_signal(b_adv_fade, timeout=5)
        check("16f: advance fades in next child", ev is not None)
        check("16f: B live_volume observed mid-ramp",
              _saw_mid_ramp(B, 2.0, ev))
        check("16f: A ended", wait_state(A, "Stop", timeout=5))
    finally:
        for sid in subs:
            _h.unsubscribe(sid)
        settled = _stop_and_settle(group_id, A, B)
        for (cue_id, prop), value in saved.items():
            set_prop(cue_id, prop, value)
    check("16: group and children stopped before restore", settled)


def test_7_go_button(ids, group_id):
    print("\n═══ Test 7: GO Button Behavior ═══")

    A = ids["tone_A"]
    stop_all()

    # 7a: GO on child does nothing
    call("layout.set_standby_index", {"index": 1})
    call("layout.go")
    time.sleep(0.3)
    check("7a: Child not started",
          cue_state(A) == "Stop")
    check("7a: Standby unchanged",
          call("layout.standby")["standby_index"] == 1)

    # 7b: GO on group starts it
    call("layout.set_standby_index", {"index": 0})
    call("layout.go")
    time.sleep(0.5)
    check("7b: Group started",
          cue_state(group_id) == "Running")

    stop_all()


def test_8_exclusive(ids, group_id):
    print("\n═══ Test 8: Exclusive + Groups ═══")

    D = ids["tone_D"]
    stop_all()

    # 8a: Exclusive group blocks others
    call("cue.set_property", {
        "id": group_id, "property": "exclusive",
        "value": True,
    })
    call("cue.execute", {"id": group_id, "action": "Start"})
    time.sleep(0.3)
    call("cue.execute", {"id": D, "action": "Start"})
    time.sleep(0.3)
    check("8a: D blocked by exclusive group",
          cue_state(D) == "Stop")
    check("8a: Group still running",
          cue_state(group_id) == "Running")

    stop_all()
    call("cue.set_property", {
        "id": group_id, "property": "exclusive",
        "value": False,
    })

    # 8b: Exclusive media cue does NOT block a group start
    # (groups are non-media; exclusive only blocks other media cues),
    # but every child is a media cue and is refused. H31/M64: with
    # nothing playing the group must end at once -- `end` fires, so
    # auto-follow runs -- instead of hanging in Running forever.
    A, B, C = ids["tone_A"], ids["tone_B"], ids["tone_C"]
    saved_mode = cue_prop(group_id, "group_mode")
    saved_crossfade = cue_prop(group_id, "crossfade")
    saved_loop = cue_prop(group_id, "loop")
    call("cue.set_property", {
        "id": D, "property": "exclusive", "value": True,
    })
    try:
        for mode in ("parallel", "playlist"):
            call("cue.set_property", {
                "id": group_id, "property": "group_mode",
                "value": mode,
            })
            call("cue.execute", {"id": D, "action": "Start"})
            check(f"8b {mode}: D running",
                  wait_state(D, "Running", timeout=5))
            with _h.cue_signal(group_id, "end") as group_end:
                call("cue.execute", {"id": group_id, "action": "Start"})
                ended = _h.wait_for_signal(group_end, timeout=5)
            check(f"8b {mode}: group end fires when all children "
                  f"are refused", ended is not None)
            check(f"8b {mode}: group not left Running",
                  wait_state(group_id, "Stop", timeout=5))
            check(f"8b {mode}: D still running",
                  cue_state(D) == "Running")
            for name, cid in (("A", A), ("B", B), ("C", C)):
                check(f"8b {mode}: child {name} blocked by exclusive D",
                      cue_state(cid) == "Stop")
            stop_all()

        # 8c: Playlist advance into refused children. A plays, then
        # an exclusive D starts (A isn't exclusive, so D may); when
        # A ends, B and C are refused, so the group must end rather
        # than wait for a child that never started.
        call("cue.execute", {"id": group_id, "action": "Start"})
        check("8c: A running", wait_state(A, "Running", timeout=5))
        call("cue.execute", {"id": D, "action": "Start"})
        check("8c: exclusive D running",
              wait_state(D, "Running", timeout=5))
        with _h.cue_signal(group_id, "end") as group_end:
            call("cue.seek", {"id": A, "position": 7500})
            ended = _h.wait_for_signal(group_end, timeout=5)
        check("8c: group end fires when the rest are refused",
              ended is not None)
        check("8c: group not left Running",
              wait_state(group_id, "Stop", timeout=5))
        check("8c: A ended", wait_state(A, "Stop", timeout=5))
        check("8c: B refused", cue_state(B) == "Stop")
        check("8c: C refused", cue_state(C) == "Stop")
        stop_all()

        # 8d: The same with a crossfade and loop on. At the crossfade
        # point B and C are refused (skipped quietly); A plays on to
        # its end, and the advance (wrapping round, each child once)
        # finds nothing playable, so the group ends, not spins.
        call("cue.set_property", {
            "id": group_id, "property": "crossfade", "value": 1.0,
        })
        call("cue.set_property", {
            "id": group_id, "property": "loop", "value": True,
        })
        call("cue.execute", {"id": group_id, "action": "Start"})
        check("8d: A running", wait_state(A, "Running", timeout=5))
        call("cue.execute", {"id": D, "action": "Start"})
        check("8d: exclusive D running",
              wait_state(D, "Running", timeout=5))
        with _h.cue_signal(group_id, "end") as group_end:
            call("cue.seek", {"id": A, "position": 5500})
            ended = _h.wait_for_signal(group_end, timeout=8)
        check("8d: group end fires (crossfade + loop, rest refused)",
              ended is not None)
        check("8d: group not left Running",
              wait_state(group_id, "Stop", timeout=5))
        check("8d: B refused", cue_state(B) == "Stop")
        check("8d: C refused", cue_state(C) == "Stop")
        stop_all()
        call("cue.set_property", {
            "id": group_id, "property": "crossfade", "value": 0.0,
        })
        call("cue.set_property", {
            "id": group_id, "property": "loop", "value": False,
        })

        # 8e: A paused group whose paused child can't resume (an
        # exclusive cue started meanwhile) stays paused and keeps the
        # child, instead of ending and orphaning it.
        call("cue.execute", {"id": group_id, "action": "Start"})
        check("8e: A running", wait_state(A, "Running", timeout=5))
        call("cue.execute", {"id": group_id, "action": "Pause"})
        check("8e: group paused", wait_state(group_id, "Pause", timeout=5))
        check("8e: A paused", wait_state(A, "Pause", timeout=5))
        call("cue.execute", {"id": D, "action": "Start"})
        check("8e: exclusive D running",
              wait_state(D, "Running", timeout=5))
        call("cue.execute", {"id": group_id, "action": "Start"})
        time.sleep(0.5)  # nothing should happen: give it the chance
        check("8e: group still paused after a refused resume",
              cue_state(group_id) == "Pause")
        check("8e: A still paused (not orphaned or skipped)",
              cue_state(A) == "Pause")
        check("8e: B not started", cue_state(B) == "Stop")
        call("cue.execute", {"id": D, "action": "Stop"})
        check("8e: D stopped", wait_state(D, "Stop", timeout=5))
        call("cue.execute", {"id": group_id, "action": "Start"})
        check("8e: group resumes once unblocked",
              wait_state(group_id, "Running", timeout=5))
        check("8e: A resumed", wait_state(A, "Running", timeout=5))
    finally:
        stop_all()
        call("cue.set_property", {
            "id": D, "property": "exclusive", "value": False,
        })
        call("cue.set_property", {
            "id": group_id, "property": "group_mode",
            "value": saved_mode,
        })
        call("cue.set_property", {
            "id": group_id, "property": "crossfade",
            "value": saved_crossfade,
        })
        call("cue.set_property", {
            "id": group_id, "property": "loop", "value": saved_loop,
        })


def test_9_save_load(ids, group_id):
    print("\n═══ Test 9: Save/Load ═══")

    save_path = "/tmp/lisp_group_test_session.lspe"

    call("cue.set_property", {
        "id": group_id, "property": "crossfade",
        "value": 2.5,
    })
    call("cue.set_property", {
        "id": group_id, "property": "loop", "value": True,
    })

    call("session.save", {"path": save_path})
    call("session.load", {"path": save_path})
    time.sleep(2)

    cues = call("cue.list")
    group = next(
        c for c in sorted(cues, key=lambda c: c["index"])
        if c["_type_"] == "GroupCue"
    )
    gid = group["id"]

    check("9: Group preserved",
          group["_type_"] == "GroupCue")
    check("9: Mode preserved",
          cue_prop(gid, "group_mode") == "playlist")
    check("9: Crossfade preserved",
          cue_prop(gid, "crossfade") == 2.5)
    check("9: Loop preserved",
          cue_prop(gid, "loop") is True)
    check("9: Children count preserved",
          len(cue_prop(gid, "children")) == 3)

    first_child_id = sorted(
        cues, key=lambda c: c["index"]
    )[1]["id"]
    check("9: Child group_id preserved",
          cue_prop(first_child_id, "group_id") == gid)

    call("cue.set_property", {
        "id": gid, "property": "crossfade", "value": 0.0,
    })
    call("cue.set_property", {
        "id": gid, "property": "loop", "value": False,
    })

    return gid


def test_10_edge_cases(ids, group_id):
    print("\n═══ Test 10: Edge Cases ═══")

    cues = call("cue.list")
    cues_sorted = sorted(cues, key=lambda c: c["index"])

    A = cues_sorted[1]["id"]
    B = cues_sorted[2]["id"]
    C = cues_sorted[3]["id"]
    D = cues_sorted[4]["id"]

    # 10a: Delete child — group works with remaining
    call("cue.remove", {"id": C})
    time.sleep(0.3)
    call("cue.set_property", {
        "id": group_id, "property": "group_mode",
        "value": "parallel",
    })
    call("cue.execute", {"id": group_id, "action": "Start"})
    time.sleep(0.5)
    check("10a: Group runs with remaining children",
          cue_state(group_id) == "Running")
    check("10a: A running", cue_state(A) == "Running")
    stop_all()

    # 10b: Delete GroupCue directly — no crash
    call("cue.remove", {"id": group_id})
    time.sleep(0.3)
    check("10b: Group removed, children remain",
          call("cue.count")["count"] == 3)
    check("10b: A still exists",
          call("cue.state", {"id": A})["state_name"] == "Stop")

    # 10c: Empty group cannot start
    result = call("cue.add", {
        "type": "GroupCue",
        "properties": {"name": "Empty Group"},
    })
    empty_id = result["id"]
    time.sleep(0.3)
    call("cue.execute", {"id": empty_id, "action": "Start"})
    time.sleep(0.3)
    check("10c: Empty group stays stopped",
          cue_state(empty_id) == "Stop")

    # 10d: TriggerAfterEnd
    call("layout.context_action", {
        "action": "Group selected", "cue_ids": [A, B],
    })
    time.sleep(0.3)

    new_group = sorted(
        call("cue.list"), key=lambda c: c["index"]
    )[0]["id"]
    call("cue.set_property", {
        "id": new_group, "property": "group_mode",
        "value": "playlist",
    })
    call("cue.set_property", {
        "id": new_group, "property": "next_action",
        "value": "TriggerAfterEnd",
    })

    call("cue.execute", {"id": new_group, "action": "Start"})
    wait_state(A, "Running", timeout=5)
    call("cue.seek", {"id": A, "position": 7500})
    wait_state(B, "Running", timeout=5)
    call("cue.seek", {"id": B, "position": 7500})

    check("10d: TriggerAfterEnd chains to D",
          wait_state(D, "Running", timeout=5))

    stop_all()

    # 10e: Re-grouping cues with stale group_id
    call("cue.remove", {"id": new_group})
    time.sleep(0.3)
    call("layout.context_action", {
        "action": "Group selected", "cue_ids": [A, B],
    })
    time.sleep(0.3)
    check("10e: Stale group_id allows re-grouping",
          call("cue.count")["count"] >= 4)

    stop_all()


def test_11_collapse_persist(ids, group_id):
    print("\n═══ Test 11: Collapse Persistence ═══")

    # Re-discover the current GroupCue (test_10 may have
    # deleted and re-created groups).
    cues = call("cue.list")
    group = next(
        (c for c in sorted(cues, key=lambda c: c["index"])
         if c["_type_"] == "GroupCue"),
        None,
    )
    if group is None:
        check("11: Group exists", False)
        return group_id
    group_id = group["id"]

    # 11a: Default collapsed value is False for a fresh group
    check("11a: Default collapsed is False",
          cue_prop(group_id, "collapsed") is False)

    # 11b: Set collapsed
    call("cue.set_property", {
        "id": group_id, "property": "collapsed",
        "value": True,
    })
    check("11b: Collapsed set to True",
          cue_prop(group_id, "collapsed") is True)

    # 11c: Save and reload — collapsed persists
    save_path = "/tmp/lisp_collapse_test_session.lspe"
    call("session.save", {"path": save_path})
    time.sleep(0.5)

    call("session.load", {"path": save_path})

    # Wait for reload to finish — poll until a GroupCue appears
    gid = None
    deadline = time.time() + 10
    while time.time() < deadline:
        time.sleep(0.5)
        cues = call("cue.list")
        group = next(
            (c for c in sorted(cues, key=lambda c: c["index"])
             if c["_type_"] == "GroupCue"),
            None,
        )
        if group is not None:
            gid = group["id"]
            break

    if gid is None:
        check("11c: Group found after reload", False)
        return group_id

    check("11c: Collapsed persists after reload",
          cue_prop(gid, "collapsed") is True)

    # 11d: Can set back to expanded
    call("cue.set_property", {
        "id": gid, "property": "collapsed",
        "value": False,
    })
    check("11d: Can set back to expanded",
          cue_prop(gid, "collapsed") is False)

    # 11e: Collapsed survives undo/redo of group creation
    # Ungroup (undo-able), then redo — collapsed should be restored
    call("cue.set_property", {
        "id": gid, "property": "collapsed",
        "value": True,
    })
    call("layout.context_action", {
        "action": "Ungroup", "cue_ids": [gid],
    })
    time.sleep(0.3)
    check("11e: Ungroup succeeded",
          call("cue.count")["count"] < 5)

    call("commands.undo")
    time.sleep(0.3)
    check("11e: Redo restores group",
          call("cue.count")["count"] >= 5)

    # After redo the group should still exist; find it
    cues = call("cue.list")
    group_after = next(
        (c for c in sorted(cues, key=lambda c: c["index"])
         if c["_type_"] == "GroupCue"),
        None,
    )
    check("11e: Group present after undo",
          group_after is not None)
    if group_after:
        gid = group_after["id"]
        # collapsed was True before ungroup; undo should restore it
        check("11e: Collapsed survives undo",
              cue_prop(gid, "collapsed") is True)
        # Reset to expanded for downstream tests
        call("cue.set_property", {
            "id": gid, "property": "collapsed",
            "value": False,
        })

    return gid


def test_13_auto_expand_on_play(ids, group_id):
    """Group should auto-expand when started (collapsed property clears)."""
    print("\n═══ Test 13: Auto-Expand on Play ═══")

    # Set collapsed
    call("cue.set_property", {
        "id": group_id, "property": "collapsed",
        "value": True,
    })
    check("13a: Group collapsed",
          cue_prop(group_id, "collapsed") is True)

    # Start the group
    call("cue.execute", {"id": group_id, "action": "Start"})
    time.sleep(0.5)

    # Auto-expand should have cleared collapsed
    check("13b: Auto-expanded on play",
          cue_prop(group_id, "collapsed") is False)
    check("13c: Group is running",
          cue_state(group_id) == "Running")

    stop_all()


def test_14_move_cue_with_groups(ids, group_id):
    """Moving cues should work correctly with groups present."""
    print("\n═══ Test 14: Move Cue With Groups ═══")

    # The `ids` dict captured in setup() is stale: tests 9 and 11
    # both call session.load, which regenerates every cue UUID. Look
    # up tone_D fresh by name instead.
    cues_before = sorted(
        call("cue.list"), key=lambda c: c["index"]
    )
    d_cue = next(
        (c for c in cues_before if c["name"] == "tone_D"), None,
    )
    if d_cue is None:
        check("14: tone_D present", False)
        return
    D = d_cue["id"]
    d_index_before = d_cue["index"]

    # Move D to the front
    call("layout.move_cue", {
        "from_index": d_index_before, "to_index": 0,
    })
    time.sleep(0.3)

    cues_after = sorted(
        call("cue.list"), key=lambda c: c["index"]
    )
    check("14a: D moved to front",
          cues_after[0]["id"] == D)

    # Move it back
    call("layout.move_cue", {
        "from_index": 0, "to_index": d_index_before,
    })
    time.sleep(0.3)

    # Verify group is intact
    check("14b: Group still has children",
          len(cue_prop(group_id, "children")) > 0)


def test_15_playlist_shuffle(ids, group_id):
    """Shuffle flag randomizes children on toggle-True and session load.

    Shuffle is NOT triggered by cue start — the order stays consistent
    during a show once set. UI ordering (cue.index) should match the
    children list after shuffle.
    """
    print("\n═══ Test 15: Playlist Shuffle ═══")

    stop_all()

    # Re-discover the current GroupCue
    cues = call("cue.list")
    group = next(
        (c for c in sorted(cues, key=lambda c: c["index"])
         if c["_type_"] == "GroupCue"),
        None,
    )
    if group is None:
        check("15: Group exists", False)
        return group_id
    group_id = group["id"]

    # Set to playlist, shuffle=False initially, loop=False
    call("cue.set_property", {
        "id": group_id, "property": "group_mode",
        "value": "playlist",
    })
    call("cue.set_property", {
        "id": group_id, "property": "shuffle",
        "value": False,
    })
    call("cue.set_property", {
        "id": group_id, "property": "loop",
        "value": False,
    })

    # 15a: Record original children order
    original = cue_prop(group_id, "children")
    check("15a: Has children", len(original) >= 2)

    # 15b: Toggle shuffle False→True → children should be shuffled.
    # Retry generously: with N children the per-iteration collision
    # probability is 1/N! (e.g. 50% for N=2).  10 retries keeps the
    # false-failure rate below 0.1% even in the worst case.
    shuffled = False
    for _ in range(10):
        call("cue.set_property", {
            "id": group_id, "property": "shuffle", "value": False,
        })
        before_toggle = cue_prop(group_id, "children")
        call("cue.set_property", {
            "id": group_id, "property": "shuffle", "value": True,
        })
        time.sleep(0.3)
        after_toggle = cue_prop(group_id, "children")
        if after_toggle != before_toggle:
            shuffled = True
            break
    check("15b: Children shuffled on shuffle toggle True", shuffled)

    # 15c: UI ordering (cue.index) matches children order after shuffle
    children_order = cue_prop(group_id, "children")
    cues = call("cue.list")
    cue_by_id = {c["id"]: c for c in cues}
    ui_indices = [cue_by_id[cid]["index"] for cid in children_order
                  if cid in cue_by_id]
    check("15c: UI indices match children order after shuffle",
          ui_indices == sorted(ui_indices))

    # 15d: Start does NOT reshuffle — order must stay consistent
    order_before_start = cue_prop(group_id, "children")
    call("cue.execute", {
        "id": group_id, "action": "Start",
    })
    time.sleep(0.5)
    order_after_start = cue_prop(group_id, "children")
    check("15d: Start does not shuffle",
          order_before_start == order_after_start)
    stop_all()

    # 15e: Pause and resume — order should NOT change
    call("cue.execute", {
        "id": group_id, "action": "Start",
    })
    time.sleep(0.5)
    order_before_pause = cue_prop(group_id, "children")
    call("cue.execute", {
        "id": group_id, "action": "Pause",
    })
    time.sleep(0.3)
    call("cue.execute", {
        "id": group_id, "action": "Start",
    })
    time.sleep(0.5)
    order_after_resume = cue_prop(group_id, "children")
    check("15e: Order preserved on resume",
          order_before_pause == order_after_resume)
    stop_all()

    # 15f: Toggle True→False must NOT shuffle
    stable_before = cue_prop(group_id, "children")
    call("cue.set_property", {
        "id": group_id, "property": "shuffle", "value": False,
    })
    time.sleep(0.3)
    stable_after = cue_prop(group_id, "children")
    check("15f: Toggle shuffle False does not shuffle",
          stable_before == stable_after)

    # Re-enable so session-load test has shuffle=True persisted
    call("cue.set_property", {
        "id": group_id, "property": "shuffle", "value": True,
    })
    time.sleep(0.3)

    # 15g: Save/load — children should be re-shuffled
    order_before_save = cue_prop(group_id, "children")
    save_path = "/tmp/lisp_shuffle_test_session.lspe"
    call("session.save", {"path": save_path})
    call("session.load", {"path": save_path})

    # Wait for reload
    gid = None
    deadline = time.time() + 10
    while time.time() < deadline:
        time.sleep(0.5)
        cues = call("cue.list")
        g = next(
            (c for c in sorted(cues, key=lambda c: c["index"])
             if c["_type_"] == "GroupCue"),
            None,
        )
        if g is not None:
            gid = g["id"]
            break

    if gid is None:
        check("15g: Group found after reload", False)
        return group_id

    check("15g: Shuffle property persists",
          cue_prop(gid, "shuffle") is True)
    check("15g: Children count preserved",
          len(cue_prop(gid, "children")) == len(original))
    reloaded_order = cue_prop(gid, "children")
    if len(order_before_save) >= 4:
        check("15g: Children reshuffled on load",
              reloaded_order != order_before_save)

    # 15h: UI ordering matches children order after session load
    cues = call("cue.list")
    cue_by_id = {c["id"]: c for c in cues}
    ui_indices = [cue_by_id[cid]["index"] for cid in reloaded_order
                  if cid in cue_by_id]
    check("15h: UI indices match children order after reload",
          ui_indices == sorted(ui_indices))

    stop_all()
    call("cue.set_property", {
        "id": gid, "property": "shuffle",
        "value": False,
    })
    return gid


def test_12_group_delete_children_survive(ids, group_id):
    """Deleting a group directly should leave children visible."""
    print("\n═══ Test 12: Group Delete Children Survive ═══")

    A = ids["tone_A"]

    # Get children before deletion
    children = cue_prop(group_id, "children")
    total_before = call("cue.count")["count"]
    check("12 precondition: Group has children",
          len(children) > 0)

    # Delete the group
    call("cue.remove", {"id": group_id})
    time.sleep(0.5)

    # Children should still exist (total - 1 for the group)
    total_after = call("cue.count")["count"]
    check("12a: Children survive group deletion",
          total_after == total_before - 1)

    # Children should be accessible
    check("12b: Child A still exists",
          call("cue.state", {"id": A})["state_name"] == "Stop")

    # The group no longer exists; child A should still be reachable
    check("12c: Child A group_id stale",
          call("cue.get", {"id": A}) is not None)


# ── Main ─────────────────────────────────────────────────────

def main():
    args = parse_args("E2E tests for cue groups")
    _h.HOST = args.host
    port = resolve_suite_port(args)
    if port is not None:
        _h.PORT = port

    print("Generating test audio files...")
    create_test_audio()

    if args.no_launch:
        print("Connecting to existing LiSP...")
        try:
            call("ping")
        except Exception as e:
            print(f"Cannot connect: {e}")
            print(
                "Is LiSP running with TestHarness enabled?"
            )
            sys.exit(2)
    else:
        print("Starting LiSP...")
        start_lisp()
        print("LiSP ready.")

    print("Setting up test cues...")
    ids = setup()

    try:
        group_id = test_1_creating_groups(ids)
        test_2_ungrouping(ids, group_id)
        test_3_parallel_mode(ids, group_id)
        test_4_playlist_mode(ids, group_id)
        test_5_playlist_loop(ids, group_id)
        test_6_crossfade(ids, group_id)
        test_16_child_fadein_on_go(ids, group_id)
        test_7_go_button(ids, group_id)
        test_8_exclusive(ids, group_id)
        group_id = test_9_save_load(ids, group_id)
        test_10_edge_cases(ids, group_id)
        group_id = test_11_collapse_persist(ids, group_id)
        test_13_auto_expand_on_play(ids, group_id)
        test_14_move_cue_with_groups(ids, group_id)
        group_id = test_15_playlist_shuffle(ids, group_id)
        test_12_group_delete_children_survive(ids, group_id)
    finally:
        stop_all()
        if not args.no_launch:
            print("\nStopping LiSP...")
            stop_lisp()

    print(f"\n{'═' * 40}")
    print(f"  {_pass} passed, {_fail} failed")
    if _errors:
        print(f"  Failures: {', '.join(_errors)}")
    print(f"{'═' * 40}")

    sys.exit(1 if _fail else 0)


if __name__ == "__main__":
    main()
