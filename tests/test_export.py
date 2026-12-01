import csv
import datetime
from pathlib import Path
import urllib.parse
import pytest
import yaml
import stockdemo.export as ex

def test_daily_headers_and_degrade(tmp_path,monkeypatch,fixture_data):
    data={"STOCK_DAY_ALL":fixture_data("twse_stock_day_all.json"),"BWIBBU_ALL":fixture_data("twse_bwibbu_all.json"),"T86":fixture_data("twse_t86_20261127.json"),"tpex_mainboard_daily_close_quotes":fixture_data("tpex_daily_close.json")}
    def fake(url):
        for k,v in data.items():
            if k in url:return v
        raise AssertionError(url)
    monkeypatch.setattr(ex.fetch,"get_json",fake)
    assert ex.daily(tmp_path)==0
    for f in ["bars.csv","valuation.csv","flows.csv","tickers.csv"]: assert (tmp_path/f).exists()
    headers={"bars.csv":"code,trade_date,open,high,low,close,volume,value,trades,source","valuation.csv":"code,trade_date,pe,dividend_yield,pb","flows.csv":"code,trade_date,foreign_net,trust_net,dealer_net,total_net","tickers.csv":"code,name,market"}
    for f,h in headers.items(): assert (tmp_path/f).read_text().splitlines()[0]==h
    monkeypatch.setattr(ex.fetch,"get_json",lambda url: (_ for _ in ()).throw(OSError("offline")) if "T86" in url else fake(url))
    assert ex.daily(tmp_path)==0 and len((tmp_path/"flows.csv").read_text().splitlines())==1
    monkeypatch.setattr(ex.fetch,"get_json",lambda url: (_ for _ in ()).throw(OSError("offline")))
    assert ex.daily(tmp_path)==2

def test_backfill_throttle_and_otc_fallback(tmp_path,monkeypatch):
    monkeypatch.setenv("STOCKDEMO_TICKERS","2330:tse,6488:otc")
    sleeps=[]; calls=[]
    def fake(url):
        calls.append(url)
        if "data_id=6488" in url:return {"data":[]}
        if "exchangeReport/STOCK_DAY" in url:return {"data":[]}
        raise OSError()
    monkeypatch.setattr(ex.fetch,"get_json",fake)
    ex.backfill(tmp_path,months=2,sleeper=sleeps.append)
    for filename,header in (("bars.csv","code,trade_date,open,high,low,close,volume,value,trades,source"),("valuation.csv","code,trade_date,pe,dividend_yield,pb"),("flows.csv","code,trade_date,foreign_net,trust_net,dealer_net,total_net"),("tickers.csv","code,name,market")):
        with (tmp_path/filename).open(newline="") as f: assert ",".join(next(csv.reader(f)))==header
    assert (tmp_path/"valuation.csv").read_text().splitlines()==["code,trade_date,pe,dividend_yield,pb"]
    assert (tmp_path/"flows.csv").read_text().splitlines()==["code,trade_date,foreign_net,trust_net,dealer_net,total_net"]
    assert len(sleeps)>=1 and all(s>=3 for s in sleeps)
    assert any("data_id=6488" in u for u in calls)

def test_daily_ticker_names(tmp_path,monkeypatch,fixture_data):
    data={"STOCK_DAY_ALL":fixture_data("twse_stock_day_all.json"),"BWIBBU_ALL":fixture_data("twse_bwibbu_all.json"),"T86":fixture_data("twse_t86_20261127.json"),"tpex_mainboard_daily_close_quotes":fixture_data("tpex_daily_close.json")}
    monkeypatch.setenv("STOCKDEMO_TICKERS","2330:tse,6488:otc")
    monkeypatch.setattr(ex.fetch,"get_json",lambda url: next(v for k,v in data.items() if k in url))
    assert ex.daily(tmp_path)==0
    with (tmp_path/"tickers.csv").open(newline="") as f: names={r["code"]:r["name"] for r in csv.DictReader(f)}
    assert names["2330"]=="台積電"
    assert names["6488"]=="環球晶"

def test_backfill_job_requests_eleven_months():
    root=Path(__file__).resolve().parents[1]
    resources=list(yaml.safe_load_all((root/"deploy/jobs.yaml").read_text()))
    job=next(r for r in resources if r and r.get("kind")=="Job" and r["metadata"]["name"]=="stock-demo-backfill")
    backfill_command=next(c["command"] for c in job["spec"]["template"]["spec"]["initContainers"] if c["name"]=="export")
    assert backfill_command==["python","-m","stockdemo.export","backfill","--out","/work","--months","11"]
    assert all(isinstance(item,str) for item in backfill_command)
    cronjob=next(r for r in resources if r and r.get("kind")=="CronJob" and r["metadata"]["name"]=="stock-demo-daily")
    daily_command=next(c["command"] for c in cronjob["spec"]["jobTemplate"]["spec"]["template"]["spec"]["initContainers"] if c["name"]=="export")
    assert daily_command==["python","-m","stockdemo.export","daily","--out","/work"]

def test_backfill_eleven_months_are_consecutive_and_paced(tmp_path,monkeypatch):
    monkeypatch.setenv("STOCKDEMO_TICKERS","2330:tse,6488:otc")
    calls=[]; sleeps=[]
    def fake(url):
        calls.append(url)
        return {"data":[]}
    monkeypatch.setattr(ex.fetch,"get_json",fake)
    today=datetime.date.today()
    ex.backfill(tmp_path,months=11,sleeper=sleeps.append)
    expected=[]
    year,month=today.year,today.month
    for _ in range(11):
        expected.append((year,month))
        month-=1
        if month==0: year-=1; month=12
    expected.reverse()
    twse_dates=[]; finmind_starts=[]
    for url in calls:
        query=urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        if "STOCK_DAY" in url: twse_dates.append(query["date"][0])
        if query.get("data_id")==["6488"]: finmind_starts.append(query["start_date"][0])
    assert twse_dates==[f"{year:04d}{month:02d}01" for year,month in expected]
    assert finmind_starts==[f"{year:04d}-{month:02d}-01" for year,month in expected]
    assert sleeps==[3]*10
