import csv
import datetime
from decimal import Decimal, ROUND_HALF_UP, getcontext
import json
import os
import re
import random
import shutil
import socket
import subprocess
from pathlib import Path

import pytest


getcontext().prec = 28
SIGNAL_NAMES = ["收盤 vs MA5", "MA5 vs MA20", "MA5 方向", "價量配合", "KD(9,3,3)", "RSI (14)"]
MA5_ITEMS = ("訊號", "價格", "均線", "原因", "過去")


def _ma5_round(value):
    return Decimal(value).quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def _ma5_pair(a, b, moving_average=False):
    """Format a pair at a shared precision, independently of every other pair."""
    if _ma5_round(a) == _ma5_round(b) and a != b:
        places = 2
        if moving_average and a.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) == b.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP):
            places = 3
    else:
        places = 0
    def fmt(value):
        if places:
            quantum = Decimal("0.01") if places == 2 else Decimal("0.001")
            return f"{value.quantize(quantum, rounding=ROUND_HALF_UP):,.{places}f}"
        return f"{_ma5_round(value):,}"
    return fmt(a), fmt(b)


def ma5_explanation_reference(rows):
    """Spec-first Decimal reference for the five-line public MA5 explanation."""
    data=[]
    for i, source in enumerate(rows):
        close=Decimal(str(source["close"]))
        window=[Decimal(str(item["close"])) for item in rows[max(0,i-4):i+1]]
        ma5=sum(window,Decimal(0))/Decimal(len(window))
        prev=None if i==0 else data[-1]["ma5"]
        out_index=i-5
        out_close=Decimal(str(rows[out_index]["close"])) if out_index>=0 else None
        out_date=rows[out_index]["trade_date"] if out_index>=0 else None
        price="上" if close>ma5 else "下" if close<ma5 else "平"
        trend=None if prev is None else "升" if ma5>prev else "降" if ma5<prev else "平"
        case=None if i+1<6 else ("偏多" if price=="上" and trend=="升" else "偏空" if price=="下" and trend=="降" else "回檔" if price=="下" and trend=="升" else "反彈" if price=="上" and trend=="降" else "不明")
        data.append({"trade_date":source["trade_date"],"close":close,"ma5":ma5,"ma5_prev":prev,"out_close":out_close,"out_date":out_date,"price":price,"trend":trend,"case":case})
    if not data:
        return [["訊號","資料不足"],*[ [item,"需至少 6 個交易日"] for item in MA5_ITEMS[1:]]]
    current=data[-1]
    if current["case"] is None:
        return [["訊號","資料不足"],*[ [item,"需至少 6 個交易日"] for item in MA5_ITEMS[1:]]]
    label={"回檔":"整理（回檔）","反彈":"整理（反彈）","不明":"整理"}.get(current["case"],current["case"])
    close_price,ma_price=_ma5_pair(current["close"],current["ma5"],moving_average=True)
    if current["price"]=="上":
        price_text=f"收盤 {close_price} 高於均線 {ma_price}，偏強"
    elif current["price"]=="下":
        price_text=f"收盤 {close_price} 低於均線 {ma_price}，偏弱"
    else:
        price_text=f"收盤 {close_price} 等於均線 {ma_price}"
    prev_ma,now_ma=_ma5_pair(current["ma5_prev"],current["ma5"],moving_average=True)
    close_out,out_close=_ma5_pair(current["close"],current["out_close"])
    date=f"{current['out_date'].month}/{current['out_date'].day}"
    direction={"升":"上升","降":"下降","平":"持平"}[current["trend"]]
    relation={"升":"高於","降":"低於","平":"等於"}[current["trend"]]
    ma_text=f"{prev_ma}→{now_ma} {direction}：今收 {close_out} {relation}移出的 {date} 收盤 {out_close}"
    reason={"偏多":"價格在均線上且均線上升","偏空":"價格在均線下且均線下降","回檔":"價格在均線下但均線仍上升，方向不一致","反彈":"價格在均線上但均線仍下降，方向不一致","不明":"價格貼近均線或均線持平，方向不明"}[current["case"]]
    eligible=[row for row in data[:-1] if row["case"] is not None]
    matching=[row for row in eligible if row["case"]==current["case"]]
    up=sum(data[row_index+1]["close"]>row["close"] for row_index,row in enumerate(data[:-1]) if row["case"] is not None and row["case"]==current["case"])
    baseline_pairs=list(zip(data,data[1:]))
    baseline_up=sum(following["close"]>prior["close"] for prior,following in baseline_pairs)
    m=len(matching)
    if m<30:
        past=f"同樣情況 {m} 次，樣本不足（需 30 次）"
    else:
        pct=int((Decimal(100)*Decimal(up)/Decimal(m)).quantize(Decimal("1"),rounding=ROUND_HALF_UP))
        b=len(baseline_pairs)
        baseline=f"{int((Decimal(100)*Decimal(baseline_up)/Decimal(b)).quantize(Decimal('1'),rounding=ROUND_HALF_UP))}%"
        past=f"同樣情況 {m} 次，隔日上漲 {pct}%（全部 {baseline}）"
    return [["訊號",label],["價格",price_text],["均線",ma_text],["原因",reason],["過去",past]]



def ma5_case_series(rows):
    closes=[Decimal(str(row["close"])) for row in rows]
    result=[]
    for i,close in enumerate(closes):
        if i<5:
            result.append(None); continue
        ma=sum(closes[i-4:i+1],Decimal(0))/Decimal(5)
        prev=sum(closes[i-5:i],Decimal(0))/Decimal(5)
        result.append("偏多" if close>ma and ma>prev else "偏空" if close<ma and ma<prev else "回檔" if close<ma and ma>prev else "反彈" if close>ma and ma<prev else "不明")
    return result


def make_ma5_rows(values, start=datetime.date(2026, 1, 1)):
    return [{"trade_date":start+datetime.timedelta(days=i),"close":Decimal(str(value)),"high":Decimal(str(value)),"low":Decimal(str(value)),"value":100000+i} for i,value in enumerate(values)]


def ma5_sample_fixture(target, seed):
    rng=random.Random(seed)
    for _ in range(5000):
        values=[Decimal(rng.randrange(10000,16000))/100 for _ in range(240)]
        for j in range(20,230,17): values[j]=values[j-1]
        cases=ma5_case_series([{"close":v} for v in values])
        if cases[-1]!=target: continue
        counted=[i for i in range(len(values)-1) if i>=5 and cases[i]==target]
        if len(counted)<30: continue
        baseline=[values[i+1]>values[i] for i in range(len(values)-1)]
        after_warmup=[values[i+1]>values[i] for i in range(5,len(values)-1)]
        pct=lambda sequence:int((Decimal(100)*sum(sequence)/len(sequence)).quantize(Decimal("1"),rounding=ROUND_HALF_UP))
        if pct(baseline)==pct(after_warmup): continue
        if not any(values[i]==values[i+1] for i in counted): continue
        return make_ma5_rows(values)
    raise AssertionError(f"could not make deterministic {target} fixture")


def ma5_29_prefix(rows,target):
    for length in range(7,len(rows)):
        prefix=rows[:length]
        cases=ma5_case_series(prefix)
        count=sum(cases[i]==target for i in range(len(prefix)-1) if i>=5)
        if cases[-1]==target and count==29:
            return prefix
    raise AssertionError(f"no {target} prefix with 29 past samples")


def ma5_hand_cases():
    pullback_samples=ma5_sample_fixture("回檔",0)
    rebound_samples=ma5_sample_fixture("反彈",0)
    return [
        ("today",[{"trade_date":day,"close":Decimal(value),"high":Decimal(value),"low":Decimal(value),"value":100000+i} for i,(day,value) in enumerate(zip((datetime.date(2026,11,26),datetime.date(2026,11,27),datetime.date(2026,11,30),datetime.date(2026,12,1),datetime.date(2026,12,2),datetime.date(2026,12,3),datetime.date(2026,12,4)),("39151.81","39308.08","41119.55","41540.04","41252.01","42043.09","40963.46")))]),
        ("rebound",make_ma5_rows([200,0,0,0,0,100],datetime.date(2026,10,1))),
        ("round_close_ma",make_ma5_rows(["1041.86","1093.79","963.60","1061.33","934.21","1027.81","997.01"])),
        ("round_ma_integer_only",make_ma5_rows(["1054.74","1024.39","968.79","930.75","1059.86","909.28","1027.73"])),
        ("round_close_out",make_ma5_rows(["973.30","1085.45","926.78","987.40","1019.56","996.84","1084.95"])),
        ("round_ma_three_decimals",make_ma5_rows(["957.02","954.60","1040.95","981.31","974.42","914.76","954.61"])),
        ("round_price_three_decimals",make_ma5_rows(["99.99","100.00","100.00","100.00","100.01","100.00"])),
        ("round_close_out_only",make_ma5_rows(["999.90","1000.60","1000.60","1000.60","1000.60","1000.40"])),
        ("round_rebound_three_decimals",make_ma5_rows(["105.00","100.00","100.00","100.00","99.99","100.00"])),
        ("round_pullback_two_decimals",make_ma5_rows(["100.00","100.30","100.30","100.30","100.30","100.20"])),
        ("flat_up",make_ma5_rows([200,100,100,100,100,200])),
        ("samples_pullback",pullback_samples),
        ("samples_pullback_29",ma5_29_prefix(pullback_samples,"回檔")),
        ("samples_rebound",rebound_samples),
        ("samples_rebound_29",ma5_29_prefix(rebound_samples,"反彈")),
        ("bear30",ma5_sample_fixture("偏空",0)),
        ("zero rows",[]),
    ]


