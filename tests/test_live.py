from datetime import datetime
from zoneinfo import ZoneInfo
from decimal import Decimal
from stockdemo.live import Poller, market_open, metrics
TZ=ZoneInfo("Asia/Taipei")
def test_hours_and_gate():
    assert market_open(datetime(2026,11,30,9,0,tzinfo=TZ))
    assert market_open(datetime(2026,11,30,13,35,tzinfo=TZ))
    assert not market_open(datetime(2026,11,30,13,36,tzinfo=TZ))
    assert not market_open(datetime(2026,11,28,10,0,tzinfo=TZ))
    calls=[]; p=Poller(fetcher=lambda u:calls.append(u) or {},clock=lambda:datetime(2026,11,28,10,0,tzinfo=TZ))
    assert not p.poll_once() and not calls
    p.clock=lambda:datetime(2026,11,30,10,0,tzinfo=TZ); assert p.poll_once() and calls and p.errors==0

def test_backoff():
    p=Poller(fetcher=lambda u:(_ for _ in ()).throw(OSError()),interval=10,clock=lambda:datetime(2026,11,30,10,0,tzinfo=TZ))
    for v in [20,40,80,120,120]: assert not p.poll_once() and p.errors>0; assert p.interval==v
    p.fetcher=lambda u:{"msgArray":[]}; assert p.poll_once() and p.errors==5 and p.interval==10

def test_keeps_price_when_snapshot_has_no_usable_price():
    responses=iter([
        {"msgArray":[{"c":"2330","z":"100","y":"90","tlong":"1000"}]},
        {"msgArray":[{"c":"2330","z":"-","y":"80","tlong":"2000"}]},
        {"msgArray":[{"c":"2330","z":"110","y":"80","tlong":"3000"}]},
    ])
    p=Poller(fetcher=lambda url:next(responses),clock=lambda:datetime(2026,11,30,10,0,tzinfo=TZ))
    assert p.poll_once() and p.errors==0
    assert p.values["2330"]["last_price"]==Decimal("100")
    assert p.poll_once() and p.errors==0
    kept=p.values["2330"]
    assert kept["last_price"]==Decimal("100") and kept["price_source"]=="kept"
    assert kept["change_percent"]==Decimal("25")
    exposition=metrics(p)
    assert 'tw_stock_last_price{code="2330",market="tse"} 100' in exposition
    assert 'tw_stock_change_percent{code="2330",market="tse"} 25' in exposition
    assert p.poll_once() and p.errors==0
    assert p.values["2330"]["last_price"]==Decimal("110")
    assert p.values["2330"]["price_source"]=="trade"

def test_kept_price_without_previous_close_has_no_change():
    responses=iter([
        {"msgArray":[{"c":"2330","z":"100","y":"90","tlong":"1000"}]},
        {"msgArray":[{"c":"2330","z":"-","tlong":"2000"}]},
    ])
    p=Poller(fetcher=lambda url:next(responses),clock=lambda:datetime(2026,11,30,10,0,tzinfo=TZ))
    assert p.poll_once() and p.errors==0
    assert p.poll_once() and p.errors==0
    assert p.values["2330"]["last_price"]==Decimal("100")
    assert p.values["2330"]["price_source"]=="kept"
    assert p.values["2330"]["change_percent"] is None

def test_metrics():
    p=Poller(clock=lambda:datetime(2026,11,30,10,0,tzinfo=TZ)); p.values={"2330":{"last_price":Decimal("2280"),"prev_close":Decimal("2180"),"change_percent":Decimal("4.587155963302752293577981651"),"timestamp":Decimal("1796020200")}}
    text=metrics(p,datetime(2026,11,30,10,0,tzinfo=TZ))
    assert 'tw_stock_last_price{code="2330",market="tse"} 2280' in text
    assert "# TYPE tw_stock_last_price gauge" in text and "NaN" not in text

def test_fixture_metrics_exact(fixture_data):
    from stockdemo.parse import parse_mis
    snapshot=parse_mis(fixture_data("twse_mis_20261130.json"))
    p=Poller(); p.values=snapshot
    exposition=metrics(p)
    assert 'tw_stock_last_price{code="2330",market="tse"} 2280.0000' in exposition
    assert 'tw_stock_prev_close{code="2330",market="tse"} 2180.0000' in exposition
    assert 'tw_stock_quote_timestamp_seconds{code="2330",market="tse"} 1796020200' in exposition

def test_metric_label_escaping_and_base(monkeypatch):
    import stockdemo.live as live
    monkeypatch.setattr(live,"tickers",lambda:[('a"b','tse')])
    p=Poller(interval=1); p.values={'a"b':{"last_price":Decimal("1")}}
    assert p.base==5
    assert 'code="a\\"b",market="tse"' in metrics(p)

def test_ticker_config_rejects_non_alphanumeric(monkeypatch):
    from stockdemo.config import tickers
    monkeypatch.setenv("STOCKDEMO_TICKERS",'2330:tse,a"b:tse,6488:otc')
    assert tickers()==[("2330","tse"),("6488","otc")]

def test_default_tickers_are_ten(monkeypatch):
    from stockdemo.config import tickers
    monkeypatch.delenv("STOCKDEMO_TICKERS", raising=False)
    assert tickers()==[("2330","tse"),("2317","tse"),("2454","tse"),("0050","tse"),("6488","otc"),("2308","tse"),("3711","tse"),("2303","tse"),("2881","tse"),("2412","tse")]
