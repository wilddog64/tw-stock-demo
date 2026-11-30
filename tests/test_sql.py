import csv
import shutil
import socket
import subprocess
from pathlib import Path

import pytest


def test_sql_upserts_are_idempotent(tmp_path):
    psql, pg_ctl, initdb = (shutil.which(name) for name in ("psql", "pg_ctl", "initdb"))
    if not all((psql, pg_ctl, initdb)):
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
        }
        for filename,(header,values) in rows.items():
            with (tmp_path/filename).open("w",newline="",encoding="utf-8") as f:
                w=csv.writer(f); w.writerow(header); w.writerows(values)
        root=Path(__file__).resolve().parents[1]
        sql=["-v","ON_ERROR_STOP=1","-h",str(sockdir),"-p",str(port),"-U","postgres"]
        command=[psql,*sql,"-f",str(root/"sql/schema.sql"),"-f",str(root/"sql/load.sql")]
        for _ in range(2):
            subprocess.run(command,cwd=tmp_path,check=True,capture_output=True,text=True)
            result=subprocess.check_output([psql,*sql,"-At","-c","SELECT (SELECT count(*) FROM daily_bar)||','||(SELECT count(*) FROM valuation)||','||(SELECT count(*) FROM inst_flow)||','||(SELECT count(*) FROM ticker)"],cwd=tmp_path,text=True)
            counts=tuple(map(int,result.strip().split(",")))
            if _==0: first=counts
            else: assert counts==first
        assert first==(2,2,2,2)
        # A backfill contains names equal to codes and must preserve daily names.
        with (tmp_path/"tickers.csv").open("w",newline="",encoding="utf-8") as f:
            w=csv.writer(f); w.writerow(["code","name","market"]); w.writerows([["2330","2330","tse"],["2317","2317","tse"]])
        subprocess.run(command,cwd=tmp_path,check=True,capture_output=True,text=True)
        names=subprocess.check_output([psql,*sql,"-At","-c","SELECT code||':'||name FROM ticker ORDER BY code"],cwd=tmp_path,text=True).strip().splitlines()
        assert names==["2317:Hon Hai","2330:TSMC"]
    finally:
        if started:
            subprocess.run([pg_ctl,"-D",str(datadir),"-m","immediate","-w","stop"],check=True,capture_output=True,text=True)
