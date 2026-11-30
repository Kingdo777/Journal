const periodNames = {day: '日报', week: '周报', month: '月报', year: '年报'};
const states = {active: '进行中', paused: '挂起', done: '完成', dropped: '放弃'};
let currentRender = 0;
const views = new Map();

function keyFor(period, day) {
    return period + '/' + day;
}

function nextDate(day, period, step) {
    const date = new Date(day + 'T12:00:00Z');
    if (period === 'year' || period === 'month') {
        const originalDay = date.getUTCDate();
        date.setUTCDate(1);
        if (period === 'year') date.setUTCFullYear(date.getUTCFullYear() + step);
        else date.setUTCMonth(date.getUTCMonth() + step);
        const lastDay = new Date(Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + 1, 0)).getUTCDate();
        date.setUTCDate(Math.min(originalDay, lastDay));
    } else {
        date.setUTCDate(date.getUTCDate() + step * (period === 'week' ? 7 : 1));
    }
    return date.toISOString().slice(0, 10);
}

function dateLabel(report) {
    if (report.period === 'day') return report.day;
    if (report.period === 'week') return report.start + ' — ' + report.end;
    return report.period === 'month' ? report.start.slice(0, 7) : report.start.slice(0, 4);
}

function bodyHTML(text, esc) {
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
        let safe = esc(value).replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
        return '<' + tag + ' class="' + cls + '">' + safe + '</' + tag + '>';
    }).join('');
}

function recordsHTML(ctx, report) {
    const esc = ctx.esc;
    if (!report.entries.length) {
        const isDay = report.period === 'day';
        return '<div class="rp-empty"><strong>' + (isDay ? '当天还没有进展' : '这段时间还没有进展') +
            '</strong><p>已确认的进展会按实际工作日期出现在这里。</p>' +
            (isDay ? '<button type="button" class="btn" data-rp="add">添加进展</button>' : '') + '</div>';
    }
    return '<div class="rp-records">' + report.entries.map(entry => {
        const attachments = entry.attachments.map(f => '<a class="rp-attachment" download href="' +
            esc(ctx.fileUrl(f.id)) + '">↧ ' + esc(f.name) + '</a>').join('');
        let action = '<button type="button" class="rp-link" data-rp-task="' + esc(entry.task_id) + '" data-rp-focus="' + esc(entry.id) + '" data-rp-workday="' + esc(entry.day) + '">任务时间线</button>';
        if (report.period === 'day') action += '<button type="button" class="rp-link" data-rp-edit="' + esc(entry.id) + '">编辑进展</button>';
        else action += '<button type="button" class="rp-link" data-rp-day="' + esc(entry.day) + '" data-rp-focus="' + esc(entry.id) + '">当天日报</button>';
        return '<details class="rp-record" data-rp-record="' + esc(entry.id) + '"><summary><span class="rp-date">' + esc(entry.day.slice(5)) +
            '</span><span class="rp-record-head"><strong>' + esc(entry.title) + '</strong><small>' +
            esc(entry.task_path) + '</small></span><span class="rp-chevron">⌄</span></summary>' +
            '<div class="rp-record-body"><p class="rp-planref">周目标 · ' + esc(entry.plan_title) +
            '</p>' + (entry.detail ? '<p class="rp-detail">' + esc(entry.detail) + '</p>' : '') +
            (attachments ? '<div class="rp-files">' + attachments + '</div>' : '') +
            '<div class="rp-actions">' + action + '</div></div></details>';
    }).join('') + '</div>';
}

function archiveDate(timestamp) {
    const date = new Date(timestamp);
    return Number.isNaN(date.getTime()) ? timestamp : date.toLocaleString('zh-CN', {hour12: false});
}

