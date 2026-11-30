import json
import time
import urllib.request

UA = "tw-stock-demo/0.0.1 (educational demo)"

def get_json(url, timeout=20, retries=1, opener=None, sleeper=time.sleep):
    opener=opener or urllib.request.urlopen
    last=None
    for attempt in range(retries+1):
        try:
            req=urllib.request.Request(url, headers={"User-Agent":UA})
            with opener(req, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except Exception as exc:
            last=exc
            if attempt < retries: sleeper(1)
    raise last
