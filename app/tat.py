"""Turnaround clock (R-TAT-01..08): business hours = all hours Mon-Fri in US Central; weekends excluded.

Computed purely from the event log (clock = start/pause/resume/stop).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from app import config


def business_seconds(start: datetime, end: datetime) -> float:
    """Seconds between two naive-UTC datetimes that fall on Mon-Fri (US Central)."""
    if end <= start:
        return 0.0
    # Note: Python ignores UTC offsets when subtracting datetimes that share a tzinfo,
    # so walk local calendar days but measure every segment in UTC (correct across DST).
    utc = timezone.utc
    end_utc = end.replace(tzinfo=utc)
    cur_utc = start.replace(tzinfo=utc)
    total = 0.0
    while cur_utc < end_utc:
        local = cur_utc.astimezone(config.TZ)
        next_midnight_local = (local.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1))
        next_midnight_utc = next_midnight_local.replace(tzinfo=config.TZ).astimezone(utc)
        seg_end = min(end_utc, next_midnight_utc)
        if local.weekday() < 5:
            total += (seg_end - cur_utc).total_seconds()
        cur_utc = seg_end
    return total


@dataclass
class Clock:
    state: str               # not_started / running / paused / stopped
    elapsed_hours: float
    remaining_hours: float
    due_soon: bool
    overdue: bool
    started_at: datetime | None
    stopped_at: datetime | None

    @property
    def label(self) -> str:
        if self.state == "not_started":
            return "Not started"
        h = self.elapsed_hours
        txt = f"{h:.0f}h of {config.TAT_TARGET_HOURS}h" if h >= 1 else f"{h * 60:.0f}m of {config.TAT_TARGET_HOURS}h"
        return {"running": txt, "paused": f"Paused · {txt}", "stopped": f"Done · {txt}"}[self.state]

    @property
    def remaining_label(self) -> str:
        if self.state in ("not_started", "stopped"):
            return ""
        r = self.remaining_hours
        if r < 0:
            return f"{math.ceil(-r)}h overdue"                 # never understate lateness
        return f"{math.floor(r)}h left" if r >= 1 else f"{math.floor(r * 60)}m left"   # never overstate time left


def compute(events, now: datetime) -> Clock:
    """events: iterable with .at and .clock, any order."""
    evs = sorted((e for e in events if e.clock), key=lambda e: (e.at, getattr(e, "id", 0)))
    running_since = None
    elapsed = 0.0
    state = "not_started"
    started_at = stopped_at = None
    for e in evs:
        if e.clock == "start" and state == "not_started":
            state, running_since, started_at = "running", e.at, e.at
        elif e.clock == "pause" and state == "running":
            elapsed += business_seconds(running_since, e.at)
            state, running_since = "paused", None
        elif e.clock == "resume" and state == "paused":
            state, running_since = "running", e.at
        elif e.clock == "stop" and state in ("running", "paused"):
            if state == "running":
                elapsed += business_seconds(running_since, e.at)
            state, running_since, stopped_at = "stopped", None, e.at
    if state == "running":
        elapsed += business_seconds(running_since, now)
    hours = elapsed / 3600
    remaining = config.TAT_TARGET_HOURS - hours
    return Clock(
        state=state,
        elapsed_hours=hours,
        remaining_hours=remaining,
        due_soon=state in ("running", "paused") and 0 <= remaining <= config.DUE_SOON_HOURS,
        overdue=state != "not_started" and hours > config.TAT_TARGET_HOURS,
        started_at=started_at,
        stopped_at=stopped_at,
    )


def business_hours_since(start: datetime, now: datetime) -> float:
    return business_seconds(start, now) / 3600


@dataclass
class Breakdown:
    received: datetime | None
    finished: datetime | None
    calendar_s: float      # received -> finished (or now)
    nestmed_s: float       # clock running on weekdays (the 48h clock)
    weekend_s: float       # clock running on Sat/Sun (not counted)
    hold_s: float          # clock paused (any day)
    holds: list            # [(paused_at, resumed_at | None, seconds)]

    @property
    def balanced(self) -> bool:
        return abs(self.calendar_s - (self.nestmed_s + self.weekend_s + self.hold_s)) < 1


def breakdown(events, now: datetime) -> Breakdown:
    """Split received->finished calendar time into Nestmed time / weekends / on hold. Pure event-log computation."""
    evs = sorted((e for e in events if e.clock), key=lambda e: (e.at, getattr(e, "id", 0)))
    received = finished = None
    state, since = "not_started", None
    nestmed = weekend = hold = 0.0
    holds = []
    def run(a, b):
        nonlocal nestmed, weekend
        bs = business_seconds(a, b)
        nestmed += bs
        weekend += max(0.0, (b - a).total_seconds() - bs)
    for e in evs:
        if e.clock == "start" and state == "not_started":
            state, since, received = "running", e.at, e.at
        elif e.clock == "pause" and state == "running":
            run(since, e.at)
            state, since = "paused", e.at
        elif e.clock == "resume" and state == "paused":
            d = (e.at - since).total_seconds()
            hold += d
            holds.append((since, e.at, d))
            state, since = "running", e.at
        elif e.clock == "stop" and state in ("running", "paused"):
            if state == "running":
                run(since, e.at)
            else:
                d = (e.at - since).total_seconds()
                hold += d
                holds.append((since, e.at, d))
            state, since, finished = "stopped", None, e.at
    if state == "running":
        run(since, now)
    elif state == "paused":
        d = (now - since).total_seconds()
        hold += d
        holds.append((since, None, d))
    end = finished or now
    calendar = (end - received).total_seconds() if received else 0.0
    return Breakdown(received, finished, calendar, nestmed, weekend, hold, holds)
