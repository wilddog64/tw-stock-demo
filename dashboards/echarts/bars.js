const s = context.panel.data.series[0];
const col = (name) => {
  const field = s && s.fields.find((item) => item.name === name);
  return field ? field.values : [];
};
const dates = col('trade_date');
if (!s || !dates.length) return {};
const names = s.fields.map((field) => field.name).filter((name) => name !== 'trade_date');
const series = names.map((name) => ({ name, type: 'bar', stack: 'total', data: col(name), itemStyle: { color: name.startsWith('up_') ? '#f2495c' : '#73bf69' } }));
const dateLabel = (value, index) => {
  const date = String(value);
  const previous = index > 0 ? String(dates[index - 1]) : '';
  return index === 0 || date.slice(0, 4) !== previous.slice(0, 4) ? date.replace(/^(\d{4})-(\d{2})-(\d{2})$/, '$1/$2/$3') : date.slice(5).replace('-', '/');
};
return {
  backgroundColor: 'transparent',
  tooltip: { trigger: 'axis', renderMode: 'richText', axisPointer: { type: 'shadow' }, valueFormatter: (value) => Number(value).toLocaleString(undefined, { maximumFractionDigits: 0 }) },
  legend: { bottom: 0, textStyle: { color: '#ccccdc' } },
  grid: { left: 80, right: 20, top: 16, bottom: 56 },
  xAxis: { type: 'category', data: dates, axisLabel: { color: '#ccccdc', hideOverlap: true, formatter: dateLabel } },
  yAxis: { type: 'value', splitNumber: 2, axisLabel: { color: '#ccccdc', formatter: (value) => Number(value).toLocaleString(undefined, { maximumFractionDigits: 0 }) }, splitLine: { lineStyle: { color: '#2c3235' } } },
  series,
};
