"""Tunisian teaching closures, using local calendar dates."""
from datetime import date


# Presidential decree 2021-223, article 1.
FIXED = {
    (1, 1): "New Year's Day",
    (3, 20): "Independence Day",
    (4, 9): "Martyrs' Day",
    (5, 1): "Labour Day",
    (7, 25): "Republic Day",
    (8, 13): "Women's Day",
    (10, 15): "Evacuation Day",
    (12, 17): "Revolution Day",
}

# Inclusive full days only. The ministry starts breaks AFTER the last class.
# https://www.mes.tn/image.php?id=20100 and https://www.mes.tn/image.php?id=21088
BREAKS = (
    (date(2025, 12, 21), date(2026, 1, 4), "winter break"),
    (date(2026, 3, 15), date(2026, 3, 29), "spring break"),
    (date(2026, 12, 13), date(2026, 12, 27), "winter break"),
    (date(2027, 3, 20), date(2027, 4, 4), "spring break"),
)

# Add lunar dates only after Tunisian confirmation. Sources in README.md.
CONFIRMED = {
    date(2025, 9, 4): "Mouled",
    date(2026, 3, 20): "Eid al-Fitr",
    date(2026, 3, 21): "Eid al-Fitr",
    date(2026, 3, 22): "Eid al-Fitr",
    date(2026, 5, 27): "Eid al-Adha",
    date(2026, 5, 28): "Eid al-Adha",
    date(2026, 6, 16): "Hijri New Year",
    date(2026, 8, 25): "Mouled",
}


def closure(day):
    holiday = FIXED.get((day.month, day.day)) or CONFIRMED.get(day)
    if holiday:
        return holiday
    return next((name for start, end, name in BREAKS if start <= day <= end), None)
