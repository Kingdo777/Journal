import {reportCalendar, bindReportCalendar} from './report-calendar.js';
import {linkifyText} from './text-links.js';

const periodNames = {day: '日报', week: '周报', month: '月报', year: '年报'};
let selectedTab = 'text';

function calendarDate(day) {
    const [year, month, date] = day.split('-').map(Number);
    return year + ' 年 ' + month + ' 月 ' + date + ' 日';
}

function dateLabel(report) {
    const [year, month] = report.start.split('-').map(Number);
    if (report.period === 'year') return year + ' 年';
    if (report.period === 'month') return year + ' 年 ' + month + ' 月';
    if (report.period === 'week') {
        const [endYear, endMonth, endDay] = report.end.split('-').map(Number);
        const end = year === endYear ? endMonth + ' 月 ' + endDay + ' 日' : calendarDate(report.end);
        return calendarDate(report.start) + ' — ' + end;
    }
    return calendarDate(report.day);
}

function bodyHTML(text) {
    return text.split(/\r?\n/).filter(line => line.trim() && !/^#\s/.test(line)).map(line => {
        let value = line.trim();
        const isChild = /^\s/.test(line);
        let tag = 'p', cls = '';
        if (/^#{2,3}\s+/.test(value)) {
            tag = value.startsWith('### ') ? 'h4' : 'h3';
            value = value.replace(/^#{2,3}\s+/, '');
        } else if (/^[-*]\s+/.test(value)) {
            cls = 'rp-bullet';
            value = value.slice(2);
        } else if (isChild) {
            cls = 'rp-note';
        }
        const safe = value.split(/\*\*([^*\n]+)\*\*/g).map((part, index) =>
            index % 2 ? '<strong>' + linkifyText(part) + '</strong>' : linkifyText(part)
        ).join('');
        return '<' + tag + ' class="' + cls + '">' + safe + '</' + tag + '>';
    }).join('');
}

function relatedTasks(report, state) {
    const related = new Map();
    const titles = new Map(state.tasks.map(task => [task.id, task.title]));
    function include({task_id, task_path}) {
        related.set(task_id, task_path || related.get(task_id) || titles.get(task_id) || '任务');
    }
    report.entries.forEach(include);
    for (const plan of report.plans) {
        if (report.period !== 'day' || plan.due === report.day || plan.occurrences.includes(report.day)) {
            include(plan);
        }
    }
    report.completions.forEach(include);
    report.reopened.forEach(include);
    for (const event of state.events) {
        if (event.before && event.day >= report.start && event.day <= report.end &&
            (event.after === 'paused' || event.after === 'dropped')) {
            include(event);
        }
    }
    if (report.period !== 'day') report.upcoming.forEach(include);
    return related;
}

function tasksHTML(tasks, ctx, report) {
    if (!tasks.size) return '<p class="rp-empty">本期暂无关联任务。</p>';
    const entry = ctx.focus && report.entries.find(row => row.id === ctx.focus);
    return '<ul class="rp-tasks">' + Array.from(tasks, ([id, name]) => {
        const focused = entry && entry.task_id === id;
        const href = ctx.nav('task', {id, day:focused ? entry.day : report.day, focus:focused ? entry.id : null});
        return '<li><a href="' + ctx.esc(href) + '"' + (focused ? ' data-rp-focus' : '') + '>' +
            ctx.esc(name) + '</a></li>';
    }).join('') + '</ul>';
}

function archivesHTML(archives, esc) {
    if (!archives.length) return '';
    return '<details class="rp-archives"><summary>已发送版本（' + archives.length + '）</summary>' +
        archives.map(archive => {
            const time = new Date(archive.created_at);
            const label = Number.isNaN(time.getTime()) ? archive.created_at : time.toLocaleString('zh-CN', {hour12:false});
            return '<details class="rp-archive" data-rp-archive="' + esc(archive.id) + '"><summary>' + esc(label) +
                '</summary><article class="rp-prose" aria-live="polite"></article></details>';
        }).join('') + '</details>';
}

