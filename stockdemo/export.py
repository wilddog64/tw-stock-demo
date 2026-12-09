import argparse, csv, datetime as dt, sys, time, urllib.parse
from pathlib import Path
from . import fetch
from .config import tickers
from .parse import parse_stock_day_all, parse_bwibbu, parse_t86, parse_tpex, parse_stock_day, parse_finmind, parse_taiex_hist, parse_fmtqik, parse_tpex_peratio, parse_tpex_3insti

BASE="https://openapi.twse.com.tw/v1/exchangeReport/"


def urls():
    return {
      "bars": BASE+"STOCK_DAY_ALL", "valuation": BASE+"BWIBBU_ALL",
      "flows": "https://www.twse.com.tw/rwd/zh/fund/T86", "tpex":"https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes",
      "tpex_valuation": "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_peratio_analysis",
      "tpex_flows": "https://www.tpex.org.tw/openapi/v1/tpex_3insti_daily_trading",
      "taiex": "https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST", "turnover": "https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK"}


def _write(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as f:
        w=csv.DictWriter(f, fieldnames=fields); w.writeheader()
        for r in rows:
            w.writerow({k:(v.isoformat() if isinstance(v, dt.date) else v) for k,v in r.items() if k in fields})

BAR_FIELDS="code trade_date open high low close volume value trades source".split()
VAL_FIELDS="code trade_date pe dividend_yield pb".split()
FLOW_FIELDS="code trade_date foreign_net trust_net dealer_net total_net".split()
TICKER_FIELDS="code name market".split()
INDEX_FIELDS="code trade_date open high low close volume value trades source".split()


def _index_month(year, month, pace):
    query=urllib.parse.urlencode({"date": f"{year:04d}{month:02d}01", "response": "json"})
    try:
        pace(); ohlc=parse_taiex_hist(fetch.get_json(urls()["taiex"]+"?"+query))
    except Exception as e:
        print(f"TAIEX {year}-{month:02d}: {e}",file=sys.stderr); ohlc=[]
    try:
        pace(); turnover=parse_fmtqik(fetch.get_json(urls()["turnover"]+"?"+query))
    except Exception as e:
        print(f"FMTQIK {year}-{month:02d}: {e}",file=sys.stderr); turnover={}
    return [dict(**r, **turnover.get(r["trade_date"], {"volume":None,"value":None,"trades":None})) for r in ohlc]


def _dedupe_index(rows):
    return list({r["trade_date"]:r for r in rows}.values())


def _ticker_rows(names=None):
    names=names or {}
    return [dict(code=c,name=(str(names.get(c, c)).strip() or c),market=m) for c,m in tickers()]


def daily(out, sleeper=time.sleep):
    out=Path(out); out.mkdir(parents=True,exist_ok=True); errs=[]; names={}
    try:
        raw=fetch.get_json(urls()["bars"]); bars=parse_stock_day_all(raw)
        names.update({str(r.get("Code", "")).strip(): str(r.get("Name", "")).strip() for r in raw if r.get("Code") and str(r.get("Name", "")).strip()})
    except Exception as e:
        print(f"STOCK_DAY_ALL: {e}",file=sys.stderr); bars=[]; errs.append("bars")
    dates=[r["trade_date"] for r in bars]; latest=max(dates) if dates else None
    for c,m in tickers():
        if m=="otc":
            try:
                raw_tpex=fetch.get_json(urls()["tpex"])
                bars.extend(parse_tpex(raw_tpex, [c]))
                names.update({str(r.get("SecuritiesCompanyCode", "")).strip(): str(r.get("CompanyName", "")).strip() for r in raw_tpex if r.get("SecuritiesCompanyCode") and str(r.get("CompanyName", "")).strip()})
            except Exception as e: print(f"TPEx {c}: {e}",file=sys.stderr)
    vals=[]; flows=[]; index_rows=[]
    if latest:
        try: vals=parse_bwibbu(fetch.get_json(urls()["valuation"]))
        except Exception as e: print(f"BWIBBU_ALL: {e}",file=sys.stderr)
        try:
            q=urllib.parse.urlencode({"date":latest.strftime("%Y%m%d"),"selectType":"ALLBUT0999","response":"json"})
            flows=parse_t86(fetch.get_json(urls()["flows"]+"?"+q))
        except Exception as e: print(f"T86: {e}",file=sys.stderr)
        def pace(): sleeper(3)
        if latest.day <= 7:
            prev=latest.replace(day=1)-dt.timedelta(days=1)
            index_rows.extend(_index_month(prev.year,prev.month,pace))
        index_rows.extend(_index_month(latest.year,latest.month,pace))
    otc=[c for c,m in tickers() if m=="otc"]
    if otc:
        for label, parser, target in (("valuation", parse_tpex_peratio, vals), ("flows", parse_tpex_3insti, flows)):
            try:
                rows=parser(fetch.get_json(urls()["tpex_"+label]), allowed=otc)
                target.extend(rows)
                if latest and rows:
                    newest=max(r["trade_date"] for r in rows)
                    if newest < latest:
                        print(f"TPEx {label}: data date {newest}, latest {latest} (not yet published)",file=sys.stderr)
            except Exception as e: print(f"TPEx {label}: {e}",file=sys.stderr)
    _write(out/"bars.csv",BAR_FIELDS,bars); _write(out/"valuation.csv",VAL_FIELDS,vals); _write(out/"flows.csv",FLOW_FIELDS,flows); _write(out/"tickers.csv",TICKER_FIELDS,_ticker_rows(names)); _write(out/"index.csv",INDEX_FIELDS,_dedupe_index(index_rows))
    return 0 if bars and "bars" not in errs else 2


def backfill(out, months=6, sleeper=time.sleep):
    out=Path(out); out.mkdir(parents=True,exist_ok=True); rows=[]; now=dt.date.today(); months_list=[]; twse_calls=0
    year,month=now.year,now.month
    for _ in range(months):
        months_list.append((year,month)); month-=1
        if month==0:year-=1;month=12
    for code,market in tickers():
        for year,month in reversed(months_list):
            start=dt.date(year,month,1); end=(start+dt.timedelta(days=40)).replace(day=1)-dt.timedelta(days=1)
            try:
                if market!="tse": raise RuntimeError("OTC uses FinMind")
                url="https://www.twse.com.tw/exchangeReport/STOCK_DAY?"+urllib.parse.urlencode({"response":"json","date":start.strftime("%Y%m01"),"stockNo":code})
                if twse_calls: sleeper(3)
                twse_calls += 1
                rows.extend(parse_stock_day(fetch.get_json(url),code,[code]))
            except Exception as e:
                print(f"TWSE {code} {year}-{month}: {e}",file=sys.stderr)
                try:
                    url="https://api.finmindtrade.com/api/v4/data?"+urllib.parse.urlencode({"dataset":"TaiwanStockPrice","data_id":code,"start_date":start.isoformat(),"end_date":end.isoformat()})
                    rows.extend(parse_finmind(fetch.get_json(url),code,[code]))
                except Exception as fallback: print(f"FinMind {code}: {fallback}",file=sys.stderr)
    index_rows=[]
    def pace_index():
        nonlocal twse_calls
        if twse_calls: sleeper(3)
        twse_calls += 1
    for year,month in reversed(months_list): index_rows.extend(_index_month(year,month,pace_index))
    _write(out/"bars.csv",BAR_FIELDS,rows); _write(out/"valuation.csv",VAL_FIELDS,[]); _write(out/"flows.csv",FLOW_FIELDS,[]); _write(out/"tickers.csv",TICKER_FIELDS,_ticker_rows()); _write(out/"index.csv",INDEX_FIELDS,_dedupe_index(index_rows)); return 0 if rows else 2


def main(argv=None):
    p=argparse.ArgumentParser(); p.add_argument("mode",choices=["daily","backfill"]); p.add_argument("--out",required=True); p.add_argument("--months",type=int,default=6); a=p.parse_args(argv)
    return daily(a.out) if a.mode=="daily" else backfill(a.out,a.months)

if __name__=="__main__": raise SystemExit(main())
