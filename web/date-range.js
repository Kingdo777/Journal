export const MIN_YEAR = 2025;
export const MAX_YEAR = MIN_YEAR + 11;
export const MIN_DAY = MIN_YEAR + '-01-01';
export const MAX_DAY = MAX_YEAR + '-12-31';

export function clampDay(day) {
  if (typeof day !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(day)) return '';
  const date = new Date(day + 'T00:00:00Z');
  if (Number.isNaN(date.getTime()) || date.toISOString().slice(0, 10) !== day) return '';
  return day < MIN_DAY ? MIN_DAY : day > MAX_DAY ? MAX_DAY : day;
}

export function inRange(day) {
  return Boolean(day) && day === clampDay(day);
}

export function shiftDay(day, offset) {
  const date = new Date(day + 'T00:00:00Z');
  date.setUTCDate(date.getUTCDate() + offset);
  return date.toISOString().slice(0, 10);
}

export function monday(day) {
  const weekday = new Date(day + 'T00:00:00Z').getUTCDay();
  return shiftDay(day, -((weekday + 6) % 7));
}

export function calendarDay(day, calendarDays) {
  const special = calendarDays?.[day];
  if (special) return {...special, restDay: special.kind === 'holiday'};
  const weekday = new Date(day + 'T00:00:00Z').getUTCDay();
  const restDay = weekday === 0 || weekday === 6;
  return {restDay, kind: restDay ? 'weekend' : 'weekday', name: ''};
}
