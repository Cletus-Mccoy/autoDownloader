"""Move one track between playlists: add to the target, then remove from the
source.

Add first on purpose. If the add fails the track stays where it was, which is
recoverable; removing first would risk losing the placement entirely.

Kept free of numpy/sklearn imports so the web app can call it without loading
the training stack.
"""


def playlist_ids(lib):
    return {p["title"]: p["id"] for p in lib.get("playlists", [])}


def set_video_id(lib, playlist, video_id):
    """The per-placement id YouTube needs for a removal, from the cached library."""
    for pl in lib.get("playlists", []):
        if pl.get("title") != playlist:
            continue
        for track in pl.get("tracks", []):
            if track.get("videoId") == video_id:
                return track.get("setVideoId")
    return None


def live_set_video_id(ytmusic, playlist_id, video_id):
    """The placement id straight from YouTube, for when the cached library is
    older than the placement (added since the last refresh, or moved here by
    an earlier UI move, which leaves setVideoId empty)."""
    for track in ytmusic.get_playlist(playlist_id, limit=None).get("tracks", []):
        if track.get("videoId") == video_id and track.get("setVideoId"):
            return track["setVideoId"]
    return None


def add_tracks(ytmusic, playlist_id, video_ids):
    """Add to a playlist, and raise when YouTube did not do it: ytmusicapi
    returns a refusal inside an HTTP 200 reply instead of raising."""
    reply = ytmusic.add_playlist_items(playlist_id, video_ids, duplicates=False)
    status = reply.get("status") if isinstance(reply, dict) else reply
    if "SUCCEEDED" not in str(status):
        raise RuntimeError(f"YouTube Music did not add the track ({status or 'no status'})")


def move_track(ytmusic, lib, video_id, source, target):
    """Raises ValueError when an id it needs can't be found, and passes
    through whatever ytmusicapi raises."""
    ids = playlist_ids(lib)
    target_id, source_id = ids.get(target), ids.get(source)
    if not target_id:
        raise ValueError(f"unknown target playlist {target!r}")
    if not source_id:
        raise ValueError(f"unknown source playlist {source!r}")
    placement = (set_video_id(lib, source, video_id)
                 or live_set_video_id(ytmusic, source_id, video_id))
    if not placement:
        raise ValueError(f"the track is not in {source!r} on YouTube Music")
    # The target may hold the track already: it sat in two playlists, or an
    # earlier move added it and failed to remove it. YouTube refuses to add a
    # duplicate with HTTP 400 "Precondition check failed" (card 19). Ask
    # YouTube, not the cache, whether the target has it: trusting a stale cache
    # would remove the source placement of a track that is nowhere else.
    try:
        add_tracks(ytmusic, target_id, [video_id])
    except Exception:
        if not live_set_video_id(ytmusic, target_id, video_id):
            raise
    try:
        ytmusic.remove_playlist_items(source_id, [{"videoId": video_id,
                                                   "setVideoId": placement}])
    except Exception:
        # A cached placement id goes stale when the track left and came back
        # since the last refresh; YouTube rejects it the same way. Retry once
        # with the placement YouTube lists now.
        fresh = live_set_video_id(ytmusic, source_id, video_id)
        if not fresh or fresh == placement:
            raise
        ytmusic.remove_playlist_items(source_id, [{"videoId": video_id,
                                                   "setVideoId": fresh}])


def relocate_in_library(lib, video_id, source, target):
    """Mirror a move in the cached library so the UI stays consistent until
    the next refresh. The new placement has no setVideoId yet."""
    moved = None
    for pl in lib.get("playlists", []):
        if pl.get("title") == source:
            keep = []
            for track in pl.get("tracks", []):
                if track.get("videoId") == video_id and moved is None:
                    moved = dict(track)
                else:
                    keep.append(track)
            pl["tracks"] = keep
    if moved is None:  # not in the cache (newer than it): record it in target anyway
        moved = {"videoId": video_id}
    moved["setVideoId"] = None
    for pl in lib.get("playlists", []):
        if pl.get("title") == target:
            if not any(t.get("videoId") == video_id for t in pl.get("tracks", [])):
                pl.setdefault("tracks", []).append(moved)
            return True
    return False
