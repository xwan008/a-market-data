"""Select latest completed market sessions using existing exchange calendars."""
from __future__ import annotations
import datetime as dt
import importlib.metadata
from zoneinfo import ZoneInfo

from global_digest_snapshot_research import FUTURES
from global_digest_source_probe import CN

CALENDARS={**dict.fromkeys(CN,"XSHG"),"hsi":"XHKG","hstech":"XHKG",
           "nikkei":"XTKS","kospi":"XKRX","sp500":"XNYS",
           "nasdaq_composite":"XNYS","dow":"XNYS",
           **dict.fromkeys(FUTURES,"CMES")}
ZONES={"XSHG":"Asia/Shanghai","XHKG":"Asia/Hong_Kong","XTKS":"Asia/Tokyo",
       "XKRX":"Asia/Seoul","XNYS":"America/New_York","CMES":"America/Chicago"}
CALENDAR_VERSION="4.13.1"
FUTURES_CALENDAR_VERSION="5.7.0"
PRODUCT_CALENDARS={"wti":"CMEGlobex_Crude"}
UTC=dt.timezone.utc
# HK closing auction may extend after the core close. A conservative buffer
# also avoids mistaking a just-closed/unfinished provider bar for a final bar.
BUFFER=dt.timedelta(minutes=15)

def session_reference(key,cutoff):
    import exchange_calendars as xc
    import pandas as pd
    version=importlib.metadata.version("exchange-calendars")
    if version!=CALENDAR_VERSION:
        raise ValueError("CALENDAR_VERSION_MISMATCH")
    name=CALENDARS[key]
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
        return {"calendar":name,"calendar_version":version,"calendar_kind":"product_specific_library_calendar",
                "timezone":"America/Chicago","expected_trade_date":completed.index[-1].date().isoformat(),
                "prior_trade_date":completed.index[-2].date().isoformat(),
                "session_open_at":session["market_open"].isoformat(),"session_close_at":session["market_close"].isoformat(),
                "cutoff_at":cutoff.isoformat(),"official_notice_reviewed":False}
    c=xc.get_calendar(name)
    local=cutoff.astimezone(ZoneInfo(ZONES[name])).date()
    if not (c.first_session.date()<=local<=c.last_session.date()):
        raise ValueError("CALENDAR_COVERAGE_OUT_OF_RANGE")
    end=pd.Timestamp(local.isoformat())
    start=end-pd.Timedelta(days=30)
    schedule=c.schedule.loc[start:end]
    completed=schedule[schedule["close"]<=pd.Timestamp(cutoff-BUFFER)]
    if len(completed)<2:
        raise ValueError("INSUFFICIENT_CALENDAR_SESSIONS")
    session=completed.iloc[-1]
    date=completed.index[-1].date().isoformat()
    return {"calendar":name,"calendar_version":version,"calendar_kind":"independent_library_calendar","timezone":ZONES[name],
            "expected_trade_date":date,"prior_trade_date":completed.index[-2].date().isoformat(),
            "session_open_at":session["open"].isoformat(),"session_close_at":session["close"].isoformat(),
            "cutoff_at":cutoff.isoformat(),"official_notice_reviewed":False,
            "market_specific_limit":"SZ uses mainland Shanghai calendar; US indices use NYSE regular session" if key in ("szse","chinext","nasdaq_composite","sp500","dow") else None}