def scorecard_reference(rows, include_indicators=False):
    """Independent Decimal implementation of the written indicator definitions."""
    D = Decimal
    data = []
    k = d = avg_gain = avg_loss = None
    for index, source in enumerate(rows):
        row = {key: (D(str(value)) if value is not None and key in ("close", "high", "low", "value") else value)
               for key, value in source.items()}
        row["n"] = index + 1
        data.append(row)
        n = index + 1
        row["ma5"] = sum((x["close"] for x in data[max(0, n - 5):n]), D(0)) / D(min(n, 5))
        row["ma20"] = sum((x["close"] for x in data[max(0, n - 20):n]), D(0)) / D(min(n, 20))
        row["ma5_prev"] = data[index - 1]["ma5"] if index else None
        previous = data[index - 1] if index else None
        row["prev_close"] = previous["close"] if previous else None
        prior_values = [x["value"] for x in data[max(0, n - 6):n - 1]]
        row["prev_values_ready"] = len(prior_values) == 5 and all(x is not None for x in prior_values)
        row["avg5"] = sum((x for x in prior_values if x is not None), D(0)) / D(5) if row["prev_values_ready"] else None
        window = data[max(0, n - 9):n]
        lo, hi = min(x["low"] for x in window), max(x["high"] for x in window)
        rsv = D(50) if hi == lo else (row["close"] - lo) / (hi - lo) * D(100)
        if n == 9:
            k = (D(2) * D(50) + rsv) / D(3)
            d = (D(2) * D(50) + k) / D(3)
        elif n > 9:
            k = (D(2) * k + rsv) / D(3)
            d = (D(2) * d + k) / D(3)
        row["k"], row["d"] = (k, d) if n >= 9 else (None, None)
        if n >= 2:
            change = row["close"] - previous["close"]
            row["gain"], row["loss"] = max(change, D(0)), max(-change, D(0))
        if n == 15:
            avg_gain = sum((x["gain"] for x in data[1:15]), D(0)) / D(14)
            avg_loss = sum((x["loss"] for x in data[1:15]), D(0)) / D(14)
        elif n > 15:
            avg_gain = (avg_gain * D(13) + row["gain"]) / D(14)
            avg_loss = (avg_loss * D(13) + row["loss"]) / D(14)
        if n >= 15:
            row["rsi"] = D(100) if avg_loss == 0 and avg_gain > 0 else D(50) if avg_loss == 0 else D(100) - D(100) / (D(1) + avg_gain / avg_loss)
        else:
            row["rsi"] = None
        def direction(ready, positive, negative):
            return "資料不足" if not ready else "偏多" if positive else "偏空" if negative else "中性"
        row["threshold_margins"] = []
        if n >= 5: row["threshold_margins"].append(row["close"] - row["ma5"])
        if n >= 20: row["threshold_margins"].append(row["ma5"] - row["ma20"])
        if n >= 6: row["threshold_margins"].append(row["ma5"] - row["ma5_prev"])
        if n >= 6 and row["value"] is not None and row["prev_values_ready"]:
            row["threshold_margins"].extend([row["close"] - row["prev_close"], row["value"] - row["avg5"]])
        if n >= 9: row["threshold_margins"].extend([row["k"] - row["d"], row["k"] - D(80), row["k"] - D(20)])
        if n >= 15: row["threshold_margins"].extend([row["rsi"] - D(50), row["rsi"] - D(70), row["rsi"] - D(30)])
        row["ma5_case"] = None if n < 6 else ("偏多" if row["close"] > row["ma5"] and row["ma5"] > row["ma5_prev"] else "偏空" if row["close"] < row["ma5"] and row["ma5"] < row["ma5_prev"] else "回檔" if row["close"] < row["ma5"] and row["ma5"] > row["ma5_prev"] else "反彈" if row["close"] > row["ma5"] and row["ma5"] < row["ma5_prev"] else "不明")
        row["readings"] = [
            direction(n >= 5, row["close"] > row["ma5"], row["close"] < row["ma5"]),
            direction(n >= 20, row["ma5"] > row["ma20"], row["ma5"] < row["ma20"]),
            direction(n >= 6, row["ma5_prev"] is not None and row["ma5"] > row["ma5_prev"], row["ma5_prev"] is not None and row["ma5"] < row["ma5_prev"]),
            direction(n >= 6 and row["value"] is not None and row["prev_values_ready"], row["prev_close"] is not None and row["close"] > row["prev_close"] and row["value"] is not None and row["avg5"] is not None and row["value"] > row["avg5"], row["prev_close"] is not None and row["close"] < row["prev_close"] and row["value"] is not None and row["avg5"] is not None and row["value"] > row["avg5"]),
            direction(n >= 9, row["k"] is not None and row["k"] > row["d"] and row["k"] < D(80), row["k"] is not None and row["k"] < row["d"] and row["k"] > D(20)),
            direction(n >= 15, row["rsi"] is not None and D(50) < row["rsi"] <= D(70), row["rsi"] is not None and D(30) <= row["rsi"] < D(50)),
        ]
    def rate(hits, count):
        return f"{(D(100) * hits / count).quantize(D('1'), rounding=ROUND_HALF_UP)}% (n={count})" if count >= 30 else f"樣本不足 (n={count})"
    pairs = data[:-1]
    up = sum(x["close"] < y["close"] for x, y in zip(data, data[1:]))
    down = sum(x["close"] > y["close"] for x, y in zip(data, data[1:]))
    total = len(pairs)
    baseline_bull = f"{rate(up, total)}" if total >= 30 else f"樣本不足 (n={total})"
    baseline_bear = f"{rate(down, total)}" if total >= 30 else f"樣本不足 (n={total})"
    latest = data[-1]["readings"] if data else ["資料不足"] * 6
    bull_today = latest.count("偏多"); bear_today = latest.count("偏空"); neutral_today = latest.count("中性")
    result = [["合計", f"{bull_today} 多 / {bear_today} 空 / {neutral_today} 中性", baseline_bull, baseline_bear]]
    counts = []
    for i, name in enumerate(SIGNAL_NAMES):
        bulls = [x for x in pairs if x["readings"][i] == "偏多"]
        bears = [x for x in pairs if x["readings"][i] == "偏空"]
        bull_hits = sum(x["close"] < data[x["n"]]["close"] for x in bulls)
        bear_hits = sum(x["close"] > data[x["n"]]["close"] for x in bears)
        counts.append((len(bulls), bull_hits, len(bears), bear_hits))
        reading = latest[i] if data else "資料不足"
        result.append([name, reading, rate(bull_hits, len(bulls)), rate(bear_hits, len(bears))])
    for case, label in (("回檔", "整理（回檔）"), ("反彈", "整理（反彈）")):
        sample = [x for x in pairs if x["n"] >= 6 and x["ma5_case"] == case]
        up_hits = sum(x["close"] < data[x["n"]]["close"] for x in sample)
        down_hits = sum(x["close"] > data[x["n"]]["close"] for x in sample)
        today_case = data[-1]["ma5_case"] if data else None
        reading = "今日" if today_case == case else "—"
        result.append([label, reading, f"{(D(100)*up_hits/len(sample)).quantize(D('1'), rounding=ROUND_HALF_UP)}% (n={len(sample)})" if len(sample)>=30 else f"樣本不足 (n={len(sample)})", f"{(D(100)*down_hits/len(sample)).quantize(D('1'), rounding=ROUND_HALF_UP)}% (n={len(sample)})" if len(sample)>=30 else f"樣本不足 (n={len(sample)})"])
    output = (result, counts, [(row["n"], abs(value)) for row in data for value in row["threshold_margins"]])
    if include_indicators:
        return (*output, [(row["k"], row["d"], row["rsi"]) for row in data])
    return output



def test_ma5_pair_uses_half_up_rounding():
    from decimal import localcontext, ROUND_DOWN
    with localcontext() as context:
        context.rounding = ROUND_DOWN
        assert _ma5_pair(Decimal("1.005"), Decimal("1.015")) == ("1.01", "1.02")
        assert _ma5_pair(Decimal("1.0005"), Decimal("1.0015"), moving_average=True) == ("1.001", "1.002")


