import csv
import datetime
from pathlib import Path
import urllib.parse
import yaml
import stockdemo.export as ex

def test_daily_headers_and_degrade(tmp_path,monkeypatch,fixture_data):
    data={"STOCK_DAY_ALL":fixture_data("twse_stock_day_all.json"),"BWIBBU_ALL":fixture_data("twse_bwibbu_all.json"),"T86":fixture_data("twse_t86_20261127.json"),"tpex_mainboard_daily_close_quotes":fixture_data("tpex_daily_close.json"),"MI_5MINS_HIST":fixture_data("taiex_mi_5mins_hist_202611.json"),"FMTQIK":fixture_data("twse_fmtqik_202611.json")}
    def fake(url):
        for k,v in data.items():
            if k in url:return v
        raise AssertionError(url)
    monkeypatch.setattr(ex.fetch,"get_json",fake)
    assert ex.daily(tmp_path,sleeper=lambda s:None)==0
    for f in ["bars.csv","valuation.csv","flows.csv","tickers.csv","index.csv"]: assert (tmp_path/f).exists()
    headers={"bars.csv":"code,trade_date,open,high,low,close,volume,value,trades,source","valuation.csv":"code,trade_date,pe,dividend_yield,pb","flows.csv":"code,trade_date,foreign_net,trust_net,dealer_net,total_net","tickers.csv":"code,name,market","index.csv":"code,trade_date,open,high,low,close,volume,value,trades,source"}
    for f,h in headers.items(): assert (tmp_path/f).read_text().splitlines()[0]==h
    monkeypatch.setattr(ex.fetch,"get_json",lambda url: (_ for _ in ()).throw(OSError("offline")) if "T86" in url else fake(url))
    assert ex.daily(tmp_path,sleeper=lambda s:None)==0 and len((tmp_path/"flows.csv").read_text().splitlines())==1
    monkeypatch.setattr(ex.fetch,"get_json",lambda url: (_ for _ in ()).throw(OSError("offline")))
    assert ex.daily(tmp_path,sleeper=lambda s:None)==2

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
    for filename,header in (("bars.csv","code,trade_date,open,high,low,close,volume,value,trades,source"),("valuation.csv","code,trade_date,pe,dividend_yield,pb"),("flows.csv","code,trade_date,foreign_net,trust_net,dealer_net,total_net"),("tickers.csv","code,name,market"),("index.csv","code,trade_date,open,high,low,close,volume,value,trades,source")):
        with (tmp_path/filename).open(newline="") as f: assert ",".join(next(csv.reader(f)))==header
    assert (tmp_path/"valuation.csv").read_text().splitlines()==["code,trade_date,pe,dividend_yield,pb"]
    assert (tmp_path/"flows.csv").read_text().splitlines()==["code,trade_date,foreign_net,trust_net,dealer_net,total_net"]
    assert len(sleeps)>=1 and all(s>=3 for s in sleeps)
    assert any("data_id=6488" in u for u in calls)

def test_daily_ticker_names(tmp_path,monkeypatch,fixture_data):
    data={"STOCK_DAY_ALL":fixture_data("twse_stock_day_all.json"),"BWIBBU_ALL":fixture_data("twse_bwibbu_all.json"),"T86":fixture_data("twse_t86_20261127.json"),"tpex_mainboard_daily_close_quotes":fixture_data("tpex_daily_close.json"),"MI_5MINS_HIST":fixture_data("taiex_mi_5mins_hist_202611.json"),"FMTQIK":fixture_data("twse_fmtqik_202611.json")}
    monkeypatch.setenv("STOCKDEMO_TICKERS","2330:tse,6488:otc")
    monkeypatch.setattr(ex.fetch,"get_json",lambda url: next(v for k,v in data.items() if k in url))
    assert ex.daily(tmp_path,sleeper=lambda s:None)==0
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
    for report in ("MI_5MINS_HIST","FMTQIK"):
        assert [urllib.parse.parse_qs(urllib.parse.urlparse(u).query)["date"][0] for u in calls if report in u]==[f"{year:04d}{month:02d}01" for year,month in expected]
    assert sleeps==[3]*32

