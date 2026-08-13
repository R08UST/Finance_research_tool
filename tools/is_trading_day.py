"""Trading-day guard for the 3 AM EOD watch reports.

The reports run at 03:00 and read the *previous* day's close. So whether a run
has fresh data depends on whether *yesterday* was an A-share trading day — not
today. This script exits 0 when the run should proceed (yesterday was a trading
day) and 1 when it should be skipped (yesterday was a weekend or public holiday,
so the data would just duplicate the last trading day's close).

A-share trading day = Mon-Fri AND not a CN public holiday.
NOTE: 调休补班的周末 are NOT trading days (the exchange stays closed), so we
require weekday < 5 in addition to the holiday check. Do NOT use
chinese_calendar.is_workday(), which counts make-up Saturdays as workdays.

Usage:
    python tools/is_trading_day.py            # checks yesterday (default)
    python tools/is_trading_day.py --date YYYY-MM-DD   # check a specific date
    python tools/is_trading_day.py --today    # check today instead of yesterday
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys


def is_trading_day(d: dt.date) -> bool:
    """True if d is an A-share trading day (Mon-Fri and not a CN holiday)."""
    if d.weekday() >= 5:  # Sat/Sun never trade, incl. 调休补班 weekends
        return False
    try:
        import chinese_calendar as cc
        return not cc.is_holiday(d)
    except ImportError:
        # library missing -> best effort: weekday already passed, assume trading
        print("WARN: chinese_calendar not installed, falling back to weekday-only",
              file=sys.stderr)
        return True
    except NotImplementedError:
        # date outside the library's coverage -> best effort weekday-only
        print(f"WARN: {d} outside chinese_calendar coverage, weekday-only fallback",
              file=sys.stderr)
        return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="YYYY-MM-DD to check (default: yesterday)")
    ap.add_argument("--today", action="store_true",
                    help="check today instead of yesterday")
    args = ap.parse_args()

    if args.date:
        ref = dt.date.fromisoformat(args.date)
    else:
        ref = dt.date.today() - (dt.timedelta(0) if args.today else dt.timedelta(days=1))

    ok = is_trading_day(ref)
    print(f"{ref} {'TRADING' if ok else 'NON-TRADING'}", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