function archiveHTML(ctx, archives) {
    if (!archives.length) return '<p class="rp-side-empty">确认发送到工作助手后，可在这里查看当时的正文。</p>';
    return archives.map(archive => '<button type="button" class="rp-snapshot" data-rp-snapshot="' +
        ctx.esc(archive.id) + '"><strong>' + ctx.esc(archiveDate(archive.created_at)) +
        '</strong><span>查看当时的正文 ›</span></button>').join('');
}

function reportSectionTitle(period) {
    return period === 'day' ? '当天进展' : '关联进展';
}

function signal(report) {
    return JSON.stringify([report.markdown, report.entries.map(e => [e.id,e.updated_at])]);
}

export async function renderReport(ctx) {
    const page = ctx.page, day = ctx.day;
    const seq = ++currentRender;
    const report = await ctx.api('report.get', {period: page, day});
    const key = keyFor(page, day);
    const previous = views.get(key);
    const signature = signal(report);
    const state = {report, signature, polished: previous?.signature === signature ? previous.polished : null,
        selectedTab: ctx.focus ? 'entries' : previous?.selectedTab || (page === 'day' ? 'entries' : 'text')};
    if (seq === currentRender) {
        views.set(key, state);
        if (views.size > 32) views.delete(views.keys().next().value);
    }
    const esc = ctx.esc;
    const text = state.polished || report.markdown;
    const stats = report.stats;
    const isDaily = page === 'day';
    const hasModel = ctx.state?.settings?.report_profile || ctx.state?.settings?.chat_profile;
    const numbers = [['进展',stats.entries + ' 条'],['涉及主任务',stats.tasks + ' 项']];
    if (page === 'week') numbers.push(['周目标完成',report.plans.filter(p => p.status === 'done').length + ' / ' + report.plans.length]);
    if (page !== 'week' || stats.completed) numbers.push(['任务交付',stats.completed + ' 项']);
    numbers.push(['附件',stats.attachments + ' 个']);
    const periodUnit = {day:'天',week:'周',month:'月',year:'年'}[page];
    return '<section class="rp" data-report-key="' + esc(key) + '">' +
        '<header class="rp-heading"><h1>' + periodNames[page] + '</h1>' +
        '<div class="rp-actions">' +
        (isDaily ? '<button class="btn" type="button" data-rp="codex">Codex 草稿</button><button class="btn primary" type="button" data-rp="add">＋ 添加进展</button>' :
         '<button class="btn primary" type="button" data-rp="send">发送到助手</button>') + '</div></header>' +
        '<div class="rp-period"><div class="rp-date-navigation"><button class="rp-arrow" type="button" data-rp-move="-1" aria-label="上一' + periodUnit + '">‹</button>' +
        '<label class="rp-date-choice" title="选择日期"><span>' + esc(dateLabel(report)) + '</span>' +
        '<input type="date" data-rp-date value="' + esc(day) + '" aria-label="选择报告日期"></label>' +
        '<button class="rp-arrow" type="button" data-rp-move="1" aria-label="下一' + periodUnit + '">›</button></div>' +
        '<button type="button" class="rp-link" data-rp="today">' + (page === 'day' ? '今天' : '本' + periodUnit) + '</button></div>' +
        '<div class="rp-layout"><div class="rp-main"><div class="rp-tabs" role="tablist" aria-label="报告内容">' +
        (isDaily ? ['entries','text'] : ['text','entries']).map(tab => '<button role="tab" class="rp-tab" type="button" data-rp-tab="' +
            tab + '" aria-selected="' + (tab === state.selectedTab) + '">' + (tab === 'text' ? '报告正文' : reportSectionTitle(page) +
            ' <span>' + stats.entries + '</span>') + '</button>').join('') + '</div>' +
        '<div data-rp-panel="entries"' + (state.selectedTab === 'entries' ? '' : ' hidden') + '>' + recordsHTML(ctx,report) + '</div>' +
        '<div data-rp-panel="text"' + (state.selectedTab === 'text' ? '' : ' hidden') + '><div class="rp-toolbar"><span data-rp-mode>' + (state.polished ? '模型整理' : '按已确认记录汇总') +
        '</span>' + (hasModel ? '<button class="rp-link" type="button" data-rp="polish"' + (stats.entries ? '' : ' disabled title="有已确认进展后可用模型整理"') + '>用模型整理</button>' :
        '<button class="rp-link" type="button" data-rp="configure">配置报告模型</button>') +
        '<button class="rp-link" type="button" data-rp="original"' + (state.polished ? '' : ' hidden') + '>恢复原文</button></div>' +
        '<article class="rp-prose" data-rp-body>' + bodyHTML(text,esc) + '</article></div></div>' +
        '<aside class="rp-side"><section><h2>本期记录</h2><dl>' +
        numbers
            .map(([label,val]) => '<div><dt>' + label + '</dt><dd>' + esc(val) + '</dd></div>').join('') +
        '</dl></section><section><h2>报告操作</h2><div class="rp-tools">' +
        '<button type="button" class="rp-menu" data-rp="copy">复制正文</button><button type="button" class="rp-menu" data-rp="download">导出 Markdown</button>' +
        (isDaily ? '<button type="button" class="rp-menu" data-rp="send">发送到助手</button>' : '') +
        '</div></section><section><h2>已发送版本</h2><div data-rp-archives>' + archiveHTML(ctx,report.archives) +
        '</div></section></aside></div></section>';
}

