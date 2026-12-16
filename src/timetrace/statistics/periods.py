"""Half-open time ranges in the viewer's calendar."""
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

DAY = timedelta(days=1)
CALENDAR = {"month": 1, "quarter": 3, "halfYear": 6, "year": 12}


@dataclass(frozen=True)
class Query:
    start_ms: int
    end_ms: int
    tz: str
    devices: tuple[str, ...] = ()
    category: str | None = None
    tags: tuple[str, ...] = ()
    game_mode: str = "screen"
    gap_minutes: int = 10
    preset: str = "custom"

    def __post_init__(self):
        if self.game_mode not in ("screen", "runtime") or self.start_ms >= self.end_ms:
            raise ValueError("Неверный режим или период")
        if type(self.gap_minutes) is not int or self.gap_minutes < 0:
            raise ValueError("Неверный порог сессии")
        ZoneInfo(self.tz)


def local(ms, tz):
    return datetime.fromtimestamp(ms / 1000, ZoneInfo(tz))


def midnight(day, tz):
    return round(datetime.combine(day, time.min, ZoneInfo(tz)).timestamp()*1000)


def shift_month(day, delta):
    y, m = divmod(day.year*12 + day.month-1 + delta, 12)
    return date(y, m+1, min(day.day, monthrange(y, m+1)[1]))


def bounds(preset, anchor, tz):
    if preset == "custom":
        start, last = anchor
        if start > last:
            raise ValueError("Начало позже конца периода")
        end = last+DAY
    else:
        end = anchor+DAY
        if preset == "today":
            start = anchor
        elif preset == "yesterday":
            start, end = anchor-DAY, anchor
        elif preset in ("last7", "last14", "last30", "last90"):
            start = end - int(preset[4:])*DAY
        elif preset in ("last6Months", "lastYear"):
            start = shift_month(end, -6 if preset == "last6Months" else -12)
        elif preset == "all":
            return 0, midnight(end, tz)
        elif preset == "week":
            start = anchor - anchor.weekday()*DAY
            end = start+7*DAY
        elif preset in CALENDAR:
            months = CALENDAR[preset]
            start = anchor.replace(day=1, month=1+(anchor.month-1)//months*months)
            end = shift_month(start, months)
        else:
            raise ValueError(preset)
    return midnight(start, tz), midnight(end, tz)


def compare_bounds(query, now_ms):
    if query.preset == "all":
        return None
    first = local(query.start_ms, query.tz)
    end = local(query.end_ms, query.tz)
    prior = (shift_month(first.date(), -CALENDAR[query.preset]) if query.preset in CALENDAR
             else first.date() - (end.date()-first.date()))
    previous = datetime.combine(prior, first.timetz())
    if previous >= first:
        previous = first-(end-first)
    if now_ms >= query.end_ms:
        return round(previous.timestamp()*1000), query.start_ms
    elapsed = local(min(now_ms, query.end_ms), query.tz) - first
    return (round(previous.timestamp()*1000),
            round(min(first, previous+max(elapsed, timedelta())).timestamp()*1000))


def split_days(start, end, tz):
    while start < end:
        day = local(start, tz).date()
        stop = min(end, midnight(day+DAY, tz))
        yield day, start, stop
        start = stop
