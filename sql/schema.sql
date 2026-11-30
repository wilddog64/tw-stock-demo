CREATE TABLE IF NOT EXISTS daily_bar (code text NOT NULL, trade_date date NOT NULL, open numeric NOT NULL, high numeric NOT NULL, low numeric NOT NULL, close numeric NOT NULL, volume bigint NOT NULL, value bigint NOT NULL, trades bigint NOT NULL, source text NOT NULL, PRIMARY KEY(code, trade_date));
CREATE TABLE IF NOT EXISTS valuation (code text NOT NULL, trade_date date NOT NULL, pe numeric, dividend_yield numeric, pb numeric, PRIMARY KEY(code, trade_date));
CREATE TABLE IF NOT EXISTS inst_flow (code text NOT NULL, trade_date date NOT NULL, foreign_net bigint NOT NULL, trust_net bigint NOT NULL, dealer_net bigint NOT NULL, total_net bigint NOT NULL, PRIMARY KEY(code, trade_date));
CREATE TABLE IF NOT EXISTS ticker (code text PRIMARY KEY, name text NOT NULL, market text NOT NULL);