function reportDialog(title, body, footer, ctx) {
    const dialog = document.createElement('dialog');
    dialog.className = 'rp-dialog';
    dialog.innerHTML = '<div class="rp-dialog-head"><h2>' + ctx.esc(title) +
        '</h2><button class="rp-close" type="button" data-rp-close aria-label="关闭">×</button></div>' +
        '<div class="rp-dialog-scroll">' + body + '</div><div class="rp-dialog-actions">' + footer + '</div>';
    document.body.appendChild(dialog);
    dialog.addEventListener('close', () => dialog.remove(), {once:true});
    dialog.querySelectorAll('[data-rp-close]').forEach(b => b.addEventListener('click',()=>dialog.close()));
    dialog.showModal();
    return dialog;
}

function downloadMarkdown(report, markdown) {
    const url = URL.createObjectURL(new Blob([markdown], {type:'text/markdown;charset=utf-8'}));
    const a = document.createElement('a');
    a.href = url; a.download = '工作' + periodNames[report.period] + '_' + report.start + '.md';
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function copyText(value) {
    if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(value); return;
    }
    const field = document.createElement('textarea');
    field.value = value; document.body.appendChild(field); field.select();
    const success = document.execCommand('copy'); field.remove();
    if (!success) throw new Error('当前浏览器未允许复制，可使用导出 Markdown。');
}

