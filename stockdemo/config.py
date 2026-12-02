import os


def tickers():
    result = []
    for item in os.getenv("STOCKDEMO_TICKERS", "2330:tse,2317:tse,2454:tse,0050:tse,6488:otc,2308:tse,3711:tse,2303:tse,2881:tse,2412:tse").split(","):
        if ":" in item:
            code, market = item.strip().split(":", 1)
            if code.isalnum() and market in {"tse", "otc"}:
                result.append((code, market))
    return result
