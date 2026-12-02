import logging

from lisp.core.collections.dotdict import DotDict

logger = logging.getLogger(__name__)


def migrate(filename: str, session: DotDict):
    for cue in session["cues"]:
        midi_triggers = DotDict(cue).get("controller.midi", [])
        for trigger in midi_triggers:
            # 0.5 only stored note_on/note_off as "<type> <channel> <note>"
            s = trigger[0].strip().split()
            if len(s) != 3:
                logger.warning(
                    f"Skipping malformed 0.5 MIDI trigger: {trigger[0]!r}"
                )
                continue

            trigger[0] = f"{s[0]} channel={s[1]} note={s[2]} velocity=0 time=0"
