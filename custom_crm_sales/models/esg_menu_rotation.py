"""Which menu week a date serves: menu weeks follow the calendar month.

Weeks start on Monday and belong to the month of their Monday. In each month the menu weeks run 1, 2, ...,
length, then start again (2-week rotation: 1, 2, 1, 2). A month with a fifth Monday has a fifth week: it
serves menu week 5, its own menu (by default a copy of week 1). A 1-week rotation serves week 1 every week.
"""
from datetime import timedelta


def monday_of(day):
    return day - timedelta(days=day.weekday())


def week_of_month(day):
    """1-5: the n-th Monday of its month, for the week the date falls in."""
    return (monday_of(day).day - 1) // 7 + 1


def menu_week_for(length, day):
    length = max(int(length or 1), 1)
    if length == 1:
        return 1
    n = week_of_month(day)
    if n == 5:
        return 5
    return (n - 1) % length + 1


def has_fifth_week(length, start, end):
    """The contract period has a week that serves menu week 5 (rotations of 2 to 4 weeks)."""
    if not start or not end or not 2 <= int(length or 1) <= 4:
        return False
    day = monday_of(start)
    while day <= end:
        if day.day >= 29 and day + timedelta(days=6) >= start:
            return True
        day += timedelta(days=7)
    return False


def serves_text(length, week_no):
    """Plain words for the calendar weeks a menu week serves."""
    length = max(int(length or 1), 1)
    if length == 1:
        return 'every week'
    if week_no == 5 and length < 5:
        return 'the 5th week of a month (fifth Monday)'
    return 'week(s) %s of each month' % ', '.join(str(k) for k in range(week_no, 5, length)) \
        if week_no <= 4 else 'the 5th week of a month'
