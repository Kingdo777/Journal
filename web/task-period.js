import {MIN_YEAR, MAX_YEAR, monday, shiftDay} from './date-range.js';

const years = Array.from({length: MAX_YEAR - MIN_YEAR + 1}, (_, index) => {
  const value = String(MIN_YEAR + index);
  return {value, label: value + '年'};
});

function lastDayOfMonth(month) {
  return new Date(Date.UTC(Number(month.slice(0, 4)), Number(month.slice(5)), 0)).toISOString().slice(0, 10);
}

function monthWeeks(month) {
  const first = month + '-01';
  const last = lastDayOfMonth(month);
  const weeks = [];
  for (let start = monday(first); start <= last; start = shiftDay(start, 7)) {
    const end = shiftDay(start, 6);
    const from = start < first ? first : start;
    const to = end > last ? last : end;
    const label = from.slice(5).replace('-', '/') + ' – ' + to.slice(5).replace('-', '/');
    weeks.push({value: start, label, startDay: from, endDay: to});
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
  const selectedWeek = weeks.find(option => option.value === selected.week);
  const week = selectedWeek?.value || '';
  const startDay = selectedWeek?.startDay || (month ? month + '-01' : year && year + '-01-01');
  const endDay = selectedWeek?.endDay || (month ? lastDayOfMonth(month) : year && year + '-12-31');
  return {year, month, week, years, months, weeks, startDay, endDay};
}

export function plannedTaskIds(state, period) {
  if (!period.startDay) return null;
  const firstWeek = monday(period.startDay), lastWeek = monday(period.endDay);
  const includesWeek = week => firstWeek <= week && week <= lastWeek;
  const ids = new Set(state.plans.filter(plan => includesWeek(plan.week)).map(plan => plan.task_id));
  for (const [id, weeks] of Object.entries(state.projected_plan_weeks || {})) {
    if (weeks.some(includesWeek)) ids.add(id);
  }
  return ids;
}
