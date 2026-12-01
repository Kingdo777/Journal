import {MIN_YEAR, MAX_YEAR, monday, shiftDay} from './date-range.js';

const years = Array.from({length: MAX_YEAR - MIN_YEAR + 1}, (_, index) => {
  const value = String(MIN_YEAR + index);
  return {value, label: value + '年'};
});

function creationDay(stamp) {
  // Work dates follow the server's UTC+8 calendar.
  if (!stamp) return '';
  const date = new Date(Date.parse(stamp) + 8 * 60 * 60 * 1000);
  return Number.isNaN(date.getTime()) ? '' : date.toISOString().slice(0, 10);
}

function monthWeeks(month) {
  const first = month + '-01';
  const last = new Date(Date.UTC(Number(month.slice(0, 4)), Number(month.slice(5)), 0)).toISOString().slice(0, 10);
  const weeks = [];
  for (let start = monday(first); start <= last; start = shiftDay(start, 7)) {
    const end = shiftDay(start, 6);
    const from = start < first ? first : start;
    const to = end > last ? last : end;
    const label = from.slice(5).replace('-', '/') + ' – ' + to.slice(5).replace('-', '/');
    weeks.push({value: start, label});
  }
  return weeks;
}

export function taskPeriod(selected = {}) {
  const year = years.some(option => option.value === selected.year) ? selected.year : '';
  const months = year ? Array.from({length: 12}, (_, index) => ({
    value: year + '-' + String(index + 1).padStart(2, '0'),
    label: (index + 1) + '月'
  })) : [];
  const month = months.some(option => option.value === selected.month) ? selected.month : '';
  const weeks = month ? monthWeeks(month) : [];
  const week = weeks.some(option => option.value === selected.week) ? selected.week : '';
  function matches(task) {
    if (!year) return true;
    const day = creationDay(task.created_at);
    return day.startsWith(month || year) && (!week || monday(day) === week);
  }
  return {year, month, week, years, months, weeks, matches};
}
