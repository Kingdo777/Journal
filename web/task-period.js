function creationPeriod(stamp) {
  if (!stamp) return null;
  // The server's work calendar uses UTC+8 regardless of the browser's timezone.
  const date = new Date(Date.parse(stamp) + 8 * 60 * 60 * 1000);
  if (Number.isNaN(date.getTime())) return null;
  const day = date.toISOString().slice(0, 10);
  date.setUTCDate(date.getUTCDate() - (date.getUTCDay() + 6) % 7);
  return {year: day.slice(0, 4), month: day.slice(0, 7), week: date.toISOString().slice(0, 10)};
}

function options(periods, field, label) {
  const values = new Set(periods.map(period => period[field]));
  return [...values].sort().reverse().map(value => ({value, label: label(value)}));
}

function weekLabel(week) {
  const sunday = new Date(week + 'T00:00:00Z');
  sunday.setUTCDate(sunday.getUTCDate() + 6);
  return week.slice(5).replace('-', '/') + ' – ' + sunday.toISOString().slice(5, 10).replace('-', '/');
}

export function taskPeriod(tasks, selected = {}) {
  const byId = new Map(tasks.map(task => [task.id, creationPeriod(task.created_at)]));
  const periods = [...byId.values()].filter(Boolean);
  const years = options(periods, 'year', value => value + '年');
  const year = years.some(option => option.value === selected.year) ? selected.year : '';
  const inYear = periods.filter(period => period.year === year);
  const months = options(inYear, 'month', value => Number(value.slice(5)) + '月');
  const month = months.some(option => option.value === selected.month) ? selected.month : '';
  const weeks = options(inYear.filter(period => period.month === month), 'week', weekLabel);
  const week = weeks.some(option => option.value === selected.week) ? selected.week : '';
  function matches(task) {
    const period = byId.get(task.id);
    return (!year || period?.year === year) && (!month || period?.month === month) && (!week || period?.week === week);
  }
  return {year, month, week, years, months, weeks, matches};
}
