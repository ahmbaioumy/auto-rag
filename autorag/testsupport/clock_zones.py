"""Time zones with and without a clock change for tests (the product ships no zone database; 2026 rules only)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone, tzinfo

_HOUR = timedelta(hours=1)


class ClockChangeZone(tzinfo):
    """One year of one zone: `forward` is the standard wall time at which the clock jumps one hour ahead, `back` the summer
    wall time at which it goes one hour back. Gaps and repeated hours follow PEP 495 (`fold`), as a zone database does."""

    def __init__(self, standard_hours: int, forward: datetime, back: datetime) -> None:
        self.standard, self.forward, self.back = timedelta(hours=standard_hours), forward, back

    def utcoffset(self, moment):
        wall = moment.replace(tzinfo=None)
        summer = self.standard + _HOUR
        if self.forward <= wall < self.forward + _HOUR:
            return summer if moment.fold else self.standard
        if self.back - _HOUR <= wall < self.back:
            return self.standard if moment.fold else summer
        return summer if self.forward + _HOUR <= wall < self.back - _HOUR else self.standard

    def dst(self, moment):
        return self.utcoffset(moment) - self.standard

    def tzname(self, moment):
        return None

    def fromutc(self, moment):
        utc = moment.replace(tzinfo=None)
        forward, back = self.forward - self.standard, self.back - self.standard - _HOUR
        wall = utc + self.standard + (_HOUR if forward <= utc < back else timedelta())
        return wall.replace(tzinfo=self, fold=int(back <= utc < back + _HOUR))


BERLIN = ClockChangeZone(1, datetime(2026, 3, 29, 2), datetime(2026, 10, 25, 3))
NEW_YORK = ClockChangeZone(-5, datetime(2026, 3, 8, 2), datetime(2026, 11, 1, 2))
DUBAI = timezone(timedelta(hours=4))  # no clock change