def test_ma5_explanation_reference_hand_case_literals_and_properties():
    expected={
      "today":[["訊號","整理（回檔）"],["價格","收盤 40,963 低於均線 41,384，偏弱"],["均線","41,053→41,384 上升：今收 40,963 高於移出的 11/27 收盤 39,308"],["原因","價格在均線下但均線仍上升，方向不一致"],["過去","同樣情況 0 次，樣本不足（需 30 次）"]],
      "rebound":[["訊號","整理（反彈）"],["價格","收盤 100 高於均線 20，偏強"],["均線","40→20 下降：今收 100 低於移出的 10/1 收盤 200"],["原因","價格在均線上但均線仍下降，方向不一致"],["過去","同樣情況 0 次，樣本不足（需 30 次）"]],
      "round_close_ma":[["訊號","整理（反彈）"],["價格","收盤 997.01 高於均線 996.79，偏強"],["均線","1,016→997 下降：今收 997 低於移出的 1/2 收盤 1,094"],["原因","價格在均線上但均線仍下降，方向不一致"],["過去","同樣情況 1 次，樣本不足（需 30 次）"]],
      "round_ma_integer_only":[["訊號","偏多"],["價格","收盤 1,028 高於均線 979，偏強"],["均線","978.61→979.28 上升：今收 1,028 高於移出的 1/2 收盤 1,024"],["原因","價格在均線上且均線上升"],["過去","同樣情況 0 次，樣本不足（需 30 次）"]],
      "round_close_out":[["訊號","整理（反彈）"],["價格","收盤 1,085 高於均線 1,003，偏強"],["均線","1,003.21→1,003.11 下降：今收 1,084.95 低於移出的 1/2 收盤 1,085.45"],["原因","價格在均線上但均線仍下降，方向不一致"],["過去","同樣情況 0 次，樣本不足（需 30 次）"]],
      "round_ma_three_decimals":[["訊號","整理（回檔）"],["價格","收盤 955 低於均線 973，偏弱"],["均線","973.208→973.210 上升：今收 954.61 高於移出的 1/2 收盤 954.60"],["原因","價格在均線下但均線仍上升，方向不一致"],["過去","同樣情況 0 次，樣本不足（需 30 次）"]],
      "round_close_out_only":[["訊號","整理（回檔）"],["價格","收盤 1,000 低於均線 1,001，偏弱"],["均線","1,000→1,001 上升：今收 1,000.40 高於移出的 1/1 收盤 999.90"],["原因","價格在均線下但均線仍上升，方向不一致"],["過去","同樣情況 0 次，樣本不足（需 30 次）"]],
      "round_rebound_three_decimals":[["訊號","整理（反彈）"],["價格","收盤 100.000 高於均線 99.998，偏強"],["均線","101→100 下降：今收 100 低於移出的 1/1 收盤 105"],["原因","價格在均線上但均線仍下降，方向不一致"],["過去","同樣情況 0 次，樣本不足（需 30 次）"]],
      "round_pullback_two_decimals":[["訊號","整理（回檔）"],["價格","收盤 100.20 低於均線 100.28，偏弱"],["均線","100.24→100.28 上升：今收 100.20 高於移出的 1/1 收盤 100.00"],["原因","價格在均線下但均線仍上升，方向不一致"],["過去","同樣情況 0 次，樣本不足（需 30 次）"]],
      "round_price_three_decimals":[["訊號","整理（回檔）"],["價格","收盤 100.000 低於均線 100.002，偏弱"],["均線","100.000→100.002 上升：今收 100.00 高於移出的 1/1 收盤 99.99"],["原因","價格在均線下但均線仍上升，方向不一致"],["過去","同樣情況 0 次，樣本不足（需 30 次）"]],
      "flat_up":[["訊號","整理"],["價格","收盤 200 高於均線 120，偏強"],["均線","120→120 持平：今收 200 等於移出的 1/1 收盤 200"],["原因","價格貼近均線或均線持平，方向不明"],["過去","同樣情況 0 次，樣本不足（需 30 次）"]],
      "zero rows":[["訊號","資料不足"],["價格","需至少 6 個交易日"],["均線","需至少 6 個交易日"],["原因","需至少 6 個交易日"],["過去","需至少 6 個交易日"]],
    }
    cases=dict(ma5_hand_cases())
    for name,literal in expected.items():
        assert ma5_explanation_reference(cases[name])==literal
    def latest_pair_values(rows):
        closes=[Decimal(str(row["close"])) for row in rows]
        ma=sum(closes[-5:],Decimal(0))/Decimal(5)
        prev=sum(closes[-6:-1],Decimal(0))/Decimal(5)
        return closes[-1],ma,prev,closes[-6]
    c,ma,prev,out=latest_pair_values(cases["round_close_ma"])
    assert c!=ma and _ma5_round(c)==_ma5_round(ma)
    c,ma,prev,out=latest_pair_values(cases["round_ma_integer_only"])
    assert prev!=ma and _ma5_round(prev)==_ma5_round(ma) and _ma5_round(c)!=_ma5_round(out)
    c,ma,prev,out=latest_pair_values(cases["round_close_out"])
    assert c!=out and _ma5_round(c)==_ma5_round(out)
    c,ma,prev,out=latest_pair_values(cases["round_close_out_only"])
    assert c!=out and _ma5_round(c)==_ma5_round(out)
    assert prev!=ma and _ma5_round(ma)!=_ma5_round(prev)
    c,ma,prev,out=latest_pair_values(cases["round_rebound_three_decimals"])
    assert ma.quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)==c.quantize(Decimal("0.01"),rounding=ROUND_HALF_UP) and _ma5_round(ma)==_ma5_round(c)
    assert c > ma and _ma5_round(c) != _ma5_round(out)
    assert _ma5_round(prev)!=_ma5_round(ma)
    c,ma,prev,out=latest_pair_values(cases["round_pullback_two_decimals"])
    assert c < ma and _ma5_round(c)==_ma5_round(ma) and c.quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)!=ma.quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
    assert _ma5_round(prev)==_ma5_round(ma) and prev.quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)!=ma.quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
    assert _ma5_round(c)==_ma5_round(out) and c.quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)!=out.quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
    c,ma,prev,out=latest_pair_values(cases["round_ma_three_decimals"])
    assert abs(ma-prev)==Decimal("0.002") and ma.quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)==prev.quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
    c,ma,_,_=latest_pair_values(cases["round_price_three_decimals"])
    assert ma==c+Decimal("0.002") and _ma5_round(ma)==_ma5_round(c) and ma.quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)==c.quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
    for name,target,past in (
        ("samples_pullback","回檔","同樣情況 32 次，隔日上漲 69%（全部 49%）"),
        ("samples_rebound","反彈","同樣情況 33 次，隔日上漲 42%（全部 48%）"),
        ("bear30","偏空","同樣情況 92 次，隔日上漲 74%（全部 48%）"),
    ):
        rows=cases[name]
        output=ma5_explanation_reference(rows)
        assert output[0][1]==("整理（回檔）" if target=="回檔" else "整理（反彈）" if target=="反彈" else "偏空")
        assert output[4][1]==past
        if target in ("回檔","反彈"):
            scorecard=scorecard_reference(rows)[0]
            expected_rows = ( [["合計","2 多 / 4 空 / 0 中性","49% (n=239)","46% (n=239)"], ["整理（回檔）","今日","69% (n=32)","19% (n=32)"], ["整理（反彈）","—","27% (n=33)","70% (n=33)"]] if name=="samples_pullback" else [["合計","5 多 / 1 空 / 0 中性","48% (n=239)","47% (n=239)"], ["整理（回檔）","—","62% (n=34)","32% (n=34)"], ["整理（反彈）","今日","42% (n=33)","55% (n=33)"]])
            assert [scorecard[i] for i in (0,7,8)] == expected_rows
            matching_row=next(row for row in scorecard if row[0]==("整理（回檔）" if target=="回檔" else "整理（反彈）"))
            m=past.split(" 次",1)[0].split()[-1]
            rate=past.split("隔日上漲 ",1)[1].split("（",1)[0]
            assert matching_row[2]==f"{rate} (n={m})"
        case_series=ma5_case_series(rows)
        assert any(rows[i]["close"]==rows[i+1]["close"] for i in range(len(rows)-1) if case_series[i]==target)
        full_count=sum(case_series[i]==target for i in range(len(rows)-1) if i>=5)
        prefix_found=False
        for length in range(7,len(rows)):
            prefix=rows[:length]
            prefix_cases=ma5_case_series(prefix)
            count=sum(prefix_cases[i]==target for i in range(len(prefix)-1) if i>=5)
            if prefix_cases[-1]==target and count==29:
                assert "樣本不足（需 30 次）" in ma5_explanation_reference(prefix)[4][1]
                prefix_found=True
                break
        assert full_count>=30 and prefix_found
        all_up=sum(rows[i+1]["close"]>rows[i]["close"] for i in range(len(rows)-1))
        eligible_up=sum(rows[i+1]["close"]>rows[i]["close"] for i in range(5,len(rows)-1))
        rounded=lambda numerator,denominator:int((Decimal(100)*numerator/denominator).quantize(Decimal("1"),rounding=ROUND_HALF_UP))
        assert rounded(all_up,len(rows)-1)!=rounded(eligible_up,len(rows)-6)
    for name in ("samples_pullback_29","samples_rebound_29"):
        prefix=dict(ma5_hand_cases())[name]
        output=ma5_explanation_reference(prefix)
        assert "同樣情況 29 次，樣本不足（需 30 次）"==output[4][1]
        scorecard=scorecard_reference(prefix)[0]
        label="整理（回檔）" if name.endswith("pullback_29") else "整理（反彈）"
        assert next(row for row in scorecard if row[0]==label)[2:]==["樣本不足 (n=29)","樣本不足 (n=29)"]