export async function renderReport(ctx) {
    const report = await ctx.api('report.get', {period:ctx.page, day:ctx.day});
    ctx.report = report;
    const tasks = relatedTasks(report, ctx.state);
    const tab = ctx.focus ? 'tasks' : selectedTab;
    const tabs = [['text','报告正文'], ['tasks','关联任务']].map(([key,label]) =>
        '<button type="button" role="tab" id="rp-tab-' + key + '" aria-controls="rp-panel-' + key +
        '" aria-selected="' + (key === tab) + '" tabindex="' + (key === tab ? '0' : '-1') + '" data-rp-tab="' + key +
        '">' + label + (key === 'tasks' ? ' <span>' + tasks.size + '</span>' : '') + '</button>').join('');
    return '<section class="rp"><header class="rp-heading"><h1>工作报告</h1></header><div class="rp-layout">' +
        reportCalendar(ctx,report) + '<section class="rp-main" aria-labelledby="rp-title"><header class="rp-issue">' +
        '<h2 id="rp-title">工作' + periodNames[report.period] + '</h2><p>' + ctx.esc(dateLabel(report)) + '</p></header>' +
        '<div class="rp-tabs" role="tablist" aria-label="报告内容">' + tabs + '</div>' +
        '<div id="rp-panel-text" role="tabpanel" aria-labelledby="rp-tab-text"' + (tab === 'text' ? '' : ' hidden') +
        '><article class="rp-prose" data-rp-body>' + bodyHTML(report.markdown) + '</article>' +
        '<footer class="rp-tools"><button type="button" data-rp="copy">复制正文</button>' +
        '<button type="button" data-rp="download">导出 Markdown</button></footer>' + archivesHTML(report.archives,ctx.esc) + '</div>' +
        '<div id="rp-panel-tasks" role="tabpanel" aria-labelledby="rp-tab-tasks"' + (tab === 'tasks' ? '' : ' hidden') + '>' +
        tasksHTML(tasks,ctx,report) + '</div></section></div></section>';
}

async function copyText(value) {
    if (navigator.clipboard?.writeText) return navigator.clipboard.writeText(value);
    const field = document.createElement('textarea');
    field.readOnly = true;
    field.value = value;
    document.body.appendChild(field);
    field.select();
    const success = document.execCommand('copy');
    field.remove();
    if (!success) throw new Error('浏览器未允许复制，请使用导出 Markdown。');
}

function downloadMarkdown(report) {
    const url = URL.createObjectURL(new Blob([report.markdown], {type:'text/markdown;charset=utf-8'}));
    const a = document.createElement('a');
    a.href = url;
    a.download = '工作' + periodNames[report.period] + '_' + report.start + '.md';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function bindReport(ctx) {
    const root = document.querySelector('#view .rp');
    const report = ctx.report;
    bindReportCalendar(root,ctx,report);

    const tabs = [...root.querySelectorAll('[data-rp-tab]')];
    selectedTab = tabs.find(button => button.getAttribute('aria-selected') === 'true').dataset.rpTab;
    function select(tab) {
        selectedTab = tab.dataset.rpTab;
        for (const button of tabs) {
            const active = button === tab;
            button.setAttribute('aria-selected', String(active));
            button.tabIndex = active ? 0 : -1;
            root.querySelector('#' + button.getAttribute('aria-controls')).hidden = !active;
        }
    }
    for (const tab of tabs) {
        tab.onclick = () => select(tab);
        tab.onkeydown = e => {
            if (!['Home','End','ArrowLeft','ArrowRight'].includes(e.key)) return;
            e.preventDefault();
            const next = e.key === 'Home' ? tabs[0] : e.key === 'End' ? tabs[1] : tabs.find(t => t !== tab);
            select(next);
            next.focus();
        };
    }
    root.querySelector('[data-rp="copy"]').onclick = async () => {
        try { await copyText(report.markdown); ctx.toast('报告正文已复制'); }
        catch (error) { ctx.toast(error.message || '复制失败'); }
    };
    root.querySelector('[data-rp="download"]').onclick = () => downloadMarkdown(report);
    for (const archive of root.querySelectorAll('[data-rp-archive]')) {
        const body = archive.querySelector('article');
        archive.ontoggle = async () => {
            if (!archive.open || archive.dataset.loaded) return;
            archive.dataset.loaded = 'loading';
            body.textContent = '正在读取…';
            try {
                const snapshot = await ctx.api('report.snapshot', {id:archive.dataset.rpArchive});
                body.innerHTML = bodyHTML(snapshot.markdown);
                archive.dataset.loaded = 'true';
            } catch (error) {
                delete archive.dataset.loaded;
                body.textContent = error.message || '读取失败，请重新展开。';
            }
        };
    }
    root.querySelector('[data-rp-focus]')?.focus();
}
