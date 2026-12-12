"""Month-end projection: actual to date plus the recent same-weekday average."""
import calendar
from collections import defaultdict
from datetime import date, timedelta


def month_end(daily: dict[date, float], today: date, weeks: int = 4) -> dict:
    last_day = calendar.monthrange(today.year, today.month)[1]
    actual = sum(v for d, v in daily.items()
                 if (d.year, d.month) == (today.year, today.month) and d <= today)
    by_weekday = defaultdict(list)
    for back in range(weeks * 7):
        d = today - timedelta(days=back)
        if d >= min(daily, default=today):
            by_weekday[d.weekday()].append(daily.get(d, 0.0))
    seen = [v for values in by_weekday.values() for v in values]
    fallback = sum(seen) / len(seen) if seen else 0.0
    projected = actual
    for n in range(today.day + 1, last_day + 1):
        values = by_weekday.get(date(today.year, today.month, n).weekday())
        projected += sum(values) / len(values) if values else fallback
    return {"actual_to_date": actual, "projected": projected, "as_of": today}