def scorecard_fixture(jitter_seed=102):
    rows = []
    close = Decimal("1000.00")
    changes = [Decimal("0.60") if (i // 10) % 2 == 0 else Decimal("-0.60") for i in range(200)]
    for i in range(220):
        close += changes[i] if i < 200 else Decimal("0")
        c = close.quantize(Decimal("0.01"))
        rows.append({"trade_date": datetime.date(2020, 1, 1) + datetime.timedelta(days=i), "close": c,
                     "high": (c + Decimal("1.37") + Decimal(i % 3) / 10).quantize(Decimal("0.01")),
                     "low": (c - Decimal("1.13") - Decimal(i % 4) / 10).quantize(Decimal("0.01")),
                     "value": 100000 + (i * 7919) % 70000})
    # An irregular rising tail keeps all newest readings directional without forcing RSI to 100.
    tail = ["0.21", "0.43", "0.57", "0.32", "-0.61", "0.46", "0.53", "0.24", "-0.52", "0.67",
            "0.38", "0.44", "-0.73", "0.56", "0.31", "0.42", "-0.54", "0.63", "0.47", "0.34"]
    for i in range(200, 220):
        c = rows[i - 1]["close"] + Decimal(tail[i - 200])
        rows[i]["close"] = c.quantize(Decimal("0.01"))
        rows[i]["high"] = (rows[i]["close"] + Decimal("1.50")).quantize(Decimal("0.01"))
        rows[i]["low"] = (rows[i]["close"] - Decimal("1.20")).quantize(Decimal("0.01"))
        rows[i]["value"] = 300000 + i * 100
    jitter = random.Random(jitter_seed)
    for i in range(5, 200):
        rows[i]["close"] += Decimal(jitter.randrange(-100, 101)) / Decimal(100)
        rows[i]["high"] = max(rows[i]["high"], rows[i]["close"] + Decimal("1.57"))
        rows[i]["low"] = min(rows[i]["low"], rows[i]["close"] - Decimal("1.63"))
    return rows


def scorecard_case_rows(kind):
    if kind == "flat":
        rows = [{"trade_date": datetime.date(2021, 1, 1) + datetime.timedelta(days=i), "close": Decimal(100 + i),
                 "high": Decimal(102 + i), "low": Decimal(99 + i), "value": 100000 + i} for i in range(15)]
        for i in range(9):
            rows.append({"trade_date": datetime.date(2021, 1, 16) + datetime.timedelta(days=i), "close": Decimal(114),
                         "high": Decimal(114), "low": Decimal(114), "value": 120000 + i})
        return rows
    if kind in ("rising", "rising31"):
        count = 31 if kind == "rising31" else 30
        return [{"trade_date": datetime.date(2022, 1, 1) + datetime.timedelta(days=i), "close": Decimal(100 + i),
                 "high": Decimal(102 + i), "low": Decimal(99 + i), "value": 100000 + i} for i in range(count)]
    if kind == "all_flat":
        return [{"trade_date": datetime.date(2023, 1, 1) + datetime.timedelta(days=i), "close": Decimal(100),
                 "high": Decimal(100), "low": Decimal(100), "value": 100000 + i} for i in range(20)]
    if kind == "decline":
        return [{"trade_date": datetime.date(2024, 1, 1) + datetime.timedelta(days=i), "close": Decimal(199 - i),
                 "high": Decimal(200 - i), "low": Decimal(198 - i), "value": 100000 + i} for i in range(30)]
    rows = scorecard_fixture()
    if kind == "latest_value_null":
        rows[-1]["value"] = None
    elif kind == "lagged_value_null":
        rows[-8]["value"] = None
    elif kind == "plateau":
        rows = scorecard_fixture()
        c99 = rows[99]["close"]
        for i in range(100, 110):
            delta = c99 - rows[i]["close"]
            rows[i]["close"] = c99
            rows[i]["high"] += delta
            rows[i]["low"] += delta
    return rows


def test_scorecard_decimal_reference_fixture_properties():
    rows = scorecard_fixture()
    expected, counts, margins = scorecard_reference(rows)
    assert len(rows) == 220 and all(row["close"].as_tuple().exponent == -2 and row["high"].as_tuple().exponent == -2 and row["low"].as_tuple().exponent == -2 for row in rows)
    assert all(bull_n >= 30 and bear_n >= 30 for bull_n, _, bear_n, _ in counts)
    assert all(row[1] not in ("中性", "資料不足") for row in expected[1:])
    assert any((Decimal(hits) * 100 / Decimal(n)) % 1 == Decimal("0.5")
               for bull_n, hits, bear_n, bear_hits in counts
               for n, hits in ((bull_n, hits), (bear_n, bear_hits)) if n >= 30)
    assert all(margin >= Decimal("0.000001") for _, margin in margins)
    assert len(expected) == 9 and all(len(row) == 4 for row in expected)


def test_scorecard_reference_hand_case_literals():
    zero, *_ = scorecard_reference([])
    assert zero == [["合計", "0 多 / 0 空 / 0 中性", "樣本不足 (n=0)", "樣本不足 (n=0)"]] + [[name, "資料不足", "樣本不足 (n=0)", "樣本不足 (n=0)"] for name in SIGNAL_NAMES] + [[name, "—", "樣本不足 (n=0)", "樣本不足 (n=0)"] for name in ("整理（回檔）", "整理（反彈）")]
    four, *_ = scorecard_reference(scorecard_fixture()[:4])
    assert four[0] == ["合計", "0 多 / 0 空 / 0 中性", "樣本不足 (n=3)", "樣本不足 (n=3)"]
    assert all(row[1:] == ["資料不足", "樣本不足 (n=0)", "樣本不足 (n=0)"] for row in four[1:7])
    assert all(row[1:] == ["—", "樣本不足 (n=0)", "樣本不足 (n=0)"] for row in four[7:])
    eight, *_ = scorecard_reference(scorecard_fixture()[:8])
    assert [row[1] for row in eight[1:]] == ["偏多", "資料不足", "偏多", "偏多", "資料不足", "資料不足", "—", "—"]
    boundary = None
    for n in range(5, 221):
        output, counts, _ = scorecard_reference(scorecard_fixture()[:n])
        if counts[0][0] == 29 and n < 220:
            following, next_counts, _ = scorecard_reference(scorecard_fixture()[:n + 1])
            if next_counts[0][0] == 30:
                boundary = (output[1][2], following[1][2])
                break
    assert boundary == ("樣本不足 (n=29)", "63% (n=30)")
    flat, *_ = scorecard_reference(scorecard_case_rows("flat"))
    assert all(row["high"] == row["low"] == row["close"] for row in scorecard_case_rows("flat")[-9:])
    assert flat[5][1] == "偏空"
    rising, *_ = scorecard_reference(scorecard_case_rows("rising"))
    rising_closes = [row["close"] for row in scorecard_case_rows("rising")]
    gains = [max(b - a, Decimal(0)) for a, b in zip(rising_closes, rising_closes[1:])]
    losses = [max(a - b, Decimal(0)) for a, b in zip(rising_closes, rising_closes[1:])]
    avg_gain, avg_loss = sum(gains[:14]) / Decimal(14), sum(losses[:14]) / Decimal(14)
    rsi = Decimal(100) if avg_loss == 0 and avg_gain > 0 else Decimal(50) if avg_loss == 0 else Decimal(100) - Decimal(100) / (Decimal(1) + avg_gain / avg_loss)
    assert rsi == Decimal(100)
    assert rising[6][1] == "中性"
    assert scorecard_case_rows("latest_value_null")[-1]["value"] is None
    lagged = scorecard_case_rows("lagged_value_null")
    lagged_out, *_ = scorecard_reference(lagged)
    for i in range(len(lagged) - 8, len(lagged) - 2):
        prefix, *_ = scorecard_reference(lagged[:i + 1])
        assert prefix[4][1] == "資料不足"
    assert lagged_out[4][1] == "偏多"


def replace_scorecard_rows(psql_args, cwd, rows):
    subprocess.run([*psql_args, "-c", "DELETE FROM index_bar WHERE code = 'TAIEX'"], cwd=cwd, check=True, capture_output=True, text=True)
    if not rows:
        return
    values = []
    for row in rows:
        day = row["trade_date"].isoformat() if isinstance(row["trade_date"], datetime.date) else str(row["trade_date"])
        close = Decimal(str(row["close"])).quantize(Decimal("0.01"))
        high = Decimal(str(row["high"])).quantize(Decimal("0.01"))
        low = Decimal(str(row["low"])).quantize(Decimal("0.01"))
        turnover = "NULL" if row["value"] is None else str(row["value"])
        values.append(f"('TAIEX','{day}',{close},{high},{low},{close},NULL,{turnover},NULL,'test')")
    statement = "INSERT INTO index_bar (code,trade_date,open,high,low,close,volume,value,trades,source) VALUES " + ",".join(values)
    subprocess.run([*psql_args, "-c", statement], cwd=cwd, check=True, capture_output=True, text=True)


def test_sql_upserts_are_idempotent(tmp_path):
    psql, pg_ctl, initdb = (shutil.which(name) for name in ("psql", "pg_ctl", "initdb"))
    if not all((psql, pg_ctl, initdb)):
        if __import__("os").environ.get("REQUIRE_PSQL") == "1":
            pytest.fail("REQUIRE_PSQL=1 but psql/pg_ctl/initdb not installed")
        pytest.skip("psql/pg_ctl/initdb not installed")

    datadir=tmp_path/"data"
    sockdir=tmp_path/"socket"
    sockdir.mkdir()
    log=tmp_path/"postgres.log"
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port=probe.getsockname()[1]
    subprocess.run([initdb, "-D", str(datadir), "-A", "trust", "-U", "postgres"], check=True, capture_output=True, text=True)
    started=False
    try:
        subprocess.run([pg_ctl, "-D", str(datadir), "-l", str(log), "-o", f"-F -p {port} -k {sockdir} -h ''", "-w", "start"], check=True, capture_output=True, text=True)
        started=True
        rows={
            "bars.csv": (["code","trade_date","open","high","low","close","volume","value","trades","source"], [["2330","2026-11-27","100","110","95","105","1000","100000","50","twse"],["2317","2026-11-27","200","210","195","205","2000","400000","60","twse"]]),
            "valuation.csv": (["code","trade_date","pe","dividend_yield","pb"], [["2330","2026-11-27","","2.5","1.2"],["2317","2026-11-27","15.2","3.1","1.8"]]),
            "flows.csv": (["code","trade_date","foreign_net","trust_net","dealer_net","total_net"], [["2330","2026-11-27","100","20","-5","115"],["2317","2026-11-27","200","30","-10","220"]]),
            "tickers.csv": (["code","name","market"], [["2330","TSMC","tse"],["2317","Hon Hai","tse"]]),
            "index.csv": (["code","trade_date","open","high","low","close","volume","value","trades","source"], [["TAIEX","2026-11-26","40000","40100","39900","40050","100","1000000000","10","twse"],["TAIEX","2026-11-27","40050","40200","40000","40100","200","2000000000","20","twse"]]),
        }
        for filename,(header,values) in rows.items():
            with (tmp_path/filename).open("w",newline="",encoding="utf-8") as f:
                w=csv.writer(f); w.writerow(header); w.writerows(values)
        root=Path(__file__).resolve().parents[1]
        sql=["-v","ON_ERROR_STOP=1","-h",str(sockdir),"-p",str(port),"-U","postgres"]
        command=[psql,*sql,"-f",str(root/"sql/schema.sql"),"-f",str(root/"sql/load.sql")]
        role_env={**__import__("os").environ,"GRAFANA_RO_PASSWORD":"test-reader-secret"}
        subprocess.run([psql,*sql,"-f",str(root/"sql/schema.sql")],cwd=tmp_path,check=True,capture_output=True,text=True)
        roles=[psql,*sql,"-f",str(root/"sql/roles.sql")]
        subprocess.run(roles,cwd=tmp_path,env=role_env,check=True,capture_output=True,text=True)
        subprocess.run(roles,cwd=tmp_path,env=role_env,check=True,capture_output=True,text=True)
        for _ in range(2):
            subprocess.run(command,cwd=tmp_path,check=True,capture_output=True,text=True)
            result=subprocess.check_output([psql,*sql,"-At","-c","SELECT (SELECT count(*) FROM daily_bar)||','||(SELECT count(*) FROM valuation)||','||(SELECT count(*) FROM inst_flow)||','||(SELECT count(*) FROM ticker)||','||(SELECT count(*) FROM index_bar)"],cwd=tmp_path,text=True)
            counts=tuple(map(int,result.strip().split(",")))
            if _==0: first=counts
            else: assert counts==first
        assert first==(2,2,2,2,2)
        with (tmp_path/"index.csv").open("w",newline="",encoding="utf-8") as f:
            w=csv.writer(f); w.writerow(["code","trade_date","open","high","low","close","volume","value","trades","source"]); w.writerow(["TAIEX","2026-11-27","40050","40200","40000","40150","","","","twse"])
        subprocess.run(command,cwd=tmp_path,check=True,capture_output=True,text=True)
        index_result=subprocess.check_output([psql,*sql,"-At","-F",",","-c","SELECT (SELECT count(*) FROM index_bar),close,volume,value,trades FROM index_bar WHERE trade_date='2026-11-27'"],cwd=tmp_path,text=True).strip()
        assert index_result=="2,40150,200,2000000000,20"
        # A backfill contains names equal to codes and must preserve daily names.
        with (tmp_path/"tickers.csv").open("w",newline="",encoding="utf-8") as f:
            w=csv.writer(f); w.writerow(["code","name","market"]); w.writerows([["2330","2330","tse"],["2317","2317","tse"]])
        subprocess.run(command,cwd=tmp_path,check=True,capture_output=True,text=True)
        names=subprocess.check_output([psql,*sql,"-At","-c","SELECT code||':'||name FROM ticker ORDER BY code"],cwd=tmp_path,text=True).strip().splitlines()
        assert names==["2317:Hon Hai","2330:TSMC"]
        ro=[psql,"-h",str(sockdir),"-p",str(port),"-U","grafana_ro","-d","postgres"]
        reads=subprocess.run([*ro,"-At","-c","SELECT (SELECT count(*) FROM daily_bar)||','||(SELECT count(*) FROM valuation)||','||(SELECT count(*) FROM inst_flow)||','||(SELECT count(*) FROM ticker)||','||(SELECT count(*) FROM index_bar)"],cwd=tmp_path,capture_output=True,text=True,check=True)
        assert reads.stdout.strip()=="2,2,2,2,2"
        def denied(sql_text):
            result=subprocess.run([*ro,"-c",sql_text],cwd=tmp_path,env={**role_env,"PGOPTIONS":"-c default_transaction_read_only=off"},capture_output=True,text=True)
            assert result.returncode != 0 and "permission denied" in result.stderr
        denied("INSERT INTO daily_bar VALUES ('9999','2026-11-27',1,1,1,1,1,1,1,'twse')")
        denied("CREATE TABLE public.nope (id int)")
        denied("CREATE TEMP TABLE nope (id int)")
        subprocess.run([psql,*sql,"-c","CREATE TABLE public.created_later(id int)"],check=True,capture_output=True,text=True)
        subprocess.run([*ro,"-c","SELECT * FROM created_later"],check=True,capture_output=True,text=True)
        denied("INSERT INTO created_later VALUES (1)")
        ro_default=subprocess.check_output([*ro,"-At","-c","SHOW transaction_read_only"],text=True).strip()
        assert ro_default=="on"
        attrs=subprocess.check_output([psql,*sql,"-At","-c","SELECT a.rolconnlimit||'|'||r.rolconfig::text||'|'||a.rolpassword FROM pg_authid a JOIN pg_roles r USING (rolname) WHERE a.rolname='grafana_ro'"],text=True).strip()
        assert attrs.startswith("5|") and "statement_timeout=30s" in attrs and "default_transaction_read_only=on" in attrs and "SCRAM-SHA-256$" in attrs
        subprocess.run([psql,*sql,"-c","INSERT INTO daily_bar VALUES ('8888','2026-11-27',1,1,1,1,1,1,1,'twse')"],check=True,capture_output=True,text=True)
    finally:
        if started:
            subprocess.run([pg_ctl,"-D",str(datadir),"-m","immediate","-w","stop"],check=True,capture_output=True,text=True)


def test_cronjob_load_without_optional_reader_password(tmp_path):
    import os

    psql, pg_ctl, initdb = (shutil.which(name) for name in ("psql", "pg_ctl", "initdb"))
    if not all((psql, pg_ctl, initdb)):
        if os.environ.get("REQUIRE_PSQL") == "1":
            pytest.fail("REQUIRE_PSQL=1 but psql/pg_ctl/initdb not installed")
        pytest.skip("psql/pg_ctl/initdb not installed")
    if os.environ.get("REQUIRE_PSQL") == "1":
        import yaml
    else:
        yaml = pytest.importorskip("yaml")
    root=Path(__file__).resolve().parents[1]
    cron=yaml.safe_load_all((root/"deploy/jobs.yaml").read_text())
    cron_doc=next(d for d in cron if d["kind"]=="CronJob")
    command=cron_doc["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["command"][2]
    datadir=tmp_path/"data"; sockdir=tmp_path/"socket"; sockdir.mkdir(); log=tmp_path/"postgres.log"
    with socket.socket() as probe:
        probe.bind(("127.0.0.1",0)); port=probe.getsockname()[1]
    subprocess.run([initdb,"-D",str(datadir),"-A","trust","-U","stockdemo"],check=True,capture_output=True,text=True)
    started=False
    try:
        subprocess.run([pg_ctl,"-D",str(datadir),"-l",str(log),"-o",f"-F -p {port} -k {sockdir} -h ''","-w","start"],check=True,capture_output=True,text=True); started=True
        subprocess.run([psql,"-h",str(sockdir),"-p",str(port),"-U","stockdemo","-d","postgres","-c","CREATE DATABASE stockdemo"],check=True,capture_output=True,text=True)
        rows={"bars.csv":(["code","trade_date","open","high","low","close","volume","value","trades","source"],[["2330","2026-11-27","100","110","95","105","1000","100000","50","twse"]]),"valuation.csv":(["code","trade_date","pe","dividend_yield","pb"],[]),"flows.csv":(["code","trade_date","foreign_net","trust_net","dealer_net","total_net"],[]),"tickers.csv":(["code","name","market"],[["2330","TSMC","tse"]]),"index.csv":(["code","trade_date","open","high","low","close","volume","value","trades","source"],[])}
        for filename,(header,values) in rows.items():
            with (tmp_path/filename).open("w",newline="",encoding="utf-8") as f:
                writer=csv.writer(f); writer.writerow(header); writer.writerows(values)
        rewritten=command.replace("-h stock-demo-pg","-h "+str(sockdir)+" -p "+str(port)).replace("/app/schema.sql",str(root/"sql/schema.sql")).replace("/app/roles.sql",str(root/"sql/roles.sql")).replace("/app/load.sql",str(root/"sql/load.sql")).replace("cd /work", "cd "+str(tmp_path))
        env={k:v for k,v in os.environ.items() if k!="GRAFANA_RO_PASSWORD"}
        subprocess.run(["sh","-c",rewritten],cwd=tmp_path,env=env,check=True,capture_output=True,text=True)
        count=subprocess.check_output([psql,"-h",str(sockdir),"-p",str(port),"-U","stockdemo","-d","stockdemo","-At","-c","SELECT count(*) FROM daily_bar"],text=True).strip()
        assert count=="1"
        exists=subprocess.check_output([psql,"-h",str(sockdir),"-p",str(port),"-U","stockdemo","-d","stockdemo","-At","-c","SELECT count(*) FROM pg_roles WHERE rolname='grafana_ro'"],text=True).strip()
        assert exists=="0"
        subprocess.run(["sh","-c",rewritten],cwd=tmp_path,env={**env,"GRAFANA_RO_PASSWORD":"test-reader-secret"},check=True,capture_output=True,text=True)
        exists=subprocess.check_output([psql,"-h",str(sockdir),"-p",str(port),"-U","stockdemo","-d","stockdemo","-At","-c","SELECT count(*) FROM pg_roles WHERE rolname='grafana_ro'"],text=True).strip()
        assert exists=="1"
    finally:
        if started: subprocess.run([pg_ctl,"-D",str(datadir),"-m","immediate","-w","stop"],check=True,capture_output=True,text=True)


def test_dashboard_sql_against_postgres(tmp_path):
    from decimal import Decimal

    psql, pg_ctl, initdb = (shutil.which(name) for name in ("psql", "pg_ctl", "initdb"))
    if not all((psql, pg_ctl, initdb)):
        if os.environ.get("REQUIRE_PSQL") == "1":
            pytest.fail("REQUIRE_PSQL=1 but psql/pg_ctl/initdb not installed")
        pytest.skip("psql/pg_ctl/initdb not installed")

    root = Path(__file__).resolve().parents[1]
    dashboard = json.loads((root / "dashboards/tw-stock-demo.json").read_text(encoding="utf-8"))
    panels = dashboard["panels"]
    sql_queries = {
        "kline": next(p for p in panels if p.get("id") == 1)["targets"][0]["rawSql"],
        "taiex": next(p for p in panels if p.get("id") == 8)["targets"][0]["rawSql"],
        "taiex_turnover": next(p for p in panels if p.get("id") == 9)["targets"][0]["rawSql"],
        "volume": next(p for p in panels if p.get("id") == 7)["targets"][0]["rawSql"],
        "picker": next(t for t in dashboard["templating"]["list"] if t["name"] == "code")["query"],
        "valuation": next(p for p in panels if p.get("title") == "Valuation")["targets"][0]["rawSql"],
        "trend": next(p for p in panels if p.get("id") == 10)["targets"][0]["rawSql"],
        "trend_tile": next(p for p in panels if p.get("id") == 11)["targets"][0]["rawSql"],
    }
    taiex_shared = json.loads((root / "dashboards/tw-stock-taiex.json").read_text(encoding="utf-8"))
    ma5_queries = {p["id"]: p["targets"][0]["rawSql"] for p in taiex_shared["panels"] if p["id"] in (3, 4, 5)}
    for name, query in sql_queries.items():
        if name != "trend_tile":
            query = query.replace("${code:sqlstring}", "'2330'")
        query = re.sub(r"\$__timeFilter\(([^)]+)\)", r"\1 BETWEEN '2026-10-01T00:00:00Z' AND '2026-11-30T00:00:00Z'", query)
        if name != "trend_tile":
            assert "$" not in query, f"unsubstituted Grafana variable or macro in {name} query"
        sql_queries[name] = query

    datadir, sockdir, log = tmp_path / "data", tmp_path / "socket", tmp_path / "postgres.log"
    sockdir.mkdir()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    subprocess.run([initdb, "-D", str(datadir), "-A", "trust", "-U", "postgres"], check=True, capture_output=True, text=True)
    started = False
    try:
        subprocess.run([pg_ctl, "-D", str(datadir), "-l", str(log), "-o", f"-F -p {port} -k {sockdir} -h ''", "-w", "start"], check=True, capture_output=True, text=True)
        started = True
        psql_args = [psql, "-v", "ON_ERROR_STOP=1", "-h", str(sockdir), "-p", str(port), "-U", "postgres", "-d", "postgres"]
        subprocess.run([*psql_args, "-f", str(root / "sql/schema.sql")], cwd=tmp_path, check=True, capture_output=True, text=True)
        role_env = {**os.environ, "GRAFANA_RO_PASSWORD": "scorecard-reader-secret"}
        subprocess.run([*psql_args, "-f", str(root / "sql/roles.sql")], cwd=tmp_path, env=role_env, check=True, capture_output=True, text=True)

        dates = [f"2026-11-{day:02d}" for day in range(3, 19) if __import__("datetime").date(2026, 11, day).weekday() < 5]
        closes = [100, 102, 101, 103, 105, 104, 106, 108, 107, 109, 111, 110]
        values = []
        for index, (trade_date, close) in enumerate(zip(dates, closes)):
            open_price = close + 1 if index == 2 else close if index == 4 else close - 1
            low = 95 if trade_date == "2026-11-06" else 100 + index
            values.append(("2330", trade_date, open_price, close + 2, low, close, 1000 + index, 10000 + index, 20 + index, "twse"))
        values.extend([
            ("2330", "2026-09-30", 90, 91, 89, 90, 900, 9000, 9, "twse"),
            ("2330", "2026-10-20", 99, 101, 80, 100, 2000, 20000, 30, "twse"),
            ("2330", "2026-12-01", 120, 121, 119, 120, 9000, 90000, 90, "twse"),
            ("2317", "2026-11-06", 50, 55, 50, 52, 3000, 30000, 40, "twse"),
        ])
        rows_sql = ",".join("(" + ",".join("'" + str(v).replace("'", "''") + "'" for v in row) + ")" for row in values)
        ticker_sql = "('2330','台積電','tse'),('0050','0050','tse')"
        subprocess.run([*psql_args, "-c", "INSERT INTO daily_bar (code,trade_date,open,high,low,close,volume,value,trades,source) VALUES " + rows_sql], cwd=tmp_path, check=True, capture_output=True, text=True)
        subprocess.run([*psql_args, "-c", "INSERT INTO ticker (code,name,market) VALUES " + ticker_sql], cwd=tmp_path, check=True, capture_output=True, text=True)
        subprocess.run([*psql_args, "-c", "INSERT INTO valuation (code,trade_date,pe,dividend_yield,pb) VALUES ('2330','2026-11-27',22.0,1.0,8.0),('2330','2026-11-28',23.2,0.96,8.45),('2317','2026-11-28',13.8,3.15,1.62),('2317','2025-12-31',99.9,9.9,9.9),('0050','2026-11-28',NULL,3.5,NULL)"], cwd=tmp_path, check=True, capture_output=True, text=True)
        subprocess.run([*psql_args, "-c", "INSERT INTO index_bar (code,trade_date,open,high,low,close,volume,value,trades,source) VALUES ('TAIEX','2026-09-30',90,91,89,90,1,900000000000,1,'twse'),('TAIEX','2026-11-03',100,112,99,110,1,800000000000,1,'twse'),('TAIEX','2026-11-04',110,111,99,100,1,500000000000,1,'twse'),('TAIEX','2026-11-05',100,101,99,100,1,300000000000,1,'twse'),('TAIEX','2026-11-06',100,106,99,105,NULL,NULL,NULL,'twse'),('TAIEX','2026-12-01',120,121,119,120,1,1200000000000,1,'twse')"], cwd=tmp_path, check=True, capture_output=True, text=True)

        def query_rows(query):
            result = subprocess.run([*psql_args, "-At", "-F", "|", "-c", query], cwd=tmp_path, check=True, capture_output=True, text=True)
            return [line.split("|") for line in result.stdout.splitlines()]

        kline = query_rows(sql_queries["kline"])
        assert len(kline) == 13
        assert all(len(row) == 9 for row in kline)
        by_date = {row[0]: row for row in kline}
        assert list(by_date) == sorted(by_date)
        assert all("2026-10-01" <= date <= "2026-11-30" for date in by_date)
        assert query_rows("SELECT pg_typeof(trade_date) FROM (" + sql_queries["kline"] + ") q")[0] == ["text"]
        ordered_kline = [by_date[date] for date in sorted(by_date)]
        assert all(row[5] == "" for row in ordered_kline[:3])
        assert Decimal(ordered_kline[3][5]) == (Decimal(90) + Decimal(100) + sum(map(Decimal, map(str, closes[:3])))) / Decimal(5)
        assert all(row[6] == "" for row in ordered_kline[:8])
        assert all(row[6] != "" for row in ordered_kline[8:])
        assert all(row[7] == "" and row[8] == "" for row in ordered_kline)
        assert Decimal(by_date[dates[4]][5]) == sum(map(Decimal, map(str, closes[:5]))) / Decimal(5)
        assert Decimal(by_date[dates[5]][5]) == sum(map(Decimal, map(str, closes[1:6]))) / Decimal(5)
        assert Decimal(by_date[dates[9]][6]) == sum(map(Decimal, map(str, closes[:10]))) / Decimal(10)
        assert Decimal(by_date[dates[10]][6]) == sum(map(Decimal, map(str, closes[1:11]))) / Decimal(10)

        volume = query_rows(sql_queries["volume"])
        assert len(volume) == 13
        volumes = {row[0]: row[1:] for row in volume}
        assert all("2026-10-01" <= date <= "2026-11-30" for date in volumes)
        assert query_rows("SELECT pg_typeof(trade_date) FROM (" + sql_queries["volume"] + ") q")[0] == ["text"]
        for index, trade_date in enumerate(dates):
            up, down = volumes[trade_date]
            if index == 2:
                assert up == "" and Decimal(down) == Decimal(1000 + index) / Decimal(1000)
            else:
                assert Decimal(up) == Decimal(1000 + index) / Decimal(1000) and down == ""

        assert query_rows(sql_queries["picker"]) == [["0050", "0050"], ["2330 台積電", "2330"]]
        assert query_rows(sql_queries["valuation"]) == [["0050", "11/28", "", "3.5", ""], ["2317", "11/28", "13.8", "3.15", "1.62"], ["2330 台積電", "11/28", "23.2", "0.96", "8.45"]]
        assert query_rows("SELECT pg_typeof(trade_date) FROM (" + sql_queries["valuation"] + ") q") == [["text"], ["text"], ["text"]]

        taiex = query_rows(sql_queries["taiex"])
        assert len(taiex) == 4 and all(len(row) == len(kline[0]) == 9 for row in taiex)
        assert all('2026-10-01' <= row[0] <= '2026-11-30' for row in taiex)
        assert query_rows("SELECT pg_typeof(trade_date) FROM (" + sql_queries['taiex'] + ") q")[0] == ['text']
        assert [row[0] for row in taiex] == sorted(row[0] for row in taiex)
        assert all(Decimal(row[4]) == Decimal(close) for row, close in zip(taiex, ("110", "100", "100", "105")))
        turnover = query_rows(sql_queries["taiex_turnover"])
        assert len(turnover) == 4
        assert all('2026-10-01' <= row[0] <= '2026-11-30' for row in turnover)
        assert query_rows("SELECT pg_typeof(trade_date) FROM (" + sql_queries['taiex_turnover'] + ") q")[0] == ['text']
        assert [row[0] for row in turnover] == sorted(row[0] for row in turnover)
        assert turnover[0][1] != "" and Decimal(turnover[0][1]) == Decimal("8000") and turnover[0][2] == ""
        assert turnover[1][1] == "" and Decimal(turnover[1][2]) == Decimal("5000")
        assert Decimal(turnover[2][1]) == Decimal("3000") and turnover[2][2] == ""
        assert turnover[3][1:] == ["", ""]

        long_dates = []
        current_date = datetime.date(2026, 6, 1)
        while len(long_dates) < 65:
            if current_date.weekday() < 5:
                long_dates.append(current_date.isoformat())
            current_date += datetime.timedelta(days=1)
        long_closes = [100 + (i * 7) % 13 + i // 4 for i in range(65)]
        long_values = [
            ("2454", trade_date, close, close + 2, close - 1, close, 1000, 10000, 20, "twse")
            for trade_date, close in zip(long_dates, long_closes)
        ]
        long_rows_sql = ",".join(
            "(" + ",".join("'" + str(value).replace("'", "''") + "'" for value in row) + ")"
            for row in long_values
        )
        subprocess.run(
            [*psql_args, "-c", "INSERT INTO daily_bar (code,trade_date,open,high,low,close,volume,value,trades,source) VALUES " + long_rows_sql],
            cwd=tmp_path, check=True, capture_output=True, text=True,
        )
        long_kline_sql = next(p for p in panels if p.get("id") == 1)["targets"][0]["rawSql"].replace(
            "${code:sqlstring}", "'2454'",
        )
        long_kline_sql = re.sub(r"\$__timeFilter\(([^)]+)\)", r"\1 BETWEEN '2026-06-01T00:00:00Z' AND '2026-12-31T00:00:00Z'", long_kline_sql)
        assert "$" not in long_kline_sql
        long_kline = query_rows(long_kline_sql)
        assert len(long_kline) == 65

        def average(window):
            return sum(map(Decimal, window)) / Decimal(len(window))

        def assert_average(cell, expected):
            assert abs(Decimal(cell) - expected) < Decimal("0.000001")

        assert all(row[7] == "" for row in long_kline[:19])
        assert_average(long_kline[19][7], average(long_closes[0:20]))
        assert_average(long_kline[20][7], average(long_closes[1:21]))
        assert all(row[8] == "" for row in long_kline[:59])
        assert_average(long_kline[59][8], average(long_closes[0:60]))
        assert_average(long_kline[60][8], average(long_closes[1:61]))
        assert_average(long_kline[19][6], average(long_closes[10:20]))
        assert_average(long_kline[19][5], average(long_closes[15:20]))

        edge_dates = []
        edge_date = datetime.date(2026, 2, 2)
        while len(edge_dates) < 70:
            if edge_date.weekday() < 5:
                edge_dates.append(edge_date.isoformat())
            edge_date += datetime.timedelta(days=1)
        edge_closes = [200 + index for index in range(70)]
        for table, code in (("daily_bar", "EDGE"), ("index_bar", "TAIEX")):
            insert_rows = ",".join(
                "('%s','%s',%s,%s,%s,%s,1,1,1,'test')" % (code, date, close, close + 1, close - 1, close)
                for date, close in zip(edge_dates, edge_closes)
            )
            subprocess.run([*psql_args, "-c", f"INSERT INTO {table} (code,trade_date,open,high,low,close,volume,value,trades,source) VALUES " + insert_rows], cwd=tmp_path, check=True, capture_output=True, text=True)
            edge_query = next(p for p in panels if p.get("id") == (1 if table == "daily_bar" else 8))["targets"][0]["rawSql"]
            edge_query = edge_query.replace("${code:sqlstring}", "'EDGE'")
            edge_query = re.sub(r"\$__timeFilter\(([^)]+)\)", r"\1 BETWEEN '" + edge_dates[60] + r"' AND '" + edge_dates[69] + r"'", edge_query)
            edge_rows = query_rows(edge_query)
            assert len(edge_rows) == 10
            assert edge_rows[0][0] == edge_dates[60]
            assert Decimal(edge_rows[0][5]) == average(edge_closes[56:61])

        trend_cases = {
            "UP": [101 + i for i in range(30)],
            "DN1": [130 - i for i in range(30)],
            "MIX": [101 + i for i in range(29)] + [50],
            "MIXUP": [129 - i for i in range(29)] + [150],
            "NEW": [101 + i for i in range(24)],
            "B25": [101 + i for i in range(25)],
            "FLAT": [100] * 30,
            "LAG5": [100, 100, 100, 100, 200] + [100] * 24 + [102],
            "EQ": [50] * 10 + [100] * 20,
            "EQD": [150] * 10 + [100] * 20,
        }
        trend_dates = [datetime.date(2026, 12, 1) + datetime.timedelta(days=i) for i in range(1, 31)]
        trend_values = []
        for code, closes_for_code in trend_cases.items():
            for i, close in enumerate(closes_for_code):
                date = trend_dates[i].isoformat()
                trend_values.append((code, date, close, close, close, close, 1, 1, 1, "test"))
        trend_rows_sql = ",".join("(" + ",".join("'" + str(v).replace("'", "''") + "'" for v in row) + ")" for row in trend_values)
        subprocess.run([*psql_args, "-c", "INSERT INTO daily_bar (code,trade_date,open,high,low,close,volume,value,trades,source) VALUES " + trend_rows_sql], cwd=tmp_path, check=True, capture_output=True, text=True)
        index_rows = []
        for i, date in enumerate(trend_dates):
            close = 40001 + i
            index_rows.append("('TAIEX','%s',%s,%s,%s,%s,1,1,1,'test')" % (date.isoformat(), close, close, close, close))
        subprocess.run([*psql_args, "-c", "INSERT INTO index_bar (code,trade_date,open,high,low,close,volume,value,trades,source) VALUES " + ",".join(index_rows)], cwd=tmp_path, check=True, capture_output=True, text=True)
        subprocess.run([*psql_args, "-c", "INSERT INTO ticker (code,name,market) VALUES ('UP','上漲測試','tse'),('FLAT','FLAT','tse')"], cwd=tmp_path, check=True, capture_output=True, text=True)
        subprocess.run([*psql_args, "-c", "INSERT INTO daily_bar (code,trade_date,open,high,low,close,volume,value,trades,source) VALUES ('TAIEX','2027-01-15',1,1,1,1,1,1,1,'twse')"], cwd=tmp_path, check=True, capture_output=True, text=True)
        subprocess.run([*psql_args, "-c", "INSERT INTO index_bar (code,trade_date,open,high,low,close,volume,value,trades,source) VALUES ('UP','2027-01-15',1,1,1,1,1,1,1,'twse')"], cwd=tmp_path, check=True, capture_output=True, text=True)
        trend_rows = query_rows(sql_queries["trend"])
        assert trend_rows[0][0] == "TAIEX 加權指數"
        codes = [r[0].split()[0] for r in trend_rows[1:]]
        assert codes == sorted(codes)
        trend_by_code = {row[0].split()[0]: row for row in trend_rows}
        expected_signals = {"UP":"偏多", "DN1":"偏空", "MIX":"整理", "MIXUP":"整理", "NEW":"資料不足", "B25":"偏多", "FLAT":"整理", "EQ":"整理", "EQD":"整理", "LAG5":"偏多"}
        for code, signal in expected_signals.items():
            assert trend_by_code[code][6] == signal
            assert trend_by_code[code][1] == max(trend_dates[:len(trend_cases[code])]).strftime("%m/%d")
        assert trend_by_code["MIX"][4:] == ["均線下", "往上", "整理"]
        assert trend_by_code["MIXUP"][3:] == ["112.00", "均線上", "往下", "整理"]
        assert trend_by_code["LAG5"][3:] == ["100.10", "均線上", "往上", "偏多"]
        assert trend_by_code["UP"][0] == "UP 上漲測試"
        assert trend_by_code["DN1"][0] == "DN1"
        assert trend_by_code["FLAT"][0] == "FLAT"
        assert trend_by_code["NEW"][3:] == ["", "", "", "資料不足"]
        assert trend_by_code["B25"][3:] == ["115.50", "均線上", "往上", "偏多"]
        assert trend_by_code["FLAT"][4:6] == ["貼近均線", "持平"]
        assert trend_by_code["EQ"][4:6] == ["貼近均線", "往上"]
        assert trend_by_code["EQD"][4:6] == ["貼近均線", "往下"]
        assert trend_by_code["TAIEX"][1] == "12/31" and trend_by_code["TAIEX"][6] == "偏多"
        assert Decimal(trend_by_code["UP"][3]) == average(trend_cases["UP"][-20:])
        for code, signal in {"UP":"偏多", "DN1":"偏空", "NEW":"資料不足", "B25":"偏多", "MIX":"整理", "MIXUP":"整理", "EQ":"整理", "EQD":"整理", "LAG5":"偏多"}.items():
            tile_sql = sql_queries["trend_tile"].replace("${code:sqlstring}", "'" + code + "'")
            assert "$" not in tile_sql
            assert query_rows(tile_sql) == [[signal]]
        assert query_rows(sql_queries["trend_tile"].replace("${code:sqlstring}", "'UNKNOWN'")) == []

        ma5_dates = [datetime.date(2030, 1, 1) + datetime.timedelta(days=i) for i in range(15)]
        ma5_values = [100, 101, 102, 103, 104, 106, 107, 108, 109, 110, 111, 112, 113, 114, 115]
        ma5_cases = [
            (ma5_dates, ma5_values),
            ([datetime.date(2030, 1, 20) + datetime.timedelta(days=i) for i in range(6)], [110, 109, 108, 107, 106, 104]),
            ([datetime.date(2030, 1, 30) + datetime.timedelta(days=i) for i in range(6)], [100] * 6),
            ([datetime.date(2030, 2, 10) + datetime.timedelta(days=i) for i in range(6)], [100, 100, 100, 200, 100, 100]),
        ]
        ma5_rows = ",".join(
            "('TAIEX','%s',%s,%s,%s,%s,1,1,1,'test')" % (day.isoformat(), price, price, price, price)
            for case_dates, case_values in ma5_cases for day, price in zip(case_dates, case_values)
        )
        subprocess.run([*psql_args, "-c", "INSERT INTO index_bar (code,trade_date,open,high,low,close,volume,value,trades,source) VALUES " + ma5_rows], cwd=tmp_path, check=True, capture_output=True, text=True)

        def constrained_ma5(query, dates, end_index):
            source = "FROM index_bar WHERE code = 'TAIEX'"
            assert query.count(source) == 1
            return query.replace(source, source + " AND trade_date BETWEEN '%s' AND '%s'" % (dates[0].isoformat(), dates[end_index].isoformat()))

        n5 = query_rows(constrained_ma5(ma5_queries[3], ma5_dates, 4))
        assert n5 == [["訊號", "資料不足"], ["價格", "需至少 6 個交易日"], ["均線", "需至少 6 個交易日"], ["原因", "需至少 6 個交易日"], ["過去", "需至少 6 個交易日"]]
        n6 = query_rows(constrained_ma5(ma5_queries[3], ma5_dates, 5))
        assert n6 == [["訊號","偏多"],["價格","收盤 106 高於均線 103，偏強"],["均線","102→103 上升：今收 106 高於移出的 1/1 收盤 100"],["原因","價格在均線上且均線上升"],["過去","同樣情況 0 次，樣本不足（需 30 次）"]]
        bearish = query_rows(constrained_ma5(ma5_queries[3], ma5_cases[1][0], 5))
        assert bearish == [["訊號","偏空"],["價格","收盤 104 低於均線 107，偏弱"],["均線","108→107 下降：今收 104 低於移出的 1/20 收盤 110"],["原因","價格在均線下且均線下降"],["過去","同樣情況 0 次，樣本不足（需 30 次）"]]
        flat = query_rows(constrained_ma5(ma5_queries[3], ma5_cases[2][0], 5))
        assert flat == [["訊號","整理"],["價格","收盤 100 等於均線 100"],["均線","100→100 持平：今收 100 等於移出的 1/30 收盤 100"],["原因","價格貼近均線或均線持平，方向不明"],["過去","同樣情況 0 次，樣本不足（需 30 次）"]]
        lag1 = query_rows(constrained_ma5(ma5_queries[3], ma5_cases[3][0], 5))
        assert lag1 == [["訊號","整理"],["價格","收盤 100 低於均線 120，偏弱"],["均線","120→120 持平：今收 100 等於移出的 2/10 收盤 100"],["原因","價格貼近均線或均線持平，方向不明"],["過去","同樣情況 0 次，樣本不足（需 30 次）"]]
        latest_ten = query_rows(constrained_ma5(ma5_queries[4], ma5_dates, 14))
        assert len(latest_ten) == 10
        assert [row[0] for row in latest_ten] == [d.strftime("%m/%d") for d in sorted(ma5_dates[-10:], reverse=True)]
        assert all(row[2] and row[3] and row[4] for row in latest_ten)
        assert query_rows("SELECT pg_typeof(trade_date) FROM (" + constrained_ma5(ma5_queries[4], ma5_dates, 14) + ") q LIMIT 1") == [["text"]]

        ignored_date = datetime.date(2030, 3, 1)
        subprocess.run([*psql_args, "-c", "INSERT INTO daily_bar (code,trade_date,open,high,low,close,volume,value,trades,source) VALUES ('TAIEX','%s',1,1,1,1,1,1,1,'test')" % ignored_date.isoformat()], cwd=tmp_path, check=True, capture_output=True, text=True)
        subprocess.run([*psql_args, "-c", "INSERT INTO index_bar (code,trade_date,open,high,low,close,volume,value,trades,source) VALUES ('OTHER','%s',1,1,1,1,1,1,1,'test')" % ignored_date.isoformat()], cwd=tmp_path, check=True, capture_output=True, text=True)
        ignored_rows = query_rows(ma5_queries[4])
        assert len(ignored_rows) == 10 and ignored_rows[0][0] == ma5_cases[3][0][-1].strftime("%m/%d")
        new_year_rows = query_rows(constrained_ma5(ma5_queries[4], [datetime.date(2026, 12, 25), datetime.date(2030, 1, 5)], 1))
        assert len(new_year_rows) == 10
        assert [row[0] for row in new_year_rows] == ["01/05", "01/04", "01/03", "01/02", "01/01", "12/31", "12/30", "12/29", "12/28", "12/27"]
        readonly_args = [psql, "-v", "ON_ERROR_STOP=1", "-h", str(sockdir), "-p", str(port), "-U", "grafana_ro", "-d", "postgres", "-At", "-F", "|"]
        scorecard_sql = ma5_queries[5]
        def run_scorecard(query_args):
            result = subprocess.run([*query_args, "-c", scorecard_sql], cwd=tmp_path, check=True, capture_output=True, text=True)
            return [line.split("|") for line in result.stdout.splitlines()]
        def compare_scorecard(case_name, case_rows):
            replace_scorecard_rows(psql_args, tmp_path, case_rows)
            actual = run_scorecard([*psql_args, "-At", "-F", "|"])
            reader = run_scorecard(readonly_args)
            expected, _, _ = scorecard_reference(case_rows)
            assert actual == reader == expected, f"{case_name}: expected {expected!r}, owner {actual!r}, grafana_ro {reader!r}"
            assert len(actual) == 9 and all(len(row) == 4 for row in actual)
            return actual

        explanation_sql = ma5_queries[3]
        def run_explanation(query_args):
            result=subprocess.run([*query_args,"-c",explanation_sql],cwd=tmp_path,check=True,capture_output=True,text=True)
            return [line.split("|") for line in result.stdout.splitlines()]
        def compare_explanation(case_name,case_rows):
            replace_scorecard_rows(psql_args,tmp_path,case_rows)
            expected=ma5_explanation_reference(case_rows)
            owner=run_explanation([*psql_args,"-At","-F","|"])
            reader=run_explanation(readonly_args)
            assert owner==reader==expected, f"{case_name}: expected {expected!r}, owner {owner!r}, grafana_ro {reader!r}"
            assert len(owner)==5 and all(len(row)==2 for row in owner)
            return owner

        main_rows = scorecard_fixture()
        main_output = compare_scorecard("main fixture", main_rows)
        compare_explanation("main fixture", main_rows)
        owner_scorecard = run_scorecard([*psql_args, "-At", "-F", "|"])
        reader_scorecard = run_scorecard(readonly_args)
        assert owner_scorecard == reader_scorecard == main_output
        cases = [
            ("four rows", scorecard_fixture()[:4]),
            ("eight rows", scorecard_fixture()[:8]),
            ("flat stretch", scorecard_case_rows("flat")),
            ("all rising", scorecard_case_rows("rising")),
            ("rising31", scorecard_case_rows("rising31")),
            ("plateau", scorecard_case_rows("plateau")),
            ("all_flat", scorecard_case_rows("all_flat")),
            ("decline", scorecard_case_rows("decline")),
            ("warmup14", scorecard_fixture()[:14]),
            ("latest turnover null", scorecard_case_rows("latest_value_null")),
            ("lagged turnover null", scorecard_case_rows("lagged_value_null")),
            *ma5_hand_cases(),
        ]
        for case_name, case_rows in cases:
            actual = compare_scorecard(case_name, case_rows)
            compare_explanation(case_name, case_rows)
            if case_name == "zero rows":
                assert actual == [["合計", "0 多 / 0 空 / 0 中性", "樣本不足 (n=0)", "樣本不足 (n=0)"]] + [[name, "資料不足", "樣本不足 (n=0)", "樣本不足 (n=0)"] for name in SIGNAL_NAMES] + [[name, "—", "樣本不足 (n=0)", "樣本不足 (n=0)"] for name in ("整理（回檔）", "整理（反彈）")]
            elif case_name == "four rows":
                assert actual[0] == ["合計", "0 多 / 0 空 / 0 中性", "樣本不足 (n=3)", "樣本不足 (n=3)"]
                assert all(row[1] == "資料不足" and row[2:] == ["樣本不足 (n=0)", "樣本不足 (n=0)"] for row in actual[1:7])
                assert all(row[1:] == ["—", "樣本不足 (n=0)", "樣本不足 (n=0)"] for row in actual[7:])
            elif case_name == "eight rows":
                assert [row[1] for row in actual[1:]] == ["偏多", "資料不足", "偏多", "偏多", "資料不足", "資料不足", "—", "—"]
            elif case_name == "flat stretch":
                assert actual[5][1] == "偏空"
            elif case_name == "all rising":
                assert actual[6][1] == "中性"
            elif case_name == "rising31":
                assert actual[0][2:] == ["100% (n=30)", "0% (n=30)"]
            elif case_name == "plateau":
                reference = scorecard_reference(case_rows)[0]
                assert len(case_rows) - 1 == 219
                assert reference[0][2:] == ["51% (n=219)", "45% (n=219)"]
                assert any(a["close"] == b["close"] for a, b in zip(case_rows, case_rows[1:]))
            elif case_name == "all_flat":
                assert actual[5][1] == "中性" and actual[6][1] == "中性" and actual[2][1] == "中性"
            elif case_name == "decline":
                _, _, _, indicators = scorecard_reference(case_rows, include_indicators=True)
                k, d, rsi = indicators[-1]
                assert k < d and k <= Decimal(20) and rsi < Decimal(30)
                assert actual[5][1] == "中性" and actual[6][1] == "中性"
            elif case_name == "warmup14":
                assert actual[6][1] == "資料不足"
            elif case_name == "latest turnover null":
                baseline = compare_scorecard("latest turnover null baseline", scorecard_fixture())
                assert actual[4][1] == "資料不足"
                assert [actual[i][1] for i in (1, 2, 3, 5, 6)] == [baseline[i][1] for i in (1, 2, 3, 5, 6)]
                assert actual[0][1] == "5 多 / 0 空 / 0 中性"
                assert baseline[0][1] == "6 多 / 0 空 / 0 中性"
            elif case_name == "lagged turnover null":
                assert actual[4] == ["價量配合", "偏多", "57% (n=60)", "50% (n=60)"]
                for index in range(len(case_rows) - 8, len(case_rows) - 2):
                    prefix = compare_scorecard(f"lagged null prefix {index + 1}", case_rows[:index + 1])
                    assert prefix[4][1] == "資料不足"
                expected_counts = scorecard_reference(scorecard_fixture())[1][3]
                null_counts = scorecard_reference(case_rows)[1][3]
                assert null_counts[0] < expected_counts[0] and null_counts[2] < expected_counts[2]

        bear_boundary = None
        for n in range(5, len(scorecard_fixture())):
            _, counts, _ = scorecard_reference(scorecard_fixture()[:n])
            if counts[0][2] == 29:
                _, next_counts, _ = scorecard_reference(scorecard_fixture()[:n + 1])
                if next_counts[0][2] == 30:
                    first = compare_scorecard("bear_n 29 boundary", scorecard_fixture()[:n])
                    second = compare_scorecard("bear_n 30 boundary", scorecard_fixture()[:n + 1])
                    bear_boundary = (first[1][3], second[1][3])
                    break
        assert bear_boundary == ("樣本不足 (n=29)", "67% (n=30)")

        boundary_rows = scorecard_fixture()
        for n in range(5, len(boundary_rows)):
            _, counts, _ = scorecard_reference(boundary_rows[:n])
            if counts[0][0] == 29:
                _, next_counts, _ = scorecard_reference(boundary_rows[:n + 1])
                if next_counts[0][0] == 30:
                    first = compare_scorecard("bull_n 29 boundary", boundary_rows[:n])
                    second = compare_scorecard("bull_n 30 boundary", boundary_rows[:n + 1])
                    assert first[1][2] == "樣本不足 (n=29)" and second[1][2] == "63% (n=30)"
                    break
        else:
            pytest.fail("main fixture has no 29-to-30 bull_n boundary")

    finally:
        if started:
            subprocess.run([pg_ctl, "-D", str(datadir), "-m", "immediate", "-w", "stop"], check=True, capture_output=True, text=True)
