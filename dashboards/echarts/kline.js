const s = context.panel.data.series[0];
const col = (name) => {
  const field = s && s.fields.find((item) => item.name === name);
  return field ? field.values : [];
};
const dates = col('trade_date');
if (!s || !dates.length) return {};
const opens = col('open');
const closes = col('close');
const lows = col('low');
const highs = col('high');
const movingAverages = [['ma5', '#f2cc0c'], ['ma10', '#8ab8ff'], ['ma20', '#ca95e5'], ['ma60', '#ff9830']];
const number = (value) => value == null || String(value).trim() === '' || !Number.isFinite(Number(value)) ? '-' : Number(value).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const spansYears = String(dates[0]).slice(0, 4) !== String(dates[dates.length - 1]).slice(0, 4);
const dateLabel = (value, index) => {
  const date = String(value);
  if (spansYears) return date.replace(/^(\d{4})-(\d{2})-(\d{2})$/, '$2/$3').replace(/^/, date.slice(2, 4) + '/');
  return index === 0 ? date.replace(/^(\d{4})-(\d{2})-(\d{2})$/, '$1/$2/$3') : date.slice(5).replace('-', '/');
};
const mark = (values, direction, color, label) => {
  let chosen = -1;
  values.forEach((value, index) => {
    if (value == null) return;
    if (chosen < 0 || (direction === 'min' ? Number(value) < Number(values[chosen]) : Number(value) > Number(values[chosen]))) chosen = index;
  });
  if (chosen < 0) return [];
  const value = Number(values[chosen]);
  const d = String(dates[chosen]);
  const align = chosen > dates.length * 0.85 ? 'right' : chosen < dates.length * 0.15 ? 'left' : 'center';
  return [{ coord: [dates[chosen], value], value: `${label} ${number(value)}(${Number(d.slice(5, 7))}/${Number(d.slice(8, 10))})`, symbol: 'arrow', symbolRotate: direction === 'max' ? 180 : 0, symbolOffset: direction === 'max' ? [0, -8] : [0, 8], symbolSize: 12, itemStyle: { color }, label: { show: true, formatter: (params) => params.data.value, color, ...(direction === 'max' ? { position: 'top', distance: 8, align } : { position: chosen > (dates.length - 1) / 2 ? 'left' : 'right', distance: 6 }) } }];
};
return {
  backgroundColor: 'transparent',
  tooltip: { trigger: 'axis', renderMode: 'richText', axisPointer: { type: 'cross' }, valueFormatter: (value) => number(value) },
  legend: { data: movingAverages.map(([name]) => name), bottom: 0, textStyle: { color: '#ccccdc' } },
  grid: { left: 80, right: 20, top: 16, bottom: 56 },
  xAxis: { type: 'category', data: dates, boundaryGap: true, axisLabel: { color: '#ccccdc', hideOverlap: true, formatter: dateLabel } },
  yAxis: { scale: true, boundaryGap: ['10%', '10%'], axisLabel: { color: '#ccccdc', formatter: (value) => number(value) }, splitLine: { lineStyle: { color: '#2c3235' } } },
  series: [
    { name: 'K', type: 'candlestick', data: dates.map((_, index) => [opens[index], closes[index], lows[index], highs[index]]), itemStyle: { color: '#f2495c', color0: '#73bf69', borderColor: '#f2495c', borderColor0: '#73bf69' }, markPoint: { data: [...mark(lows, 'min', '#73bf69', '最低'), ...mark(highs, 'max', '#f2495c', '最高')] } },
    ...movingAverages.map(([name, color]) => ({ name, type: 'line', data: col(name), showSymbol: false, lineStyle: { width: 1, color }, itemStyle: { color } })),
  ],
};
