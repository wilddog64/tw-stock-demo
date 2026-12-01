import datetime as dt, os, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer
from zoneinfo import ZoneInfo
from .config import tickers
from .fetch import get_json
from .parse import parse_mis

TZ=ZoneInfo("Asia/Taipei")

def market_open(now=None):
    now=(now or dt.datetime.now(TZ)).astimezone(TZ)
    return now.weekday()<5 and (now.hour,now.minute)>=(9,0) and (now.hour,now.minute)<=(13,35)

class Poller:
    def __init__(self, fetcher=get_json, interval=None, clock=None, sleeper=time.sleep):
        self.fetcher=fetcher; self.base=max(5,int(interval or os.getenv("STOCKDEMO_POLL_SECONDS","10"))); self.interval=self.base; self.clock=clock or (lambda:dt.datetime.now(TZ)); self.sleeper=sleeper; self.values={}; self.errors=0
    def url(self):
        channels="|".join(f"{m}_{c}.tw" for c,m in tickers())
        return "https://mis.twse.com.tw/stock/api/getStockInfo.jsp?ex_ch="+channels+"&json=1&delay=0"
    def poll_once(self):
        if not market_open(self.clock()): return False
        try:
            rows=parse_mis(self.fetcher(self.url()))
            for code,row in rows.items():
                previous=self.values.get(code, {})
                if row.get("last_price") is None and previous.get("last_price") is not None:
                    row["last_price"]=previous["last_price"]
                    row["price_source"]="kept"
                    prev_close=row.get("prev_close")
                    row["change_percent"]=(
                        (row["last_price"]-prev_close)/prev_close*100
                        if prev_close not in (None, 0) else None
                    )
                self.values[code]=row
            self.interval=self.base; return True
        except Exception:
            self.errors+=1; self.interval=min(120,self.interval*2); return False
    def run(self):
        while True:
            self.poll_once(); self.sleeper(self.interval)


def metrics(poller, now=None):
    opened=market_open(now); lines=["# TYPE tw_stock_last_price gauge", "# TYPE tw_stock_prev_close gauge", "# TYPE tw_stock_change_percent gauge", "# TYPE tw_stock_quote_timestamp_seconds gauge", "# TYPE tw_stock_poll_errors_total counter", "# TYPE tw_stock_market_open gauge"]
    for c,m in tickers():
        v=poller.values.get(c)
        if not v: continue
        escape=lambda value: str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        label=f'code="{escape(c)}",market="{escape(m)}"'
        for name,key in (("tw_stock_last_price","last_price"),("tw_stock_prev_close","prev_close"),("tw_stock_change_percent","change_percent"),("tw_stock_quote_timestamp_seconds","timestamp")):
            value=v.get(key)
            if value is not None: lines.append(f"{name}{{{label}}} {value}")
    lines += [f"tw_stock_poll_errors_total {poller.errors}",f"tw_stock_market_open {1 if opened else 0}"]
    return "\n".join(lines)+"\n"

class Handler(BaseHTTPRequestHandler):
    poller=None
    def do_GET(self):
        if self.path=="/healthz": self.send_response(200); self.end_headers(); self.wfile.write(b"ok\n"); return
        if self.path=="/metrics":
            body=metrics(self.poller).encode(); self.send_response(200); self.send_header("Content-Type","text/plain; version=0.0.4; charset=utf-8"); self.end_headers(); self.wfile.write(body); return
        self.send_error(404)
    def log_message(self,*args): pass

def main():
    p=Poller(); Handler.poller=p; threading.Thread(target=p.run,daemon=True).start(); HTTPServer(("0.0.0.0",8000),Handler).serve_forever()
if __name__=="__main__":main()