def test_daily_taiex_month_merge_and_failure(tmp_path,monkeypatch,fixture_data):
    monkeypatch.setenv("STOCKDEMO_TICKERS","2330:tse")
    hist=fixture_data("taiex_mi_5mins_hist_202611.json")
    fmt=fixture_data("twse_fmtqik_202611.json")
    stock=fixture_data("twse_stock_day_all.json")
    calls=[]; sleeps=[]
    def fake(url):
        calls.append(url)
        if "STOCK_DAY_ALL" in url:return stock
        if "BWIBBU_ALL" in url:return []
        if "T86" in url:return {"date":"1151127","data":[]}
        if "MI_5MINS_HIST" in url:return hist
        if "FMTQIK" in url:return fmt
        raise AssertionError(url)
    monkeypatch.setattr(ex.fetch,"get_json",fake)
    assert ex.daily(tmp_path,sleeper=sleeps.append)==0
    assert len([u for u in calls if "MI_5MINS_HIST" in u])==1 and len([u for u in calls if "FMTQIK" in u])==1
    assert all("date=20261101" in u and "response=json" in u for u in calls if "MI_5MINS_HIST" in u or "FMTQIK" in u)
    with (tmp_path/"index.csv").open(newline="") as f: rows=list(csv.DictReader(f))
    assert len(rows)==3 and rows[0]["value"]=="799687507911" and sleeps==[3,3]
    merged_fmt=dict(fmt,data=[r for r in fmt["data"] if r[0]!="115/11/03"]+[["115/11/05","1","2","3","0","0"]])
    fmt=merged_fmt
    sleeps.clear()
    assert ex.daily(tmp_path,sleeper=sleeps.append)==0
    with (tmp_path/"index.csv").open(newline="") as f: rows=list(csv.DictReader(f))
    by_date={r["trade_date"]:r for r in rows}
    assert len(rows)==3 and set(by_date)=={"2026-11-02","2026-11-03","2026-11-04"}
    assert by_date["2026-11-02"]["value"]=="799687507911"
    assert by_date["2026-11-03"]["volume"]==by_date["2026-11-03"]["value"]==by_date["2026-11-03"]["trades"]==""
    assert by_date["2026-11-04"]["value"]=="1176930442854" and sleeps==[3,3]
    fmt=fixture_data("twse_fmtqik_202611.json")
    for filename in ("bars.csv","tickers.csv"):
        assert "TAIEX" not in (tmp_path/filename).read_text()
    def failed(url):
        if "STOCK_DAY_ALL" in url:return stock
        if "BWIBBU_ALL" in url:return []
        if "T86" in url:return {"date":"1151127","data":[]}
        if "MI_5MINS_HIST" in url:return hist
        raise OSError("offline")
    def hist_failed(url):
        if "STOCK_DAY_ALL" in url:return stock
        if "BWIBBU_ALL" in url:return []
        if "T86" in url:return {"date":"1151127","data":[]}
        if "MI_5MINS_HIST" in url:raise OSError("offline")
        if "FMTQIK" in url:return fmt
        raise AssertionError(url)
    monkeypatch.setattr(ex.fetch,"get_json",failed)
    assert ex.daily(tmp_path,sleeper=lambda s:None)==0
    with (tmp_path/"index.csv").open(newline="") as f: rows=list(csv.DictReader(f))
    assert len(rows)==3 and all(r["volume"]==r["value"]==r["trades"]=="" for r in rows)
    monkeypatch.setattr(ex.fetch,"get_json",hist_failed)
    assert ex.daily(tmp_path,sleeper=lambda s:None)==0
    assert (tmp_path/"index.csv").read_text().splitlines()==["code,trade_date,open,high,low,close,volume,value,trades,source"]
    assert len((tmp_path/"bars.csv").read_text().splitlines())>1


def test_daily_taiex_unreadable_month_is_logged(tmp_path,monkeypatch,fixture_data,capsys):
    monkeypatch.setenv("STOCKDEMO_TICKERS","2330:tse")
    hist=fixture_data("taiex_mi_5mins_hist_202611.json")
    fmt=fixture_data("twse_fmtqik_202611.json")
    stock=fixture_data("twse_stock_day_all.json")

    def run(out,hist_payload,fmt_payload):
        def fake(url):
            if "STOCK_DAY_ALL" in url:return stock
            if "BWIBBU_ALL" in url:return []
            if "T86" in url:return {"date":"1151127","data":[]}
            if "MI_5MINS_HIST" in url:return hist_payload
            if "FMTQIK" in url:return fmt_payload
            raise AssertionError(url)
        monkeypatch.setattr(ex.fetch,"get_json",fake)
        assert ex.daily(out,sleeper=lambda s:None)==0
        return capsys.readouterr()

    clean_result=run(tmp_path/"clean",hist,fmt)
    with (tmp_path/"clean"/"index.csv").open(newline="") as f: clean_rows=list(csv.DictReader(f))
    unreadable_hist=dict(hist,data=[*hist["data"],["合計"]+hist["data"][0][1:]])
    result=run(tmp_path/"one-bad-hist",unreadable_hist,fmt)
    with (tmp_path/"one-bad-hist"/"index.csv").open(newline="") as f: rows=list(csv.DictReader(f))
    assert rows==clean_rows and result.err=="" and clean_result.err==""

    all_bad_hist=dict(hist,data=[["合計"]+hist["data"][0][1:],None])
    result=run(tmp_path/"all-bad-hist",all_bad_hist,fmt)
    assert (tmp_path/"all-bad-hist"/"index.csv").read_text().splitlines()==["code,trade_date,open,high,low,close,volume,value,trades,source"]
    assert any(line.startswith("TAIEX 2026-11:") and "TAIEX: all 2 rows unreadable" in line for line in result.err.splitlines())

    all_bad_fmt=dict(fmt,data=[["合計"]+fmt["data"][0][1:],None])
    result=run(tmp_path/"all-bad-fmt",hist,all_bad_fmt)
    with (tmp_path/"all-bad-fmt"/"index.csv").open(newline="") as f: rows=list(csv.DictReader(f))
    assert len(rows)==3 and all(r["volume"]==r["value"]==r["trades"]=="" for r in rows)
    assert any(line.startswith("FMTQIK 2026-11:") and "FMTQIK: all 2 rows unreadable" in line for line in result.err.splitlines())


