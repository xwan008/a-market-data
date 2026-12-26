"""Select latest completed market sessions using existing exchange calendars."""
from __future__ import annotations
import datetime as dt
import importlib.metadata
from zoneinfo import ZoneInfo

from global_digest_snapshot_research import FUTURES
from global_digest_source_probe import CN

CALENDARS={**dict.fromkeys(CN,"XSHG"),"hsi":"XHKG",
           "nikkei":"XTKS","kospi":"XKRX","sp500":"XNYS",
           "nasdaq_composite":"XNYS","dow":"XNYS"}
ZONES={"XSHG":"Asia/Shanghai","XHKG":"Asia/Hong_Kong","XTKS":"Asia/Tokyo",
       "XKRX":"Asia/Seoul","XNYS":"America/New_York"}
CALENDAR_VERSION="4.13.1"
FUTURES_CALENDAR_VERSION="5.7.0"
PRODUCT_CALENDARS={"wti":"CMEGlobex_Crude"}
# HK closing auction may extend after the core close. A conservative buffer
# also avoids mistaking a just-closed/unfinished provider bar for a final bar.
BUFFER=dt.timedelta(minutes=15)

# Temporary, bounded extension of the pinned XSHG calendar (ends 2026).
# The official 2027 SSE/SZSE notices agree; weekends are excluded separately.
# https://www.sse.com.cn/disclosure/announcement/general/c/c_20261223_10841920.shtml
# https://www.szse.cn/English/services/trading/calendar/
CN_2027_CLOSED = frozenset("""
    0101 0205 0208 0209 0210 0211 0212 0405 0503 0504 0505
    0609 0915 1001 1004 1005 1006 1007
""".split())
CN_2027_START = dt.date(2027, 1, 1)
CN_2027_END = dt.date(2027, 12, 31)

# LME closed days only, not non-prompt days or substitute prompt dates.
# https://www.lme.com/-/media/files/trading/lme-trading-calendar-2025-2035.pdf
LME_CLOSED = {
    2025: "0101 0418 0421 0505 0526 0825 1225 1226",
    2026: "0101 0403 0406 0504 0525 0831 1225 1228",
    2027: "0101 0326 0329 0503 0531 0830 1227 1228",
    2028: "0103 0414 0417 0501 0529 0828 1225 1226",
    2029: "0101 0330 0402 0507 0528 0827 1225 1226",
    2030: "0101 0419 0422 0506 0527 0826 1225 1226",
    2031: "0101 0411 0414 0505 0526 0825 1225 1226",
    2032: "0101 0326 0329 0503 0531 0830 1227 1228",
    2033: "0103 0415 0418 0502 0530 0829 1226 1227",
    2034: "0102 0407 0410 0501 0529 0828 1225 1226",
    2035: "0101 0323 0326 0507 0528 0827 1225 1226",
}


def copper_expected_date(cutoff):
    """Minimum date due by the digest's next-business-day review, London time."""
    local = cutoff.astimezone(ZoneInfo("Europe/London"))
    # Internal grace period for delayed public tables, not an exchange SLA.
    day = local.date()
    if local.time() < dt.time(11, 30):
        day -= dt.timedelta(days=1)
    # Find the latest eligible publication day, then the session it covers.
    for _ in range(2):
        while day.year in LME_CLOSED:
            if day.weekday() < 5 and day.strftime("%m%d") not in LME_CLOSED[day.year].split():
                break
            day -= dt.timedelta(days=1)
        else:
            return None
        result = day
        day -= dt.timedelta(days=1)
    return result.isoformat()


def session_reference(key,cutoff):
    import exchange_calendars as xc
    import pandas as pd
    version=importlib.metadata.version("exchange-calendars")
    if version!=CALENDAR_VERSION:
        raise ValueError("CALENDAR_VERSION_MISMATCH")
    if key in FUTURES:
        import pandas_market_calendars as pmc
        version=importlib.metadata.version("pandas-market-calendars")
        if version!=FUTURES_CALENDAR_VERSION:
            raise ValueError("PRODUCT_CALENDAR_VERSION_MISMATCH")
        local=cutoff.astimezone(ZoneInfo("America/Chicago")).date()
        name=PRODUCT_CALENDARS[key]
        c=pmc.get_calendar(name)
        schedule=c.schedule(start_date=local-dt.timedelta(days=30),end_date=local)
        completed=schedule[schedule["market_close"]<=pd.Timestamp(cutoff-BUFFER)]
        if len(completed)<2:
            raise ValueError("INSUFFICIENT_PRODUCT_CALENDAR_SESSIONS")
        session=completed.iloc[-1]
        return {"expected_trade_date":completed.index[-1].date().isoformat(),
                "prior_trade_date":completed.index[-2].date().isoformat(),
                "session_close_at":session["market_close"].isoformat()}
    name=CALENDARS[key]
    c=xc.get_calendar(name)
    local=cutoff.astimezone(ZoneInfo(ZONES[name])).date()
    # Extend only the known pinned mainland boundary, never an unknown year,
    # other exchange, or unexpectedly shortened source calendar.
    cn_extension=(name=="XSHG" and c.last_session.date()==dt.date(2026,12,31)
                  and CN_2027_START<=local<=CN_2027_END)
    if not (c.first_session.date()<=local<=c.last_session.date()) and not cn_extension:
        raise ValueError("CALENDAR_COVERAGE_OUT_OF_RANGE")
    end=pd.Timestamp(local.isoformat())
    start=end-pd.Timedelta(days=30)
    schedule=c.schedule.loc[start:end, ["close"]]
    if cn_extension:
        days=pd.bdate_range(max(start,pd.Timestamp(CN_2027_START)),end)
        days=days[~days.strftime("%m%d").isin(CN_2027_CLOSED)]
        # Normal SSE/SZSE close at 15:00 local; retain the existing 15-minute
        # publication buffer and actual library sessions for December 2026.
        closes=(days+pd.Timedelta(hours=15)).tz_localize(ZONES[name]).tz_convert("UTC")
        schedule=pd.concat([schedule,pd.DataFrame({"close":closes},index=days)])
    completed=schedule[schedule["close"]<=pd.Timestamp(cutoff-BUFFER)]
    if len(completed)<2:
        raise ValueError("INSUFFICIENT_CALENDAR_SESSIONS")
    session=completed.iloc[-1]
    date=completed.index[-1].date().isoformat()
    return {"expected_trade_date":date,"prior_trade_date":completed.index[-2].date().isoformat(),
            "session_close_at":session["close"].isoformat()}

