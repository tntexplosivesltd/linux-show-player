import os.path
from urllib.parse import urlsplit

from lisp.core.collections.dotdict import DotDict


def migrate(filename: str, session: DotDict):
    for cue in session["cues"]:
        if cue["_type_"] == "MediaCue":
            migrate_gst_media_cue(filename, DotDict(cue))


def migrate_gst_media_cue(filename: str, cue: DotDict):
    cue.set("_type_", "GstMediaCue")
    cue.move("_media_", "media")

    if "media.elements.UriInput" in cue:
        cue.set(
            "media.elements.UriInput.uri",
            to_relative_uri(filename, cue.get("media.elements.UriInput.uri")),
        )


def to_relative_uri(filename: str, uri: str):
    if urlsplit(uri).scheme == "file":
        # 0.5 built these as "file://" + path with no quoting, so a '#'
        # or '?' in a file name is part of the path, not a fragment or
        # query: take the raw remainder instead of urlsplit(uri).path.
        path = uri[len("file://") :]
        return os.path.relpath(path, start=os.path.dirname(filename))

    return uri