def test_daily_taiex_previous_month_early_in_month(tmp_path,monkeypatch,fixture_data):
    monkeypatch.setenv("STOCKDEMO_TICKERS","2330:tse")
    hist=fixture_data("taiex_mi_5mins_hist_202611.json")
    fmt=fixture_data("twse_fmtqik_202611.json")
    base=fixture_data("twse_stock_day_all.json")

    def run(latest,out):
        stock=[dict(row,Date=latest) for row in base]
        calls=[]; sleeps=[]
        def fake(url):
            calls.append(url)
            if "STOCK_DAY_ALL" in url:return stock
            if "BWIBBU_ALL" in url:return []
            if "T86" in url:return {"date":latest,"data":[]}
            if "MI_5MINS_HIST" in url:return hist
            if "FMTQIK" in url:return fmt
            raise AssertionError(url)
        monkeypatch.setattr(ex.fetch,"get_json",fake)
        assert ex.daily(out,sleeper=sleeps.append)==0
        index_calls=[u for u in calls if "MI_5MINS_HIST" in u or "FMTQIK" in u]
        return index_calls,sleeps

    calls,sleeps=run("1151207",tmp_path/"day7")
    assert [("MI_5MINS_HIST" in u,"date=20261101" in u,"date=20261201" in u) for u in calls]==[(True,True,False),(False,True,False),(True,False,True),(False,False,True)]
    assert sleeps==[3,3,3,3]
    with (tmp_path/"day7"/"index.csv").open(newline="") as f: rows=list(csv.DictReader(f))
    assert len(rows)==3

    calls,sleeps=run("1151208",tmp_path/"day8")
    assert len(calls)==2 and all("date=20261201" in u for u in calls)
    assert ("MI_5MINS_HIST" in calls[0]) and ("FMTQIK" in calls[1]) and sleeps==[3,3]


def test_backfill_exit_code_ignores_taiex(tmp_path,monkeypatch,fixture_data):
    monkeypatch.setenv("STOCKDEMO_TICKERS","2330:tse")
    stock=fixture_data("twse_stock_day_2330_202611.json")
    hist=fixture_data("taiex_mi_5mins_hist_202611.json")
    fmt=fixture_data("twse_fmtqik_202611.json")
    def stock_only(url):
        if "STOCK_DAY?" in url:return stock
        if "MI_5MINS_HIST" in url or "FMTQIK" in url:raise OSError("offline")
        raise AssertionError(url)
    monkeypatch.setattr(ex.fetch,"get_json",stock_only)
    assert ex.backfill(tmp_path/"stock-ok",months=1,sleeper=lambda s:None)==0
    assert (tmp_path/"stock-ok"/"index.csv").read_text().splitlines()==["code,trade_date,open,high,low,close,volume,value,trades,source"]

    def index_only(url):
        if "STOCK_DAY?" in url:return {"data":[]}
        if "data_id=2330" in url:return {"data":[]}
        if "MI_5MINS_HIST" in url:return hist
        if "FMTQIK" in url:return fmt
        raise AssertionError(url)
    monkeypatch.setattr(ex.fetch,"get_json",index_only)
    assert ex.backfill(tmp_path/"stock-empty",months=1,sleeper=lambda s:None)==2
    with (tmp_path/"stock-empty"/"index.csv").open(newline="") as f: rows=list(csv.DictReader(f))
    assert len(rows)==3
