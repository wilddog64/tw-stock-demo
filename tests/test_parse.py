from datetime import date
from decimal import Decimal
import pytest
from stockdemo import parse

def test_stock_day_all(fixture_data):
    rows=parse.parse_stock_day_all(fixture_data("twse_stock_day_all.json"))
    assert len(rows)==4 and all(r["trade_date"]==date(2026,11,27) for r in rows)
    assert next(r for r in rows if r["code"]=="2330")["close"]==Decimal(fixture_data("twse_stock_day_all.json")[2]["ClosingPrice"])

def test_stock_day(fixture_data):
    src=fixture_data("twse_stock_day_2330_202611.json"); rows=parse.parse_stock_day(src,"2330")
    assert len(rows)==21 and rows[0]["trade_date"]==date(2026,11,2) and rows[0]["open"]==Decimal("2310.00") and rows[0]["volume"]==41165068
    bad=src["data"][0].copy(); bad[3:7]=["--"]*4
    assert not parse.parse_stock_day({"data":[bad]},"2330")
    good=src["data"][0].copy(); assert parse.parse_stock_day({"data":[good]},"2330")

def test_valuation(fixture_data):
    d=fixture_data("twse_bwibbu_all.json"); rows=parse.parse_bwibbu(d)
    assert len(rows)==3 and "0050" not in {r["code"] for r in rows}
    d[0]["PEratio"]="-"; assert parse.parse_bwibbu(d)[0]["pe"] is None

def test_flow(fixture_data):
    r=parse.parse_t86(fixture_data("twse_t86_20261127.json"))[0]
    assert (r["foreign_net"],r["trust_net"],r["dealer_net"],r["total_net"])==(11484011,2150000,-2763984,10870027)
    assert r["name"]=="元大台灣50"

def test_flow_includes_foreign_dealers(fixture_data):
    data=fixture_data("twse_t86_20261127.json")
    row=data["data"][0].copy(); row[7]="1000"; data["data"]=[row]
    parsed=parse.parse_t86(data, [row[0]])[0]
    assert parsed["foreign_net"]==int(parse.number(row[4]))+1000
    original=next(x for x in parse.parse_t86(fixture_data("twse_t86_20261127.json")) if x["code"]=="0050")
    assert (original["foreign_net"],original["trust_net"],original["dealer_net"],original["total_net"]) == (11484011,2150000,-2763984,10870027)

def test_tpex_finmind(fixture_data):
    otc=next(r for r in parse.parse_tpex(fixture_data("tpex_daily_close.json")) if r["code"]=="6488")
    assert otc["trade_date"]==date(2026,11,30) and otc["trades"]==12275
    rows=parse.parse_finmind(fixture_data("finmind_2330_202611.json"),"2330")
    assert len(rows)==20 and isinstance(rows[0]["close"],Decimal) and rows[0]["volume"]==41165068

def test_mis(fixture_data):
    d=fixture_data("twse_mis_20261130.json"); d["msgArray"]=[{"c":"2317","z":"227.5","pz":"228.0","y":"220","tlong":"1000"}]
    d["msgArray"][0].update(b="220_",a="230_")
    r=parse.parse_mis(d)["2317"]; assert r["last_price"]==Decimal("227.5") and r["price_source"]=="trade" and r["change_percent"]==Decimal("3.409090909090909090909090909")
    d["msgArray"][0].update(z="-",b="220_",a="230_")
    r=parse.parse_mis(d)["2317"]; assert r["last_price"]==Decimal("225") and r["price_source"]=="mid"
    d["msgArray"][0].update(b="-",a="-")
    assert parse.parse_mis(d)["2317"]["last_price"] is None

def test_mis_price_fallbacks_and_intraday_fixture(fixture_data):
    data=fixture_data("twse_mis_20261201_intraday.json")
    expected={"2330":"2305","2317":"227.5","2454":"4085","0050":"98.3","6488":"609"}
    rows=parse.parse_mis(data)
    assert set(rows)==set(expected)
    for code,price in expected.items():
        assert rows[code]["last_price"]==Decimal(price)
        assert isinstance(rows[code]["change_percent"],Decimal)
        assert rows[code]["price_source"]=="last_trade"
    assert rows["2330"]["change_percent"]==(Decimal("2305")-Decimal("2280"))/Decimal("2280")*100

    traded=parse.parse_mis({"msgArray":[{"c":"2330","z":"11","trade":{"z":"12"},"b":"10_","a":"20_","y":"9"}]})["2330"]
    assert traded["last_price"]==Decimal("11") and traded["price_source"]=="trade"
    mid=parse.parse_mis({"msgArray":[{"c":"2330","z":"-","b":"10_","a":"20_","y":"9"}]})["2330"]
    bid=parse.parse_mis({"msgArray":[{"c":"2330","z":"-","b":"10_","a":"-","y":"9"}]})["2330"]
    ask=parse.parse_mis({"msgArray":[{"c":"2330","z":"-","b":"-","a":"12_","y":"9"}]})["2330"]
    missing=parse.parse_mis({"msgArray":[{"c":"2330","z":"-","y":"9"}]})["2330"]
    assert mid["last_price"]==Decimal("15") and mid["price_source"]=="mid"
    assert mid["change_percent"]==Decimal("66.66666666666666666666666667")
    assert bid["last_price"]==Decimal("10") and bid["price_source"]=="bid"
    assert bid["change_percent"]==Decimal("11.11111111111111111111111111")
    assert ask["last_price"]==Decimal("12") and ask["price_source"]=="ask"
    assert ask["change_percent"]==Decimal("33.33333333333333333333333333")
    assert missing["last_price"] is None and missing["price_source"] is None
    zero_bid=parse.parse_mis({"msgArray":[{"c":"2330","z":"-","b":"0.0000_2300_","a":"2310_"}]})["2330"]
    assert zero_bid["last_price"]==Decimal("2310") and zero_bid["price_source"]=="ask"

