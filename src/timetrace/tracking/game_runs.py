"""Single-writer state for independent game runs and process observation coverage."""
from collections import defaultdict

from timetrace.backends.game_processes import ProcessObservation
from timetrace.db import Store


class GameTracker:
    def __init__(self, store: Store, sources=None, *, confirm=None):
        self.store = store
        self.sources = confirm or (lambda ids: sources())
        self.previous = {}

    def playing(self, resource):
        from timetrace.statistics.intervals import identify
        if not self.previous:
            return False
        if identify(self.store.device, resource) in self.previous:
            return True
        from timetrace.app_names import installed_games
        aliases = installed_games()
        target = aliases.get(resource.casefold())
        return bool(target and any(identify(self.store.device, alias) in self.previous
                                   for alias in (target, *[k for k, v in aliases.items() if v == target])))

    def observe(self, now_ms: int, observations: list[ProcessObservation], complete: bool) -> None:
        with self.store.transaction():
            known = set(self.sources({item.source_id for item in observations}))
            current = defaultdict(set)
            for item in observations:
                if item.source_id in known:
                    current[item.source_id].add((item.pid, item.started_ms))
            if not complete:
                known.intersection_update(current)
            for source, identities in self.previous.items():
                if identities.isdisjoint(current.get(source, ())):
                    # A different process replaced the old one between observations.
                    end = now_ms if source in known and source not in current else None
                    self.store.close_game("game_runs", source, end)
            for table, active in (("game_runs", current), ("game_coverage", known)):
                self.store.update_games(table, active, now_ms)
        self.previous = dict(current)

    def stop(self, now_ms: int) -> None:
        with self.store.transaction():
            for table in ("game_runs", "game_coverage"):
                self.store.close_game(table, None, now_ms)
        self.previous.clear()
