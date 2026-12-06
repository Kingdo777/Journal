import {MIN_YEAR, MAX_YEAR, inRange, calendarDay} from './date-range.js';

const periods = {week: '周报', month: '月报', year: '年报'};
const resetLabels = {week: '本周', month: '本月', year: '今年'};
const weekdays = ['一', '二', '三', '四', '五', '六', '日'];
let pendingFocus;

function iso(date) {
    return date.toISOString().slice(0, 10);
}

function fromISO(value) {
    return new Date(value + 'T00:00:00Z');
}

function calendarDate(year, month, day) {
    const date = new Date(0);
    date.setUTCFullYear(year, month, day);
    return date;
}

function addDays(date, step) {
    return calendarDate(date.getUTCFullYear(), date.getUTCMonth(), date.getUTCDate() + step);
}

// Keep the anchor day where it exists, including when switching out of a leap year.
function inMonth(date, year, month) {
    const last = calendarDate(year, month + 1, 0).getUTCDate();
    return calendarDate(year, month, Math.min(date.getUTCDate(), last));
}

function valid(date) {
    return inRange(iso(date));
}

function arrow(direction) {
    const points = {prev: '14 5 7 12 14 19', next: '9 5 16 12 9 19', down: '5 9 12 16 19 9'};
    return '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" aria-hidden="true"><polyline points="' +
        points[direction] + '" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>';
}

function dateKey(value, period) {
    return value.slice(0, period === 'year' ? 4 : period === 'month' ? 7 : 10);
}

function browseDate(date, period, step) {
    const year = date.getUTCFullYear(), month = date.getUTCMonth();
    if (period === 'month') return inMonth(date, year + step, month);
    return inMonth(date, year, month + step);
}

function mobileLabel(report) {
    if (report.period === 'year') return report.day.slice(0, 4) + '年';
    if (report.period === 'month') return report.day.slice(0, 4) + '年' + Number(report.day.slice(5, 7)) + '月';
    return report.start + ' 至 ' + report.end;
}

function panel(ctx, report, view, workDates) {
    const period = report.period, year = view.getUTCFullYear(), month = view.getUTCMonth();
    const monthGrid = period === 'week';
    const title = monthGrid ? year + '年' + (month + 1) + '月' :
        period === 'month' ? year + '年' : MIN_YEAR + ' — ' + MAX_YEAR;
    function browseButton(step, label) {
        return '<button type="button" class="rc-arrow" data-rc-step="' + step + '" aria-label="' + label +
            '"' + (valid(browseDate(view, period, step)) ? '' : ' disabled') + '>' +
            arrow(step < 0 ? 'prev' : 'next') + '</button>';
    }

    const dates = [];
    if (monthGrid) {
        const first = calendarDate(year, month, 1);
        const offset = (first.getUTCDay() + 6) % 7;
        const days = calendarDate(year, month + 1, 0).getUTCDate();
        const cells = Math.ceil((offset + days) / 7) * 7;
        for (let i = 0; i < cells; i++) dates.push(addDays(first, i - offset));
    } else if (period === 'month') {
        for (let i = 0; i < 12; i++) dates.push(calendarDate(year, i, 1));
    } else {
        for (let y = MIN_YEAR; y <= MAX_YEAR; y++) dates.push(calendarDate(y, 0, 1));
    }
    const selectedKey = dateKey(report.day, period);
    const tabStop = dates.find(d => valid(d) && dateKey(iso(d), period) === selectedKey) ||
        dates.find(d => valid(d) && (!monthGrid || d.getUTCMonth() === month));
    let hasWork = false;
    const cells = dates.map(date => {
        if (!valid(date)) return '<span></span>';
        const value = iso(date), key = dateKey(value, period);
        const isCurrent = key === dateKey(ctx.today, period);
        const isSelected = period === 'week' ? value >= report.start && value <= report.end : key === selectedKey;
        const other = monthGrid && date.getUTCMonth() !== month;
        const mark = workDates.has(key);
        if (mark) hasWork = true;
        const label = monthGrid ? date.getUTCDate() : period === 'month' ? (date.getUTCMonth() + 1) + '月' : date.getUTCFullYear();
        const suffix = period === 'year' ? '年' : period === 'month' ? '月' : '';
        const schedule = monthGrid ? calendarDay(value, ctx.state.calendar_days) : null;
        let badge = '', description = '', tooltip = '';
        if (schedule?.kind === 'holiday' || schedule?.kind === 'workday') {
            const holiday = schedule.kind === 'holiday';
            description = '，' + schedule.name + (holiday ? '放假' : '调休上班');
            tooltip = ' title="' + ctx.esc(value + description) + '"';
            badge = '<small aria-hidden="true" class="rc-schedule rc-' + schedule.kind + '">' + (holiday ? '休' : '班') + '</small>';
        }
        const weekend = schedule?.kind === 'weekend' ? ' rc-weekend' : '';
        return '<button type="button" class="rc-cell' + weekend + (other ? ' rc-other' : '') + (mark ? ' rc-marked' : '') +
            '" data-rc-cell="' + value + '"' + tooltip + ' aria-label="' + ctx.esc(key + suffix + description) + (mark ? '，有进展' : '') +
            '" aria-pressed="' + isSelected + '"' + (isCurrent ? ' aria-current="date"' : '') +
            ' tabindex="' + (date === tabStop ? 0 : -1) + '">' + label + badge + '</button>';
    }).join('');
    const daysOfWeek = monthGrid ? '<div class="rc-weekdays" aria-hidden="true">' +
        weekdays.map(d => '<span>' + d + '</span>').join('') + '</div>' : '';
    const heading = '<strong aria-live="polite">' + title + '</strong>';
    const navigation = period === 'year' ? heading :
        browseButton(-1, monthGrid ? '上个月' : '上一年') + heading + browseButton(1, monthGrid ? '下个月' : '下一年');
    const pendingSchedule = monthGrid && ctx.state.calendar_years && !ctx.state.calendar_years.includes(year)
        ? '<p class="rc-pending-schedule">' + year + ' 年仅标注法定节日，调休安排待收录。</p>' : '';
    return '<div class="rc-browse">' + navigation + '</div>' + daysOfWeek +
        '<div class="rc-grid rc-' + period + '" role="group" aria-label="' + title + '">' + cells + '</div>' + pendingSchedule +
        '<div class="rc-foot">' + (hasWork ? '<span class="rc-legend">有进展</span>' : '') +
        '<button type="button" class="rc-reset" data-rc-reset' + (inRange(ctx.today) ? '' : ' disabled') + '>' + resetLabels[period] + '</button></div>';
}