def test_mis_after_close_fixture_remains_trade(fixture_data):
    rows=parse.parse_mis(fixture_data("twse_mis_20261130.json"))
    assert rows["2330"]["price_source"]=="trade"
    assert rows["2330"]["last_price"]==Decimal("2280.0000")

def test_nonfinite_and_missing_mis_timestamp():
    assert parse.number("NaN") is None and parse.number("Infinity") is None and parse.number("X0.00") is None
    row=parse.parse_mis({"msgArray":[{"c":"2330","z":"10","y":"9","tlong":""}]})["2330"]
    assert row["timestamp"] is None


def test_taiex_hist_and_fmtqik(fixture_data):
    hist=fixture_data("taiex_mi_5mins_hist_202611.json")
    rows=parse.parse_taiex_hist(hist)
    assert len(rows)==3 and rows[0]==dict(code="TAIEX",trade_date=date(2026,11,2),open=Decimal("45034.53"),high=Decimal("45156.17"),low=Decimal("44399.10"),close=Decimal("44920.14"),source="twse")
    for bad in (fixture_data("taiex_mi_5mins_hist_future.json"),{},None,{"stat":"OK"},dict(hist,stat="FAIL")):
        assert parse.parse_taiex_hist(bad)==[]
    broken=dict(hist,data=[hist["data"][0][:1]+["--"]+hist["data"][0][2:],hist["data"][0][:4],hist["data"][1]])
    assert len(parse.parse_taiex_hist(broken))==1
    turnover=parse.parse_fmtqik(fixture_data("twse_fmtqik_202611.json"))
    assert len(turnover)==3 and turnover[date(2026,11,2)]==dict(volume=10422514115,value=799687507911,trades=4104242)
    for bad in ({"stat":"future"},None,dict(fixture_data("twse_fmtqik_202611.json"),stat="FAIL")):
        assert parse.parse_fmtqik(bad)=={}
    fmt=fixture_data("twse_fmtqik_202611.json"); fmt["data"]=[fmt["data"][0][:1]+["--"]+fmt["data"][0][2:],fmt["data"][0][:3]]
    assert parse.parse_fmtqik(fmt)=={}


def test_taiex_parsers_bad_rows(fixture_data):
    cases = (
        ("taiex_mi_5mins_hist_202611.json", parse.parse_taiex_hist, []),
        ("twse_fmtqik_202611.json", parse.parse_fmtqik, {}),
    )
    for filename, parser, empty in cases:
        fx = fixture_data(filename)
        good = fx["data"]
        row0 = good[0]
        d0 = row0[0]
        clean = parser(fx)
        blank = row0[:1] + ["--"] * (len(row0) - 1)

        assert parser(dict(fx, data=None)) == empty
        for malformed in ("oops", 123):
            with pytest.raises(ValueError, match="not a list"):
                parser(dict(fx, data=malformed))
        assert parser(dict(fx, data=[])) == empty

        for extra in ((["合計"] + row0[1:]), (["--"] + row0[1:]), None, 42,
                      {}, [], ["x"]):
            assert parser(dict(fx, data=good + [extra])) == clean

        for rows in ((["合計"] + row0[1:], None), (["x"], []),
                     (["合計"] + blank[1:],)):
            with pytest.raises(ValueError, match=f"all {len(rows)} rows unreadable"):
                parser(dict(fx, data=list(rows)))

        assert parser(dict(fx, data=[[d0]])) == empty
        assert parser(dict(fx, data=[blank, None])) == empty


def test_tpex_valuation_and_flows(fixture_data):
    valuation=fixture_data("tpex_peratio_analysis_20261204.json")
    flows=fixture_data("tpex_3insti_daily_trading_20261204.json")
    row=parse.parse_tpex_peratio(valuation,["6488"])[0]
    assert row==dict(code="6488",trade_date=date(2026,12,4),pe=Decimal("32.55"),dividend_yield=Decimal("1.33"),pb=Decimal("2.09"))
    assert parse.parse_tpex_peratio(valuation,[])==[]
    raw=next(r for r in flows if r["SecuritiesCompanyCode"]=="6488").copy()
    raw["ForeignDealers-Difference"]="1000"
    raw["ForeignInvestorsInclude MainlandAreaInvestors-Difference"]="-809174"
    raw["Dealers -TotalSell"]="999999"
    row=parse.parse_tpex_3insti([raw],["6488"])[0]
    assert (row["foreign_net"],row["trust_net"],row["dealer_net"],row["total_net"])==(-809174,905,-106151,-915420)
    for key in ("ForeignInvestorsInclude MainlandAreaInvestors-Difference", "SecuritiesInvestmentTrustCompanies-Difference", "Dealers-Difference", "TotalDifference"):
        broken=raw.copy(); del broken[key]
        with pytest.raises(KeyError): parse.parse_tpex_3insti([broken],["6488"])
