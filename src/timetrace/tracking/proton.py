"""Resolve shared Linux window classes without globally aliasing a launcher to one game."""
import re
import sys

_WRAPPER = re.compile(
    r"(?:(?:steam|ge|wine)[_ .-]?)?proton(?:[_ .-]?(?:[0-9]|ge|experimental|hotfix|tkg|cachyos).*)?"
    r"|wine(?:64)?(?:-preloader)?",
    re.IGNORECASE,
)


def is_wrapper(resource):
    return sys.platform.startswith("linux") and bool(_WRAPPER.fullmatch(
        (resource or "").removeprefix("wmclass:").removesuffix(".desktop")))


def matching_game(conn, device, title, candidates):
    """A title is only corroboration for a local process, never a public label."""
    if not title or not candidates or title.casefold().endswith(".exe"):
        return None
    matches = set()
    for sid in candidates:
        row = conn.execute("""SELECT resource FROM app_sources a
            WHERE device=? AND source_id=? AND resource IS NOT NULL
            AND (label=? OR EXISTS (SELECT 1 FROM app_intervals
                 WHERE resource_class=a.resource AND window_title=?))""",
            (device, sid, title, title)).fetchone()
        if row and not is_wrapper(row[0]):
            matches.add(row[0])
    return next(iter(matches)) if len(matches) == 1 else None


def repair_history(conn, device):
    """Reattribute only proven focus. Keep IDs, timestamps, titles and runs intact."""
    if not sys.platform.startswith("linux"):
        return
    wrappers = [r for r, in conn.execute("SELECT DISTINCT resource_class FROM app_intervals")
                if is_wrapper(r)]
    for resource in wrappers:
        rows = conn.execute("""SELECT id,window_title,start_ts,end_ts FROM app_intervals
            WHERE resource_class=? AND end_ts>start_ts AND window_title IS NOT NULL""",
            (resource,)).fetchall()
        for seq, title, start, end in rows:
            candidates = {sid for sid, in conn.execute("""SELECT DISTINCT source_id FROM game_runs
                WHERE device=? AND start_ts<? AND coalesce(end_ts,checkpoint)>?""", (device,end,start))}
            if game := matching_game(conn, device, title, candidates):
                conn.execute("UPDATE app_intervals SET resource_class=? WHERE id=?", (game, seq))
