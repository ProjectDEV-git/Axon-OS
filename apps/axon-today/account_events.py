"""Read-only events from the calendars already connected in GNOME.

GNOME keeps them in Evolution Data Server, which also syncs them. Nothing here writes to it.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import gi

CONNECT_SECONDS = 5


def available() -> bool:
    """True when the Evolution Data Server bindings are installed."""
    try:
        gi.require_version("ECal", "2.0")
        gi.require_version("EDataServer", "1.2")
        gi.require_version("ICalGLib", "3.0")
    except ValueError:
        return False
    return True


def local_time(moment: Any) -> datetime:
    """An ``ICalGLib.Time`` as naive local time."""
    zone = moment.get_timezone()
    if zone is not None or moment.is_utc():
        return datetime.fromtimestamp(moment.as_timet_with_zone(zone))
    year, month, day = moment.get_date()
    hour, minute, second = moment.get_time()
    return datetime(year, month, day, hour, minute, second)


def account_events(first: date, last: date) -> list[dict[str, Any]]:
    """Events touching the days *first* to *last*, in the shape of ``LifeStore.events``.

    Each has ``calendar`` and ``all_day`` as well. Slow: call it from a worker thread. A
    calendar that cannot be read is skipped.
    """
    if not available():
        return []
    from gi.repository import ECal, EDataServer, GLib

    start = datetime(first.year, first.month, first.day)
    end = datetime(last.year, last.month, last.day) + timedelta(days=1)
    found: list[dict[str, Any]] = []
    try:
        registry = EDataServer.SourceRegistry.new_sync(None)
    except GLib.Error:
        return []
    for source in registry.list_enabled(EDataServer.SOURCE_EXTENSION_CALENDAR):
        if not source.get_extension(EDataServer.SOURCE_EXTENSION_CALENDAR).get_selected():
            continue
        name = source.get_display_name()

        def add(
            part: Any, starts: Any, ends: Any, _data: Any, _cancel: Any, name: str = name
        ) -> bool:
            begins, stops = local_time(starts), local_time(ends)
            if begins < end and max(stops, begins + timedelta(minutes=1)) > start:
                found.append(
                    {
                        "title": part.get_summary() or "",
                        "starts": begins.isoformat(timespec="minutes"),
                        "ends": stops.isoformat(timespec="minutes"),
                        "area": "",
                        "weekly": 0,
                        "calendar": name,
                        "all_day": bool(starts.is_date()),
                    }
                )
            return True

        try:
            client = ECal.Client.connect_sync(
                source, ECal.ClientSourceType.EVENTS, CONNECT_SECONDS, None
            )
            client.set_default_timezone(ECal.util_get_system_timezone())
            client.generate_instances_sync(
                int(start.timestamp()), int(end.timestamp()), None, add, None
            )
        except GLib.Error:
            continue
    return sorted(found, key=lambda event: (event["starts"], event["title"]))
