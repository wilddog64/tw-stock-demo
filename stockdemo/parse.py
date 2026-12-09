from datetime import date
from decimal import Decimal, InvalidOperation
from .config import tickers


def roc_date(value):
    s = str(value).strip().replace("/", "")
    if len(s) == 8 and s.isdigit():
        return date(int(s[:4]), int(s[4:6]), int(s[6:]))
    if len(s) != 7 or not s.isdigit():
        raise ValueError(f"invalid ROC date: {value}")
    return date(int(s[:3]) + 1911, int(s[3:5]), int(s[5:]))


def number(value):
    if value is None:
        return None
    s = str(value).strip().replace(",", "")
    if not s or s in {"--", "-"} or s.startswith("X"):
        return None
    try:
        value = Decimal(s)
        return value if value.is_finite() else None
    except InvalidOperation:
        return None


def _bar(code, trade_date, op, high, low, close, volume, value, trades, source):
    prices = [number(x) for x in (op, high, low, close)]
    if any(x is None for x in prices):
        return None
    vol, val, ntrades = (number(x) for x in (volume, value, trades))
    return dict(code=str(code).strip(), trade_date=trade_date, open=prices[0], high=prices[1], low=prices[2], close=prices[3], volume=int(vol or 0), value=int(val or 0), trades=int(ntrades or 0), source=source)


def parse_stock_day_all(data, allowed=None):
    allowed = set(allowed or [x[0] for x in tickers()]); rows=[]
    for r in data:
        code=str(r.get("Code", "")).strip()
        if code in allowed:
            b=_bar(code, roc_date(r["Date"]), r.get("OpeningPrice"), r.get("HighestPrice"), r.get("LowestPrice"), r.get("ClosingPrice"), r.get("TradeVolume"), r.get("TradeValue"), r.get("Transaction"), "twse")
            if b: rows.append(b)
    return rows


def parse_stock_day(data, code, allowed=None):
    allowed = set(allowed or [x[0] for x in tickers()]); rows=[]
    if code not in allowed: return rows
    for r in data.get("data", []):
        if len(r) >= 9:
            b=_bar(code, roc_date(r[0]), r[3], r[4], r[5], r[6], r[1], r[2], r[8], "twse")
            if b: rows.append(b)
    return rows


def _dated_rows(data, label):
    raw_rows = data.get("data")
    if raw_rows is None:
        return []
    if not isinstance(raw_rows, list):
        raise ValueError(f"{label} data is not a list")

    rows = []
    unreadable = 0
    for row in raw_rows:
        if not isinstance(row, list) or not row:
            unreadable += 1
            continue
        try:
            trade_date = roc_date(row[0])
        except ValueError:
            unreadable += 1
            continue
        rows.append((row, trade_date))

    if raw_rows and unreadable == len(raw_rows):
        raise ValueError(f"{label}: all {len(raw_rows)} rows unreadable")
    return rows


def parse_taiex_hist(data):
    if not isinstance(data, dict) or data.get("stat") != "OK": return []
    rows=[]
    for r, trade_date in _dated_rows(data, "TAIEX"):
        if len(r) >= 5:
            prices=[number(x) for x in r[1:5]]
            if all(x is not None for x in prices):
                rows.append(dict(code="TAIEX", trade_date=trade_date, open=prices[0], high=prices[1], low=prices[2], close=prices[3], source="twse"))
    return rows


def parse_fmtqik(data):
    if not isinstance(data, dict) or data.get("stat") != "OK": return {}
    out={}
    for r, trade_date in _dated_rows(data, "FMTQIK"):
        if len(r) >= 4:
            vol, val, trades = (number(x) for x in r[1:4])
            if None not in (vol, val, trades):
                out[trade_date]=dict(volume=int(vol), value=int(val), trades=int(trades))
    return out


def parse_bwibbu(data, allowed=None):
    allowed=set(allowed or [x[0] for x in tickers()]); out=[]
    for r in data:
        code=str(r.get("Code", "")).strip()
        if code in allowed: out.append(dict(code=code, trade_date=roc_date(r["Date"]), pe=number(r.get("PEratio")), dividend_yield=number(r.get("DividendYield")), pb=number(r.get("PBratio"))))
    return out


