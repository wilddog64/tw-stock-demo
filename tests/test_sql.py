import csv
import datetime
import json
import os
import re
import shutil
import socket
import subprocess
from pathlib import Path

import pytest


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
    ma5_queries = {p["id"]: p["targets"][0]["rawSql"] for p in taiex_shared["panels"] if p["id"] in (3, 4)}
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
        subprocess.run([*psql_args, "-c", "INSERT INTO valuation (code,trade_date,pe,dividend_yield,pb) VALUES ('2330','2026-11-27',22.0,1.0,8.0),('2330','2026-11-28',23.2,0.96,8.45),('2317','2026-11-28',13.8,3.15,1.62),('0050','2026-11-28',NULL,3.5,NULL)"], cwd=tmp_path, check=True, capture_output=True, text=True)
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
        assert query_rows(sql_queries["valuation"]) == [["0050", "2026-11-28", "", "3.5", ""], ["2317", "2026-11-28", "13.8", "3.15", "1.62"], ["2330 台積電", "2026-11-28", "23.2", "0.96", "8.45"]]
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
            assert trend_by_code[code][1] == max(d.isoformat() for d in trend_dates[:len(trend_cases[code])])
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
        assert trend_by_code["TAIEX"][1] == "2026-12-31" and trend_by_code["TAIEX"][6] == "偏多"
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
            return query.replace("FROM index_bar WHERE code = 'TAIEX'", "FROM index_bar WHERE code = 'TAIEX' AND trade_date BETWEEN '%s' AND '%s'" % (dates[0].isoformat(), dates[end_index].isoformat()))

        n5 = query_rows(constrained_ma5(ma5_queries[3], ma5_dates, 4))
        assert len(n5) == 1 and n5[0][2:] == ["", "", "", "資料不足"]
        n6 = query_rows(constrained_ma5(ma5_queries[3], ma5_dates, 5))
        assert len(n6) == 1 and n6[0][2:] == ["103.20", "均線上", "往上", "偏多"]
        bearish = query_rows(constrained_ma5(ma5_queries[3], ma5_cases[1][0], 5))
        assert bearish[0][2:] == ["106.80", "均線下", "往下", "偏空"]
        flat = query_rows(constrained_ma5(ma5_queries[3], ma5_cases[2][0], 5))
        assert flat[0][2:] == ["100.00", "貼近均線", "持平", "整理"]
        lag1 = query_rows(constrained_ma5(ma5_queries[3], ma5_cases[3][0], 5))
        assert lag1[0][2:] == ["120.00", "均線下", "持平", "整理"]
        latest_ten = query_rows(constrained_ma5(ma5_queries[4], ma5_dates, 14))
        assert len(latest_ten) == 10
        assert [row[0] for row in latest_ten] == sorted((day.isoformat() for day in ma5_dates[-10:]), reverse=True)
        assert all(row[2] and row[3] and row[4] for row in latest_ten)
        assert query_rows("SELECT pg_typeof(trade_date) FROM (" + constrained_ma5(ma5_queries[4], ma5_dates, 14) + ") q LIMIT 1") == [["text"]]

        ignored_date = datetime.date(2030, 3, 1)
        subprocess.run([*psql_args, "-c", "INSERT INTO daily_bar (code,trade_date,open,high,low,close,volume,value,trades,source) VALUES ('TAIEX','%s',1,1,1,1,1,1,1,'test')" % ignored_date.isoformat()], cwd=tmp_path, check=True, capture_output=True, text=True)
        subprocess.run([*psql_args, "-c", "INSERT INTO index_bar (code,trade_date,open,high,low,close,volume,value,trades,source) VALUES ('OTHER','%s',1,1,1,1,1,1,1,'test')" % ignored_date.isoformat()], cwd=tmp_path, check=True, capture_output=True, text=True)
        ignored_rows = query_rows(ma5_queries[4])
        assert len(ignored_rows) == 10 and ignored_rows[0][0] == ma5_cases[3][0][-1].isoformat()

    finally:
        if started:
            subprocess.run([pg_ctl, "-D", str(datadir), "-m", "immediate", "-w", "stop"], check=True, capture_output=True, text=True)