function activity(ctx, period) {
    return new Set(ctx.state.entries.map(entry => dateKey(entry.day, period)));
}

export function reportCalendar(ctx, report) {
    const modes = Object.entries(periods).map(([id, label]) =>
        '<button type="button" data-rc-period="' + id + '" aria-pressed="' + (id === report.period) + '">' + label + '</button>');
    return '<aside class="rc-calendar" aria-label="报告日历"><div class="rc-modes" role="group" aria-label="报告周期">' +
        modes.join('') + '</div><button type="button" class="rc-disclosure" data-rc-toggle aria-expanded="false" aria-controls="rc-panel">' +
        '<span>选择日期</span><strong>' + ctx.esc(mobileLabel(report)) + '</strong>' + arrow('down') + '</button>' +
        '<div id="rc-panel" class="rc-panel">' + panel(ctx, report, fromISO(report.day), activity(ctx, report.period)) + '</div></aside>';
}

export function bindReportCalendar(root, ctx, report) {
    const cal = root.querySelector('.rc-calendar'), body = cal.querySelector('.rc-panel');
    const period = report.period, anchor = fromISO(report.day), workDates = activity(ctx, period);
    let view = anchor;
    if (pendingFocus?.period === period && pendingFocus.day === report.day) {
        const target = cal.querySelector(pendingFocus.selector);
        (target?.getClientRects().length ? target : cal.querySelector('[data-rc-toggle]')).focus({preventScroll: true});
    }
    pendingFocus = null;
    function redraw() {
        body.innerHTML = panel(ctx, report, view, workDates);
    }
    cal.addEventListener('click', event => {
        const button = event.target.closest('button');
        if (!button || button.disabled) return;
        function select(nextPeriod, day, selector) {
            // A keyboard selection replaces this calendar along with the report.
            if (event.detail === 0) pendingFocus = {period: nextPeriod, day, selector};
            ctx.go(nextPeriod, {day});
        }
        if (button.hasAttribute('data-rc-toggle')) {
            const open = cal.classList.toggle('rc-open');
            button.setAttribute('aria-expanded', String(open));
        } else if (button.dataset.rcStep) {
            view = browseDate(view, period, Number(button.dataset.rcStep));
            redraw();
            body.querySelector('[data-rc-step="' + button.dataset.rcStep + '"]:not(:disabled)')?.focus({preventScroll: true});
        } else if (button.dataset.rcPeriod) {
            select(button.dataset.rcPeriod, report.day, '[data-rc-period="' + button.dataset.rcPeriod + '"]');
        } else if (button.hasAttribute('data-rc-reset')) {
            select(period, ctx.today, '[data-rc-reset]');
        } else if (button.dataset.rcCell) {
            let day = fromISO(button.dataset.rcCell);
            if (period === 'month') day = inMonth(anchor, day.getUTCFullYear(), day.getUTCMonth());
            if (period === 'year') day = inMonth(anchor, day.getUTCFullYear(), anchor.getUTCMonth());
            select(period, iso(day), '[data-rc-cell][tabindex="0"]');
        }
    });

    cal.addEventListener('keydown', event => {
        const cell = event.target.closest('[data-rc-cell]');
        if (!cell || event.altKey || event.ctrlKey || event.metaKey) return;
        const monthGrid = period === 'week';
        const columns = monthGrid ? 7 : 3;
        const steps = {ArrowRight: 1, ArrowLeft: -1, ArrowDown: columns, ArrowUp: -columns};
        if (!Object.hasOwn(steps, event.key)) return;
        event.preventDefault();
        const date = fromISO(cell.dataset.rcCell), step = steps[event.key];
        let next;
        if (monthGrid) next = addDays(date, step);
        else if (period === 'month') next = calendarDate(date.getUTCFullYear(), date.getUTCMonth() + step, 1);
        else next = calendarDate(date.getUTCFullYear() + step, 0, 1);
        if (!valid(next)) return;
        const selector = '[data-rc-cell="' + iso(next) + '"]';
        if (!body.querySelector(selector)) { view = next; redraw(); }
        body.querySelector('[data-rc-cell][tabindex="0"]').tabIndex = -1;
        const focus = body.querySelector(selector);
        focus.tabIndex = 0;
        focus.focus();
    });
}
