import csv
from pathlib import Path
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