def parse_tpex_peratio(data, allowed=None):
    allowed=set([x[0] for x in tickers()] if allowed is None else allowed); out=[]
    for r in data:
        code=str(r.get("SecuritiesCompanyCode", "")).strip()
        if code in allowed:
            out.append(dict(code=code, trade_date=roc_date(r["Date"]), pe=number(r.get("PriceEarningRatio")), dividend_yield=number(r.get("YieldRatio")), pb=number(r.get("PriceBookRatio"))))
    return out


def parse_tpex_3insti(data, allowed=None):
    allowed=set([x[0] for x in tickers()] if allowed is None else allowed); out=[]
    for r in data:
        code=str(r.get("SecuritiesCompanyCode", "")).strip()
        if code in allowed:
            out.append(dict(code=code, trade_date=roc_date(r["Date"]), foreign_net=int(number(r["ForeignInvestorsInclude MainlandAreaInvestors-Difference"]) or 0), trust_net=int(number(r["SecuritiesInvestmentTrustCompanies-Difference"]) or 0), dealer_net=int(number(r["Dealers-Difference"]) or 0), total_net=int(number(r["TotalDifference"]) or 0)))
    return out


def parse_t86(data, allowed=None):
    allowed=set(allowed or [x[0] for x in tickers()]); out=[]; d=roc_date(data["date"])
    for r in data.get("data", []):
        code=str(r[0]).strip()
        if code in allowed: out.append(dict(code=code, name=str(r[1]).strip(), trade_date=d, foreign_net=int(number(r[4]) or 0) + int(number(r[7]) or 0), trust_net=int(number(r[10]) or 0), dealer_net=int(number(r[11]) or 0), total_net=int(number(r[18]) or 0)))
    return out


def parse_tpex(data, allowed=None):
    allowed=set(allowed or [x[0] for x in tickers()]); out=[]
    for r in data:
        code=str(r.get("SecuritiesCompanyCode", "")).strip()
        if code in allowed:
            b=_bar(code, roc_date(r["Date"]), r.get("Open"), r.get("High"), r.get("Low"), r.get("Close"), r.get("TradingShares"), r.get("TransactionAmount"), r.get("TransactionNumber"), "tpex")
            if b: out.append(b)
    return out


def parse_finmind(data, code, allowed=None):
    allowed=set(allowed or [x[0] for x in tickers()]); out=[]
    if code not in allowed:return out
    for r in data.get("data", []):
        d=date.fromisoformat(r["date"])
        b=_bar(code,d,r.get("open"),r.get("max"),r.get("min"),r.get("close"),r.get("Trading_Volume"),r.get("Trading_money"),r.get("Trading_turnover"),"finmind")
        if b:out.append(b)
    return out


def parse_mis(data, configured=None):
    configured=dict(configured or tickers()); out={}
    for r in data.get("msgArray", []):
        code=str(r.get("c", "")); market=configured.get(code)
        if not market:continue
        z,y=number(r.get("z")),number(r.get("y")); prev=y
        bid_values=str(r.get("b", "")).split("_"); ask_values=str(r.get("a", "")).split("_")
        bid=number(bid_values[0])
        ask=number(ask_values[0])
        trade=r.get("trade")
        trade_z=number(trade.get("z")) if isinstance(trade, dict) else None
        if z is not None:
            last_price,price_source=z,"trade"
        elif trade_z is not None:
            last_price,price_source=trade_z,"last_trade"
        elif bid is not None and bid > 0 and ask is not None and ask > 0:
            last_price,price_source=(bid+ask)/2,"mid"
        elif bid is not None and bid > 0:
            last_price,price_source=bid,"bid"
        elif ask is not None and ask > 0:
            last_price,price_source=ask,"ask"
        else:
            last_price,price_source=None,None
        change=((last_price-y)/y*100) if last_price is not None and y not in (None, Decimal(0)) else None
        tlong=number(r.get("tlong")); timestamp=tlong/1000 if tlong is not None and tlong > 0 else None
        out[code]=dict(code=code, market=market, last_price=last_price, price_source=price_source, prev_close=prev, change_percent=change, timestamp=timestamp)
    return out
