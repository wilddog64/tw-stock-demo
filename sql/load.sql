CREATE TEMP TABLE stage_bar (code text, trade_date date, open numeric, high numeric, low numeric, close numeric, volume bigint, value bigint, trades bigint, source text);
\copy stage_bar FROM 'bars.csv' CSV HEADER
INSERT INTO daily_bar SELECT * FROM stage_bar ON CONFLICT(code,trade_date) DO UPDATE SET open=EXCLUDED.open,high=EXCLUDED.high,low=EXCLUDED.low,close=EXCLUDED.close,volume=EXCLUDED.volume,value=EXCLUDED.value,trades=EXCLUDED.trades,source=EXCLUDED.source;
CREATE TEMP TABLE stage_valuation (code text, trade_date date, pe numeric, dividend_yield numeric, pb numeric);
\copy stage_valuation FROM 'valuation.csv' CSV HEADER
INSERT INTO valuation SELECT * FROM stage_valuation ON CONFLICT(code,trade_date) DO UPDATE SET pe=EXCLUDED.pe,dividend_yield=EXCLUDED.dividend_yield,pb=EXCLUDED.pb;
CREATE TEMP TABLE stage_flow (code text, trade_date date, foreign_net bigint, trust_net bigint, dealer_net bigint, total_net bigint);
\copy stage_flow FROM 'flows.csv' CSV HEADER
INSERT INTO inst_flow SELECT * FROM stage_flow ON CONFLICT(code,trade_date) DO UPDATE SET foreign_net=EXCLUDED.foreign_net,trust_net=EXCLUDED.trust_net,dealer_net=EXCLUDED.dealer_net,total_net=EXCLUDED.total_net;
CREATE TEMP TABLE stage_ticker (code text, name text, market text);
\copy stage_ticker FROM 'tickers.csv' CSV HEADER
INSERT INTO ticker SELECT * FROM stage_ticker ON CONFLICT(code) DO UPDATE SET name=CASE WHEN EXCLUDED.name=EXCLUDED.code THEN ticker.name ELSE EXCLUDED.name END,market=EXCLUDED.market;
CREATE TEMP TABLE stage_index (code text, trade_date date, open numeric, high numeric, low numeric, close numeric, volume bigint, value bigint, trades bigint, source text);
\copy stage_index FROM 'index.csv' CSV HEADER
INSERT INTO index_bar SELECT * FROM stage_index ON CONFLICT(code,trade_date) DO UPDATE SET open=EXCLUDED.open,high=EXCLUDED.high,low=EXCLUDED.low,close=EXCLUDED.close,volume=COALESCE(EXCLUDED.volume,index_bar.volume),value=COALESCE(EXCLUDED.value,index_bar.value),trades=COALESCE(EXCLUDED.trades,index_bar.trades),source=EXCLUDED.source;
