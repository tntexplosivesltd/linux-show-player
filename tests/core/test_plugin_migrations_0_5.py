"""The 0.5 -> 0.6 session migrations shipped by individual plugins."""

from lisp.core.collections.dotdict import DotDict
from lisp.plugins.controller.migrations import from_0_5_99 as controller_mig
from lisp.plugins.gst_backend.migrations import from_0_5_99 as gst_mig


def test_gst_media_cue_is_renamed_and_uri_made_relative():
    session = DotDict(
        {
            "cues": [
                {
                    "_type_": "MediaCue",
                    "_media_": {
                        "elements": {
                            "UriInput": {
                                "uri": "file:///shows/tour/audio/intro.wav"
                            }
                        }
                    },
                },
                {"_type_": "StopAll"},
            ]
        }
    )

    gst_mig.migrate("/shows/tour/show.lsp", session)

    media_cue, other = session["cues"]
    assert media_cue["_type_"] == "GstMediaCue"
    assert "_media_" not in media_cue
    assert (
        media_cue["media"]["elements"]["UriInput"]["uri"] == "audio/intro.wav"
    )
    assert other == {"_type_": "StopAll"}


def test_gst_non_file_uri_is_left_alone():
    assert (
        gst_mig.to_relative_uri("/shows/show.lsp", "http://host/a.mp3")
        == "http://host/a.mp3"
    )


def test_controller_midi_triggers_get_named_fields():
    session = DotDict(
        {
            "cues": [
                {
                    "controller": {
                        "midi": [["note_on 1 60", "Start"]],
                    }
                },
                {"_type_": "StopAll"},
            ]
        }
    )

    controller_mig.migrate("show.lsp", session)

    assert session["cues"][0]["controller"]["midi"][0] == [
        "note_on channel=1 note=60 velocity=0 time=0",
        "Start",
    ]


def test_gst_file_uri_with_hash_or_question_mark_keeps_full_name():
    """0.5 stored "file://" + path unquoted: '#'/'?' are part of the
    file name, not a URL fragment/query."""
    assert (
        gst_mig.to_relative_uri(
            "/shows/show.lsp", "file:///shows/audio/Track #3 (live?).wav"
        )
        == "audio/Track #3 (live?).wav"
    )


def test_controller_malformed_trigger_is_skipped_not_fatal():
    session = DotDict(
        {
            "cues": [
                {
                    "controller": {
                        "midi": [
                            ["note_on 1", "Start"],
                            ["note_off 2 61", "Stop"],
                        ],
                    }
                }
            ]
        }
    )

    controller_mig.migrate("show.lsp", session)

    midi = session["cues"][0]["controller"]["midi"]
    assert midi[0] == ["note_on 1", "Start"]
    assert midi[1] == [
        "note_off channel=2 note=61 velocity=0 time=0",
        "Stop",
    ]
