"""The pause that a source asks for in `Retry-After` (RFC 9110), and how a message says it."""

import re
from datetime import UTC, datetime, timedelta

TOO_MANY_REQUESTS = 429
_SERVER_ERRORS = 500

# A longer number stands for this one: no wait and no file is that big, and `int` refuses a text that is too long.
_EXACT_DIGITS = 18

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_WEEKDAY = f"(?P<weekday>{'|'.join(_WEEKDAYS)})"
_MONTH = f"(?P<month>{'|'.join(_MONTHS)})"
_CLOCK = "(?P<hour>[0-9]{2}):(?P<minute>[0-9]{2}):(?P<second>[0-9]{2})"
# The three forms of a date in HTTP. The zone is always GMT; some servers write it as in an e-mail, `+0000`.
_DATES = (
    re.compile(f"{_WEEKDAY}, (?P<day>[0-9]{{2}}) {_MONTH} (?P<year>[0-9]{{4}}) {_CLOCK} (?:GMT|UTC|[+-]0000)"),
    re.compile(f"{_WEEKDAY}[a-z]*day, (?P<day>[0-9]{{2}})-{_MONTH}-(?P<short_year>[0-9]{{2}}) {_CLOCK} GMT"),
    re.compile(f"{_WEEKDAY} {_MONTH} (?P<day>[0-9 ][0-9]) {_CLOCK} (?P<year>[0-9]{{4}})"),
)

_MINUTE, _HOUR, _DAY, _YEAR = 60, 3600, 86400, 365 * 86400


def whole_number(text):
    """The value of a number written only with the digits 0 to 9, or `None`.

    `isdigit` alone also accepts the digits of other scripts and `²`, which `int` reads or refuses."""
    if not (text.isascii() and text.isdigit()):
        return None
    digits = text.lstrip("0") or "0"
    return int(digits) if len(digits) <= _EXACT_DIGITS else 10**_EXACT_DIGITS


def _full_year(short_year, this_year):
    """The year of a date that gives only two digits: never more than 50 years ahead."""
    latest = this_year + 50
    return latest - (latest - short_year) % 100


def http_date(text, this_year):
    """The moment of an HTTP date; `None` for another text and for a day, an hour or a weekday that does not exist."""
    found = next((match for form in _DATES if (match := form.fullmatch(text))), None)
    if found is None:
        return None
    part = found.groupdict()
    year = int(part["year"]) if "year" in part else _full_year(int(part["short_year"]), this_year)
    # The leap second is written as second 60 of the last minute of a day.
    leap = (part["hour"], part["minute"], part["second"]) == ("23", "59", "60")
    clock = int(part["hour"]), int(part["minute"]), 59 if leap else int(part["second"])
    try:
        moment = datetime(year, _MONTHS.index(part["month"]) + 1, int(part["day"]), *clock, tzinfo=UTC)
        after = moment + timedelta(seconds=leap)
    except (ValueError, OverflowError):
        return None
    return after if _WEEKDAYS[moment.weekday()] == part["weekday"] else None


def asked_seconds(value, now, sent=None):
    """The seconds that `value`, a `Retry-After`, asks for, rounded up; `None` when it cannot be read.

    A date counts from `now` or from `sent` (the `Date` of the same answer), whichever is earlier: a clock that is
    ahead on this computer does not make the wait shorter."""
    text = str(value or "").strip(" \t")
    seconds = whole_number(text)
    if seconds is not None:
        return seconds
    until = http_date(text, now.year)
    if until is None:
        return None
    start = min(now, http_date(str(sent or "").strip(" \t"), now.year) or now)
    return max(0, -((start - until) // timedelta(seconds=1)))


def wait_text(wait):
    """`45 s`, `600 s (about 10 minutes)` or `more than a year`."""
    if wait > _YEAR:
        return "more than a year"
    for size, name in ((_DAY, "days"), (_HOUR, "hours"), (_MINUTE, "minutes")):
        if wait >= 2 * size:
            return f"{wait} s (about {-(-wait // size)} {name})"
    return f"{wait} s"


def is_pause(code, asked):
    """Whether a refusal is the source asking for time: any 429, and a 5xx that brings a `Retry-After` (`asked`)."""
    return code == TOO_MANY_REQUESTS or (code >= _SERVER_ERRORS and asked)


def refusal_text(code, wait):
    """The end of a search or a lookup that the source refused with a pause of `wait` seconds (`None`: unreadable)."""
    limited = code == TOO_MANY_REQUESTS
    what = f"{'Quota reached' if limited else 'The source is not available now'} (HTTP {code})"
    if wait:
        return f"{what}; the source asks you to wait {wait_text(wait)} before you try again"
    return f"{what}; wait for the source's limit to pass" if limited else f"{what}; try again later"


def download_text(wait):
    """What the refusal of a download says about the pause."""
    if wait:
        return f"it asks you to wait {wait_text(wait)} before you try again"
    return "it asks for a pause and does not say for how long. Wait a few minutes before you try again"