export function bindReport(ctx) {
    const root = document.querySelector('#view .rp[data-report-key]') || document.querySelector('.rp[data-report-key]');
    if (!root) return;
    const s = views.get(root.dataset.reportKey);
    if (!s) return;
    const r = s.report;
    const text = () => s.polished || r.markdown;
    const esc = ctx.esc;
    const $ = selector => root.querySelector(selector);
    const guard = f => async event => {
        try { await f(event); } catch (error) { ctx.toast(error.message || '操作失败'); }
    };
    function setBody() {
        $('[data-rp-body]').innerHTML = bodyHTML(text(),esc);
        $('[data-rp-mode]').textContent = s.polished ? '模型整理' : '按已确认记录汇总';
        $('[data-rp="original"]').hidden = !s.polished;
    }
    function confirmSend() {
        const frozen = text();
        const dialog = reportDialog('发送报告', '<p class="rp-recipient">发送至 · 当前工作助手</p>' +
            '<h3>' + esc(r.title) + '</h3><div class="rp-prose">' + bodyHTML(frozen,esc) + '</div>',
            '<button class="btn" type="button" data-rp-close>取消</button><button class="btn primary" type="button" data-rp-confirm>确认发送</button>', ctx);
        const requestId = crypto.randomUUID();
        const confirm = dialog.querySelector('[data-rp-confirm]');
        confirm.addEventListener('click', guard(async () => {
            if (confirm.disabled) return;
            confirm.disabled = true;
            try {
                const saved = await ctx.api('report.archive',{period:r.period,day:r.day,markdown:frozen,title:r.title,request_id:requestId});
                if (!r.archives.some(a=>a.id === saved.id)) r.archives.unshift(saved);
                if (root.isConnected) $('[data-rp-archives]').innerHTML = archiveHTML(ctx,r.archives);
                dialog.close();
                ctx.openAssistant({day:r.day,reportText:saved.markdown,reportTitle:saved.title});
            } finally { confirm.disabled = false; }
        }));
    }
    root.addEventListener('click',guard(async event => {
        const button = event.target.closest('button');
        if (!button) return;
        if (button.dataset.rpMove) return ctx.go(r.period,{day:nextDate(r.day,r.period,Number(button.dataset.rpMove))});
        if (button.dataset.rpDay) return ctx.go('day',{day:button.dataset.rpDay,focus:button.dataset.rpFocus});
        if (button.dataset.rpTask) return ctx.go('task',{id:button.dataset.rpTask, day:button.dataset.rpWorkday, focus:button.dataset.rpFocus});
        if (button.dataset.rpEdit) return ctx.openEntry(r.entries.find(e=>e.id === button.dataset.rpEdit));
        if (button.dataset.rpTab) {
            s.selectedTab = button.dataset.rpTab;
            root.querySelectorAll('[data-rp-panel]').forEach(el => { el.hidden = el.dataset.rpPanel !== s.selectedTab; });
            root.querySelectorAll('[data-rp-tab]').forEach(el => el.setAttribute('aria-selected',String(el.dataset.rpTab === s.selectedTab)));
            return;
        }
        if (button.dataset.rpSnapshot) {
            const saved = await ctx.api('report.snapshot',{id:button.dataset.rpSnapshot});
            reportDialog(saved.title, '<p class="rp-recipient">发送至工作助手 · ' + esc(archiveDate(saved.created_at)) +
                '</p><div class="rp-prose">' + bodyHTML(saved.markdown,esc) + '</div>',
                '<button type="button" class="btn" data-rp-close>关闭</button>',ctx);
            return;
        }
        switch (button.dataset.rp) {
            case 'today': return ctx.go(r.period,{day:ctx.today});
            case 'add': return ctx.openEntry(null,null,{day:r.day});
            case 'codex': return ctx.openAssistant({day:r.day,mode:'codex'});
            case 'configure': return ctx.go('settings');
            case 'original': s.polished = null; setBody(); break;
            case 'polish': {
                button.disabled = true; button.textContent = '正在整理…';
                try {
                    const output = await ctx.api('assistant.report',{period:r.period,day:r.day});
                    if (output.mode === 'offline' || output.mode === 'local') {
                        ctx.toast('当前显示按已确认记录生成的正文，可在设置中启用模型进行整理。');
                    } else if (output.markdown || output.text) {
                        s.polished = output.markdown || output.text;
                        if (root.isConnected) setBody();
                    }
                } finally { button.disabled = false; button.textContent = '用模型整理'; }
                break;
            }
            case 'copy': await copyText(text()); ctx.toast('报告正文已复制'); break;
            case 'download': downloadMarkdown(r,text()); break;
            case 'send': confirmSend(); break;
        }
    }));
    $('[data-rp-date]').addEventListener('change',e => {
        if (e.target.value) ctx.go(r.period,{day:e.target.value});
    });
    if (ctx.focus) {
        const record = Array.from(root.querySelectorAll('[data-rp-record]')).find(el => el.dataset.rpRecord === ctx.focus);
        if (record) {
            record.open = true;
            record.scrollIntoView({block:'nearest'});
        }
    }
}
