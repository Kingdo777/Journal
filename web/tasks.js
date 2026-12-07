import {plannedTaskIds, taskPeriod} from './task-period.js';
import {escapeHTML as esc, linkifyText} from './text-links.js';
import {MIN_DAY, MAX_DAY, clampDay, inRange, monday, shiftDay} from './date-range.js';

const dateBounds='min="'+MIN_DAY+'" max="'+MAX_DAY+'"';

const STATUS = {active: '进行中', paused: '挂起', dropped: '放弃', done: '完成'};
const KINDS = {short: '短期任务', long: '长期任务', ongoing: '常设任务', recurring: '周期任务'};
const ICON_PATH = {
  plus: '<path d="M12 5v14M5 12h14"/>',
  pin: '<path d="m16 3 5 5-3 1-4 4v3l-2 2-6-6 2-2h3l4-4zM9 15l-6 6"/>',
  archive: '<path d="M3 7h7l2 2h9v10H3zM3 7V5h7l2 2"/>',
  arrow: '<path d="m9 6 6 6-6 6"/>',
  down: '<path d="m6 9 6 6 6-6"/>',
  edit: '<path d="m14 5 5 5M4 20l5-1L20 8l-4-4L5 15z"/>',
  filter: '<path d="M3 6h18M6 12h12M9 18h6"/>',
  search: '<circle cx="10" cy="10" r="6"/><path d="m15 15 5 5"/>',
  file: '<path d="M6 3h8l4 4v14H6zM14 3v5h4"/>',
  clip: '<path d="m8 14 6-6a2 2 0 0 1 3 3l-8 8a4 4 0 0 1-6-6l9-9a5 5 0 0 1 7 7l-8 8"/>',
  calendar: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4M17 3v4M3 10h18"/>',
  ai: '<path d="m12 3 2 6 6 3-6 2-2 7-2-7-6-2 6-3z"/>',
  clock: '<circle cx="12" cy="12" r="8"/><path d="M12 7v5l3 2"/>',
  branch: '<path d="M6 4v12a3 3 0 0 0 3 3h9M6 9h8"/><circle cx="17" cy="9" r="2"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  check: '<path d="m4 12 5 5L20 6"/>'
};

function icon(key) {
  return '<svg class="tw-icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'+ICON_PATH[key]+'</svg>';
}
function shortDate(day) { return day ? day.slice(5).replace('-','.') : '—'; }
const taskTimeFormat=new Intl.DateTimeFormat('zh-CN',{
  timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',
  hour:'2-digit',minute:'2-digit',hourCycle:'h23'
});
function taskTimestamp(value) {
  if(!value)return '未记录';
  const date=new Date(value);
  if(Number.isNaN(date.getTime()))return '未记录';
  return '<time datetime="'+date.toISOString()+'" title="北京时间">'+taskTimeFormat.format(date).replaceAll('/','-')+'</time>';
}
export function taskTimes(task) {
  let completion='';
  if(task.kind==='short' || task.kind==='long'){
    let value='待完成';
    if(task.status==='done')value=taskTimestamp(task.completed_at);
    if(task.status==='dropped')value='未完成';
    completion='<span>完成时间 '+value+'</span>';
  }
  return '<span class="tw-task-times" data-task-id="'+esc(task.id)+'"><span>创建时间 '+taskTimestamp(task.created_at)+'</span>'+completion+'</span>';
}
function option(value, label, selected) {
  return '<option value="'+esc(value)+'"'+(String(value)===String(selected)?' selected':'')+'>'+esc(label)+'</option>';
}
function statusBadge(status) {
  return '<span class="tw-status tw-status-'+esc(status)+'"><i></i>'+esc(STATUS[status] || status)+'</span>';
}
function allowedStatuses(task) {
  return ['ongoing','recurring'].includes(task?.kind) ? ['active','paused','dropped'] : Object.keys(STATUS);
}
function statusSelect(task,pendingStatus) {
  const status=pendingStatus||task.status;
  return '<label class="tw-statusmenu tw-status-'+esc(status)+'"><i></i><select aria-label="更改「'+esc(task.title)+'」的状态" data-tw-change="task-status" data-id="'+esc(task.id)+'"'+(pendingStatus?' disabled':'')+'>'+allowedStatuses(task).map(k=>option(k,STATUS[k],status)).join('')+'</select>'+icon('down')+'</label>';
}
function button(action, label, glyph, primary=false, extra='') {
  return '<button type="button" class="tw-btn'+(primary?' tw-primary':'')+'" data-tw="'+action+'" '+extra+'>'+(glyph?icon(glyph):'')+esc(label)+'</button>';
}
function itemButton(action,label,id) {
  return '<button type="button" class="tw-link" data-tw="'+action+'" data-id="'+esc(id)+'">'+esc(label)+'</button>';
}
function blank(title, detail, action='') {
  return '<div class="tw-blank"><span class="tw-blank-icon">'+icon('archive')+'</span><strong>'+esc(title)+'</strong><p>'+esc(detail)+'</p>'+action+'</div>';
}
function sections(items) {
  return items.map(item=>'<span class="tw-meta-item">'+esc(item)+'</span>').join('');
}
function taskPath(byId,id,stopAt=null) {
  const labels=[], seen=new Set();
  let current = byId.get(id);
  while(current && current.id!==stopAt && !seen.has(current.id)) {
    labels.unshift(current.title); seen.add(current.id);
    current = byId.get(current.parent_id);
  }
  return labels.join(' / ');
}
function descendants(tasks, id) {
  const children = new Map();
  for(const task of tasks) {
    if(!children.has(task.parent_id)) children.set(task.parent_id, []);
    children.get(task.parent_id).push(task.id);
  }
  const result=new Set(), stack=[id];
  while(stack.length) {
    const current=stack.pop();
    if(result.has(current)) continue;
    result.add(current);
    for(const child of children.get(current)||[]) stack.push(child);
  }
  return result;
}
function libraryOrder(a,b) {
  const aPinned=!a.parent_id && a.pinned, bPinned=!b.parent_id && b.pinned;
  return Number(Boolean(bPinned))-Number(Boolean(aPinned)) || b.created_at.localeCompare(a.created_at);
}
function taskOrder(tasks, compare=libraryOrder) {
  const rows=[], seen=new Set(), ordered=tasks.slice().sort(compare);
  const ids=new Set(tasks.map(task=>task.id)), children=new Map();
  for(const task of ordered) {
    if(!children.has(task.parent_id)) children.set(task.parent_id, []);
    children.get(task.parent_id).push(task);
  }
  function visit(task, depth, parentPath='') {
    if(seen.has(task.id)) return;
    seen.add(task.id);
    const path=parentPath?parentPath+' / '+task.title:task.title;
    rows.push({task,depth,path});
    for(const child of children.get(task.id)||[]) visit(child,depth+1,path);
  }
  ordered.filter(t=>!ids.has(t.parent_id)).forEach(t=>visit(t,0));
  ordered.forEach(t=>visit(t,0));
  return rows;
}
function includeTaskAncestors(ordered,ids) {
  // Children precede their parents when walking the task order backwards.
  for(let i=ordered.length-1;i>=0;i--){
    const {task,depth}=ordered[i];
    if(depth && ids.has(task.id))ids.add(task.parent_id);
  }
}
const taskLevels=[['task_root','一级任务'],['task_child','子任务'],['task_grandchild','二级子任务']];
function taskPickerFields() {
  return taskLevels.map(([name,label],level)=>selectField(name,label,'',level===0?'required':'',level>0)).join('');
}
function bindTaskPicker(form,tasks,eligibleIds,preferredId='') {
  const ordered=taskOrder(tasks,(a,b)=>a.title.localeCompare(b.title,'zh-CN'));
  const visible=new Set(eligibleIds);
  includeTaskAncestors(ordered,visible);
  const byParent=new Map(), branch=[];
  let initial=[];
  for(const {task,depth} of ordered){
    branch[depth]=task;
    if(!visible.has(task.id))continue;
    const level=Math.min(depth,taskLevels.length-1);
    const eligible=eligibleIds.has(task.id);
    if(level===taskLevels.length-1 && !eligible)continue;
    const parent=level?branch[level-1].id:null;
    if(!byParent.has(parent))byParent.set(parent,[]);
    // Older journals can have deeper tasks. Keep their exact IDs under the last picker.
    const name=branch.slice(level,depth+1).map(t=>t.title).join(' › ');
    byParent.get(parent).push({id:task.id,name:eligible?name:name+'（选择下级）'});
    if(task.id===preferredId && eligible)initial=branch.slice(0,level).map(t=>t.id).concat(task.id);
  }
  const fields=taskLevels.map(([name])=>form.elements[name]);
  function update(start,selection=[]){
    for(let i=start;i<fields.length;i++){
      const field=fields[i], parent=i?fields[i-1].value:null;
      const choices=byParent.get(parent)||[];
      const hidden=i>0 && !choices.length;
      field.closest('label').hidden=field.disabled=hidden;
      field.required=!hidden && !eligibleIds.has(parent);
      const prompt=field.required?'请选择'+taskLevels[i][1]:'使用上一级任务';
      field.innerHTML=hidden?'':option('',prompt,selection[i]||'')+
        choices.map(t=>option(t.id,t.name,selection[i])).join('');
    }
  }
  fields.forEach((field,i)=>{field.onchange=()=>update(i+1);});
  update(0,initial);
  return ()=>{
    const id=fields[2].value||fields[1].value||fields[0].value;
    return eligibleIds.has(id)?id:'';
  };
}

function canAddChild(task,byId) {
  if(!task || task.status!=='active')return false;
  if(!task.parent_id)return true;
  const root=byId.get(task.parent_id);
  return root?.status==='active' && !root.parent_id;
}

const expandedTasks=new Set();

function taskListHTML(ordered,included,collapsedMatches,pendingPins) {
  if(!included.size)return '<p class="tw-empty-filter">没有匹配的任务</p>';
  const roots=[], levels=[roots];
  for(const row of ordered){
    const siblings=levels[row.depth];
    // An unmatched ancestor passes matching descendants up to the nearest visible parent.
    if(!included.has(row.task.id)){levels[row.depth+1]=siblings;continue;}
    const children=[];
    siblings.push({row,children});
    levels[row.depth+1]=children;
  }

  function branch({row,children},level){
    const {task,path,depth}=row;
    const meta=[KINDS[task.kind],task.due?'截止 '+task.due:''].filter(Boolean).join(' · ');
    const id=esc(task.id), title=esc(task.title);
    const expanded=collapsedMatches ? !collapsedMatches.has(task.id) : expandedTasks.has(task.id);
    const groupId='tw-children-'+id;
    const toggle=children.length?'<button type="button" class="tw-tree-toggle" data-branch="'+id+'" aria-controls="'+groupId+'" aria-expanded="'+expanded+'" aria-label="'+(expanded?'收起':'展开')+'「'+title+'」的子任务">'+icon('arrow')+'</button>':'';
    const select='<button type="button" class="tw-tree-row" data-id="'+id+'" title="'+esc(path)+'">'+
      icon(depth?'branch':'archive')+'<span class="tw-row-copy"><strong>'+title+'</strong>'+taskTimes(task)+'<small>'+esc(meta)+'</small></span>'+statusBadge(task.status)+'</button>';
    const pinLabel=(task.pinned?'取消置顶':'置顶')+'「'+title+'」';
    const pin=task.parent_id?'':'<button type="button" class="tw-pin-toggle" data-pin="'+id+'" aria-pressed="'+Boolean(task.pinned)+'" title="'+pinLabel+'" aria-label="'+pinLabel+'"'+(pendingPins.has(task.id)?' disabled':'')+'>'+icon('pin')+'</button>';
    const group=children.length?'<div class="tw-tree-children" id="'+groupId+'"'+(expanded?'':' hidden')+'>'+children.map(child=>branch(child,level+1)).join('')+'</div>':'';
    return '<div class="tw-branch"><div class="tw-branch-head" style="--level:'+Math.min(4,level)+'">'+toggle+select+pin+'</div>'+group+'</div>';
  }
  return roots.map(root=>branch(root,0)).join('');
}

export function renderTasks(ctx) {
  const {tasks}=data(ctx);
  const header='<header class="tw-page-head"><div><h1>任务库</h1><p>'+tasks.length+' 项任务，<span class="tw-active-count">'+tasks.filter(t=>t.status==='active').length+'</span> 项进行中</p></div>'+button('new-task','新建任务','plus',true)+'</header>';
  const filters=ctx.taskFilters;
  const kindOptions=Object.entries(KINDS).map(([k,v])=>option(k,v,filters.kind)).join('');
  const statusOptions=Object.entries(STATUS).map(([k,v])=>option(k,v,filters.status)).join('');
  return '<section class="tw-page tw-library">'+header+'<div class="tw-workbench" data-detail="'+!!ctx.id+'">'+
    '<aside class="tw-tree" aria-label="任务列表"><div class="tw-library-tools">'+
    '<label class="tw-search">'+icon('search')+'<input type="search" id="tw-query" aria-label="搜索任务或子任务" placeholder="搜索任务或子任务" autocomplete="off" value="'+esc(filters.q)+'"></label>'+
    '<div class="tw-kind-filters"><select id="tw-kind" aria-label="任务类型">'+option('','全部类型',filters.kind)+kindOptions+'</select><select id="tw-state" aria-label="任务状态">'+option('','全部状态',filters.status)+statusOptions+'</select></div>'+
    '<fieldset class="tw-period-group"><legend class="tw-filter-caption">周计划归属</legend><div class="tw-period-filters">'+
    '<select id="tw-year" aria-label="计划年份"></select><select id="tw-month" aria-label="计划月份"></select><select id="tw-week" aria-label="计划周"></select></div></fieldset>'+
    '<div class="tw-results-bar" hidden><span class="tw-result-count" role="status"></span><button type="button" class="tw-link" id="tw-clear-library">清除筛选</button></div></div>'+
    '<div class="tw-tree-body"></div></aside><section class="tw-task-canvas" aria-label="任务详情">'+
    '<button class="tw-link tw-mobile-list" type="button">返回任务列表</button><div class="tw-task-content"></div></section></div></section>';
}

function fileLinks(ctx, files, download=false) {
  return (files||[]).map(file=>{
    const name=esc(file.name);
    const action=download?'download="'+name+'" title="下载附件"':'target="_blank" rel="noopener"';
    return '<a class="tw-file" href="'+esc(ctx.fileUrl(file.id))+'" '+action+'>'+icon('clip')+name+'</a>';
  }).join('');
}
function timelineDate(day, previous) {
  if(day===previous)return '';
  const year=day.slice(0,4)!==previous?.slice(0,4)?'<small>'+esc(day.slice(0,4))+'</small>':'';
  return '<time datetime="'+esc(day)+'" title="'+esc(day)+'">'+year+esc(shortDate(day))+'</time>';
}
function timelineNode(ctx,entry,dateLabel,source) {
  const files=fileLinks(ctx,entry.attachments);
  const details='<div class="tw-detail-text">'+linkifyText(entry.detail||entry.title)+'</div>'+
    (files?'<div class="tw-files">'+files+'</div>':'')+
    '<div class="tw-node-actions">'+itemButton('edit-entry','编辑',entry.id)+itemButton('edit-entry-ai','AI 编辑',entry.id)+'</div>';
  const nodeClass=entry.is_key?' tw-key-node':' tw-ordinary-node';
  const tag=entry.is_key?'<span class="entry-key-tag">关键进展</span>':'';
  const sourceTag=source?'<span class="tw-entry-source">'+icon('branch')+esc(source)+'</span>':'';
  return '<div class="tw-node'+nodeClass+'" data-day="'+esc(entry.day)+'" data-created="'+esc(entry.created_at)+'"><div class="tw-date">'+dateLabel+'</div><span class="tw-dot" aria-hidden="true"></span><details class="tw-node-detail" data-key="'+esc(entry.id)+'"><summary><span class="tw-entry-summary"><strong>'+tag+linkifyText(entry.title)+'</strong>'+sourceTag+'</span>'+icon('down')+'</summary><div class="tw-node-body">'+details+'</div></details></div>';
}

let previousTask;
let keyOnly=false;

function progressFeed(ctx,sources,period,dayFilter='',selectedIds=null) {
  const {plans,entries}=data(ctx);
  const sourceByPlan=new Map();
  for(const plan of plans){
    if(sources.has(plan.task_id) && (!selectedIds || selectedIds.has(plan.task_id))){
      sourceByPlan.set(plan.id,sources.get(plan.task_id));
    }
  }
  const items=entries.filter(entry=>sourceByPlan.has(entry.plan_id) && matchesTimelineDay(entry,period,dayFilter));
  if(!items.length){
    if(dayFilter)return blank('当天暂无已确认进展','可选择其他日期，或在此补记当天的工作。');
    if(period.startDay)return blank('所选时段暂无进展','可切换时段，或添加一条进展。');
    return blank('暂无进展记录','添加一条实际进展，即可在此查看。');
  }
  const visible=keyOnly?items.filter(entry=>entry.is_key):items;
  if(!visible.length)return blank('暂无关键进展','关闭「仅看关键进展」可查看该范围内的全部进展。');
  visible.sort((a,b)=>b.day.localeCompare(a.day)||b.created_at.localeCompare(a.created_at));
  const rows=visible.map((entry,index)=>{
    const prior=visible[index-1]?.day;
    const label=timelineDate(entry.day,prior);
    return timelineNode(ctx,entry,label,sourceByPlan.get(entry.plan_id));
  });
  return '<div class="tw-stream">'+rows.join('')+'</div>';
}
function matchesTimelineDay(entry,period,dayFilter) {
  return (!dayFilter || entry.day===dayFilter) && (!period.startDay || entry.day>=period.startDay)
    && (!period.endDay || entry.day<=period.endDay);
}
function taskDetail(ctx,task,period,byId,sources) {
  const {tasks}=data(ctx);
  if(previousTask!==task.id){keyOnly=false;previousTask=task.id;}
  const files=fileLinks(ctx,task.attachments,true);
  const info=task.detail||files?'<section class="tw-task-info"><h3>'+(task.detail?'任务详情':'任务附件')+'</h3>'+
    (task.detail?'<p class="tw-detail-text">'+linkifyText(task.detail)+'</p>':'')+
    (files?'<div class="tw-files">'+files+'</div>':'')+'</section>':'';
  return '<div class="tw-page-head"><div><div class="tw-title-line"><h2>'+esc(task.title)+'</h2>'+statusSelect(task)+'</div>'+taskTimes(task)+'<div class="tw-detail-meta">'+sections([KINDS[task.kind],...(task.due?['截止 '+task.due]:[]),...(task.parent_id?['上级 · '+taskPath(byId,task.parent_id)]:[]),...(task.kind==='recurring'&&task.repeat_days?['每 '+task.repeat_days+' 天一次']:[])])+'</div></div><div class="tw-actions">'+button('ai','AI 记录','ai',false,'data-id="'+esc(task.id)+'"')+button('new-entry','添加进展','plus',true,'data-id="'+esc(task.id)+'"')+'</div></div>'+
    info+'<div class="tw-timeline-top"><h2>进展时间线</h2><div class="tw-inline">'+itemButton('edit-task','任务设置',task.id)+itemButton('edit-task-ai','用 AI 编辑任务',task.id)+itemButton('new-child','添加子任务',task.id)+'</div></div>'+
    '<div class="tw-listtools tw-filters"><button type="button" id="tw-key-only" class="tw-btn" aria-pressed="'+keyOnly+'" aria-controls="tw-feed">'+icon('filter')+'仅看关键进展</button>'+(sources.size>1?'<select id="tw-subtask" aria-label="筛选子任务">'+option('','任务及全部子任务','')+tasks.filter(t=>t.id!==task.id && sources.has(t.id)).map(t=>option(t.id,sources.get(t.id))).join('')+'</select>':'')+'<label class="tw-date-filter">'+icon('calendar')+'<input type="date" id="tw-filter-day" min="'+(period.startDay||MIN_DAY)+'" max="'+(period.endDay||MAX_DAY)+'" aria-label="按工作日期定位"></label><button type="button" id="tw-clear-day" class="tw-link" hidden>清除筛选</button></div><div id="tw-feed">'+progressFeed(ctx,sources,period)+'</div>';
}

const emptyPlan = () => blank('本周还没有计划任务','选择进行中的任务或子任务，也可以新建任务加入本周计划。');

export function weeklyTaskTree(tasks,plans) {
  const byId=new Map(tasks.map(task=>[task.id,task]));
  const branches=new Map(), roots=[];
  function branchFor(task) {
    if(branches.has(task.id))return branches.get(task.id);
    const branch={task,children:[]};
    branches.set(task.id,branch);
    const parent=byId.get(task.parent_id);
    const siblings=parent?branchFor(parent).children:roots;
    siblings.push(branch);
    return branch;
  }
  for(const plan of plans)branchFor(byId.get(plan.task_id)).plan=plan;
  return roots;
}

export function renderTaskTree(branches,renderRow,expanded=null) {
  function renderBranch(branch) {
    const {task,children}=branch;
    const row=renderRow(branch);
    const disclosure=expanded?' id="week-children-'+esc(task.id)+'"'+(expanded.has(task.id)?'':' hidden'):'';
    const group=children.length?'<ul class="week-task-children" role="list" aria-label="'+esc(task.title)+'的子任务"'+disclosure+'>'+children.map(renderBranch).join('')+'</ul>':'';
    return '<li'+(children.length?' class="week-task-group"':'')+'>'+row+group+'</li>';
  }
  return branches.length?'<ul class="week-task-tree" role="list">'+branches.map(renderBranch).join('')+'</ul>':'';
}

const expandedWeeklyTasks=new Map();

function weeklyTaskList(ctx,week,pendingStatuses=new Map()) {
  const {tasks,plans,entries}=data(ctx);
  const weekly=plans.filter(plan=>plan.week===week);
  if(!weekly.length)return emptyPlan();
  if(!expandedWeeklyTasks.has(week))expandedWeeklyTasks.set(week,new Set());
  const expanded=expandedWeeklyTasks.get(week);
  const progressCounts=new Map();
  for(const entry of entries)progressCounts.set(entry.plan_id,(progressCounts.get(entry.plan_id)||0)+1);
  return renderTaskTree(weeklyTaskTree(tasks,weekly),({task,plan,children})=>{
    const heading=plan?itemButton('goto-task',task.title,task.id):esc(task.title);
    const toggle=children.length?'<button type="button" class="tw-tree-toggle" data-week-branch="'+esc(task.id)+
      '" aria-expanded="'+expanded.has(task.id)+'" aria-controls="week-children-'+esc(task.id)+'" aria-label="「'+esc(task.title)+'」的子任务">'+icon('arrow')+'</button>':'';
    const title='<div class="tw-plan-title">'+toggle+'<div>'+heading+taskTimes(task)+'</div></div>';
    return plan?'<div class="tw-plan-row">'+title+
      '<span class="tw-plan-count">'+(progressCounts.get(plan.id)||0)+' 条进展</span>'+
      statusSelect(task,pendingStatuses.get(task.id))+
      button('new-plan-entry','新增进展','plus',false,'data-id="'+esc(task.id)+'" aria-haspopup="dialog" aria-label="为「'+esc(task.title)+'」新增进展"')+'</div>':
      '<div class="tw-plan-parent">'+title+'</div>';
  },expanded);
}

export function renderPlan(ctx) {
  const week=selectedWeek(ctx);
  const start=clampDay(week), end=clampDay(shiftDay(week,6));
  return '<section class="tw-page"><div class="tw-page-head"><div><h1>周计划</h1><p>'+esc(start+' — '+end)+'</p></div>'+
    button('new-plan','添加周计划','plus',true)+'</div>'+
    '<div class="tw-plan-bar">'+button('prev-week','上一周','',false,start===MIN_DAY?'disabled':'')+'<input type="date" id="tw-plan-week" '+dateBounds+' aria-label="选择工作周" value="'+esc(start)+'">'+button('next-week','下一周','',false,end===MAX_DAY?'disabled':'')+itemButton('this-week','本周','')+'</div>'+
    '<div class="tw-plan-content tw-plan-list">'+weeklyTaskList(ctx,week)+'</div></section>';
}

function data(ctx) { return ctx.state; }
function submissionToken() {
  const bytes=crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes,byte=>byte.toString(16).padStart(2,'0')).join('');
}
function selectedWeek(ctx) { return monday(clampDay(ctx.day)||clampDay(ctx.today)); }
function message(error) { return error?.message||String(error); }
function focusEntry(id, ordinary) {
  if(!id)return;
  const toggle=document.getElementById('tw-key-only');
  if(ordinary && toggle?.getAttribute('aria-pressed')==='true')toggle.click();
  const node=document.querySelector('#tw-feed .tw-node-detail[data-key="'+CSS.escape(id)+'"]');
  if(node){
    node.open=true;
    node.scrollIntoView({block:'nearest'});
  }
}
async function refreshed(ctx, successText) {
  try {await ctx.refresh();ctx.toast(successText);}
  catch(error){ctx.toast(successText+'，刷新视图失败：'+message(error));}
}
function inputField(name,title,type,value='',props='') {
  if(type==='date')props=dateBounds+' '+props;
  return '<label class="tw-field"><span>'+esc(title)+'</span><input name="'+name+'" type="'+type+'" value="'+esc(value)+'" '+props+'></label>';
}
function selectField(name,title,options,props='',initiallyHidden=false) {
  return '<label class="tw-field"'+(initiallyHidden?' hidden':'')+'><span>'+esc(title)+'</span>'+
    '<select name="'+name+'"'+(initiallyHidden?' disabled':'')+' '+props+'>'+options+'</select></label>';
}
function taskDetailField(value='') {
  return '<label class="tw-field"><span>任务详情</span><textarea rows="3" name="detail">'+esc(value)+'</textarea></label>';
}
function attachmentField() {
  return '<div class="tw-field"><span>附件</span><div class="tw-files" data-filelist></div><label class="tw-upload">'+icon('clip')+' 添加图片或文件<input type="file" multiple name="upload"></label></div>';
}
function bindAttachments(ctx,form,existing) {
  const files=(existing||[]).slice();
  const list=form.querySelector('[data-filelist]'), input=form.elements.upload;
  function draw() {
    list.innerHTML=files.map((file,index)=>'<span class="tw-file">'+icon('file')+esc(file.name)+
      '<button type="button" aria-label="移除 '+esc(file.name)+'" data-remove="'+index+'">'+icon('close')+'</button></span>').join('');
  }
  input.onchange=()=>{
    files.push(...input.files);
    input.value='';
    draw();
  };
  list.onclick=event=>{
    const button=event.target.closest('[data-remove]');
    if(!button)return;
    files.splice(Number(button.dataset.remove),1);
    draw();
  };
  draw();
  return async ()=>{
    for(const [index,file] of files.entries()){
      if(!file.id)files[index]=await ctx.upload(file);
    }
    return files.slice();
  };
}
function parentFields() {
  return selectField('parent_root','所属一级任务（可选）','')+
    selectField('parent_child','所属二级任务（可选）','','',true);
}
function bindParentFields(form,tasks,editing=null,preferredParent=null) {
  const root=form.elements.parent_root, child=form.elements.parent_child;
  const byId=new Map(tasks.map(task=>[task.id,task]));
  const ordered=taskOrder(tasks,(a,b)=>a.title.localeCompare(b.title,'zh-CN'));
  const subtree=editing?descendants(tasks,editing.id):new Set();
  let height=0;
  if(editing){
    const depth=ordered.find(row=>row.task.id===editing.id).depth;
    for(const row of ordered){
      if(subtree.has(row.task.id))height=Math.max(height,row.depth-depth);
    }
  }
  const candidates=ordered.filter(({task,depth})=>!subtree.has(task.id)
    && depth+1+height<=2 && canAddChild(task,byId));
  const parentId=editing?editing.parent_id:preferredParent;
  const selected=candidates.find(row=>row.task.id===parentId)?.task;
  const initialRoot=selected?.parent_id||selected?.id||'';
  root.innerHTML=(height<=2 || !parentId?option('','作为一级任务',initialRoot):'')
    +candidates.filter(({task})=>!task.parent_id).map(({task})=>option(task.id,task.title,initialRoot)).join('');
  if(editing && parentId && !selected){
    // Keeping a historical parent is valid even if it can no longer accept children.
    root.insertAdjacentHTML('beforeend',option(parentId,'保留当前归属 · '+taskPath(byId,parentId),parentId));
    root.value=parentId;
  }
  function updateChildren(selectedChild='') {
    const children=candidates.filter(({task})=>task.parent_id && task.parent_id===root.value);
    child.innerHTML=children.length?option('','直接归入所选一级任务',selectedChild)
      +children.map(({task})=>option(task.id,task.title,selectedChild)).join(''):'';
    child.closest('label').hidden=child.disabled=!children.length;
  }
  root.onchange=()=>updateChildren();
  updateChildren(selected?.parent_id?selected.id:'');
  return ()=>child.value||root.value||null;
}
function formDialog(title, body, submitLabel, onSubmit) {
  const dialog=document.createElement('dialog');
  dialog.className='tw-dialog'; dialog.setAttribute('aria-label',title);
  dialog.innerHTML='<form class="tw-form"><header><h2>'+esc(title)+'</h2><button type="button" class="tw-iconbutton" data-dismiss aria-label="关闭">'+icon('close')+'</button></header><div class="tw-form-main">'+body+'<p class="tw-error" role="alert" hidden></p></div><footer><button type="button" class="tw-btn" data-dismiss>取消</button><button type="submit" class="tw-btn tw-primary">'+esc(submitLabel)+'</button></footer></form>';
  document.body.append(dialog);
  const form=dialog.querySelector('form'), submit=form.querySelector('[type=submit]'), error=form.querySelector('.tw-error');
  const fields=form.querySelector('.tw-form-main');
  let result=null, busy=false, resolveClosed;
  const closed = new Promise(resolve=>{resolveClosed=resolve;});
  function showError(value) { error.textContent=value; error.hidden=!value; }
  dialog.addEventListener('close',()=>{dialog.remove(); resolveClosed(result);},{once:true});
  dialog.addEventListener('cancel',ev=>{if(busy)ev.preventDefault();});
  dialog.querySelectorAll('[data-dismiss]').forEach(el=>el.onclick=()=>{if(!busy)dialog.close();});
  form.onsubmit=async ev=>{
    ev.preventDefault();
    if(busy||!form.reportValidity())return;
    busy=true; fields.inert=true; submit.disabled=true; submit.textContent='正在保存…'; showError('');
    try {
      result=await onSubmit(form);
      dialog.close();
    } catch(e) { showError(message(e)); }
    finally {busy=false;fields.inert=false;submit.disabled=false;submit.textContent=submitLabel;}
  };
  dialog.showModal();
  return {dialog,form,closed,showError};
}

export function openTask(ctx, task=null, parentId=null) {
  const {tasks}=data(ctx), editing=!!task?.id;
  const kind=task?.kind||'short';
  const body=inputField('title','任务名称','text',task?.title||'','required autofocus placeholder="例如，开发日报系统"')+
    taskDetailField(task?.detail)+
    '<div class="tw-form-grid">'+selectField('kind','任务类型',Object.entries(KINDS).map(([k,v])=>option(k,v,kind)).join(''))+
    inputField('due','截止日期（可选）','date',task?.due||'')+'</div>'+
    parentFields()+
    '<div class="tw-cycle-options" hidden><label class="tw-check"><input type="checkbox" name="auto_plan" '+(task?.auto_plan?'checked':'')+'> 到期自动加入周计划</label>'+
    '<fieldset class="tw-recurrence" hidden disabled><legend>周期规则</legend><div class="tw-form-grid">'+inputField('anchor','首次执行日期','date',task?.anchor||'','required')+inputField('repeat_days','每隔多少天执行','number',String(task?.repeat_days??''),'required min="1" step="1"')+'</div></fieldset></div>'+attachmentField();
  const {form,closed}=formDialog(editing?'编辑任务':parentId?'添加子任务':'新建任务',body,'保存任务',async f=>{
    const el=f.elements, kind=el.kind.value;
    const payload={title:el.title.value.trim(),detail:el.detail.value.trim(),kind,parent_id:selectedParent(),due:el.due.value||null};
    if(!payload.title)throw Error('请输入任务名称。');
    if(editing)Object.assign(payload,{id:task.id,expected_updated_at:task.updated_at});
    if(kind==='recurring'){
      payload.auto_plan=el.auto_plan.checked;
      if(payload.auto_plan)Object.assign(payload,{repeat_days:Number(el.repeat_days.value),anchor:el.anchor.value});
    }
    payload.attachments=await saveAttachments();
    const res=await ctx.api('task.save',payload);await refreshed(ctx,editing?'任务已更新':'任务已创建');return res;
  });
  const saveAttachments=bindAttachments(ctx,form,task?.attachments);
  const selectedParent=bindParentFields(form,tasks,task,parentId);
  function update() {
    const {kind,auto_plan}=form.elements, recurring=kind.value==='recurring';
    const rules=form.querySelector('.tw-recurrence');
    form.querySelector('.tw-cycle-options').hidden=!recurring;
    auto_plan.disabled=!recurring;
    rules.hidden=rules.disabled=!recurring||!auto_plan.checked;
  }
  form.elements.kind.onchange=update;
  form.elements.auto_plan.onchange=update;
  update();
  return closed;
}

export function openPlan(ctx) {
  const {tasks,plans}=data(ctx), week=selectedWeek(ctx);
  const joined=new Set(plans.filter(p=>p.week===week).map(p=>p.task_id));
  const eligible=new Set(tasks.filter(t=>t.status==='active'&&!joined.has(t.id)).map(t=>t.id));
  const hasChoices=eligible.size>0;
  const mode=hasChoices?'<div class="tw-plan-mode" role="group" aria-label="添加方式">'+
    '<label><input type="radio" name="mode" value="existing" checked> 选择已有任务</label>'+
    '<label><input type="radio" name="mode" value="create"> 新建任务</label></div>':'';
  const select=hasChoices?'<fieldset class="tw-plan-fields" data-existing-task>'+taskPickerFields()+'</fieldset>':'';
  const create='<fieldset class="tw-plan-fields" data-create-task'+(hasChoices?' disabled hidden':'')+'>'+
    inputField('title','新任务名称','text','','required')+
    taskDetailField()+
    selectField('kind','任务类型',Object.entries(KINDS).map(([k,v])=>option(k,v,'short')).join(''))+
    parentFields()+attachmentField()+'</fieldset>';
  const clientToken=submissionToken();
  const {form,closed}=formDialog(hasChoices?'添加任务':'新建任务并加入周计划',mode+select+create,'加入周计划',async f=>{
    const el=f.elements;
    const payload={week};
    if(hasChoices&&el.mode.value==='existing'){
      payload.task_id=selectedTask();
      if(!payload.task_id)throw Error('请选择要加入周计划的任务。');
    }else{
      const title=el.title.value.trim();
      if(!title)throw Error('请输入新任务名称。');
      payload.new_task={title,detail:el.detail.value.trim(),kind:el.kind.value,parent_id:selectedParent(),attachments:await saveAttachments()};
      payload.client_token=clientToken;
    }
    const result=await ctx.api('plan.save',payload);
    await refreshed(ctx,'已加入周计划');
    return result;
  });
  const saveAttachments=bindAttachments(ctx,form);
  const selectedParent=bindParentFields(form,tasks);
  const selectedTask=hasChoices?bindTaskPicker(form,tasks,eligible):null;
  if(hasChoices){
    const existing=form.querySelector('[data-existing-task]'), fresh=form.querySelector('[data-create-task]');
    for(const radio of form.elements.mode)radio.onchange=()=>{
      const create=form.elements.mode.value==='create';
      existing.hidden=existing.disabled=create;
      fresh.hidden=fresh.disabled=!create;
      (create?form.elements.title:form.elements.task_root).focus();
    };
  }
  return closed;
}

export function openEntry(ctx, entry=null, preferredTaskId=null, initial={}) {
  const editing=!!entry?.id, draft={...(entry||{}),...initial}, originalDay=draft.day||((ctx.page==='day')?ctx.day:null)||ctx.today;
  let state=data(ctx);
  const clientToken=submissionToken();
  const tasked=state.plans.find(p=>p.id===draft.plan_id)?.task_id||draft.task_id||preferredTaskId||'';
  const body=inputField('day','实际工作日期','date',originalDay,'required')+
    '<div class="tw-field-line">'+taskPickerFields()+
    '<button class="tw-link" type="button" data-form-newtask>新建任务</button></div>'+
    inputField('title','进展标题','text',draft.title||'','required placeholder="用一句话记录本次成果"')+
    '<label class="tw-check tw-key-check"><input name="is_key" type="checkbox"'+(draft.is_key?' checked':'')+'> 标为关键进展</label>'+
    '<label class="tw-field"><span>具体内容</span><textarea rows="4" name="detail" placeholder="可补充过程、结果或阻塞">'+esc(draft.detail||'')+'</textarea></label>'+
    attachmentField();
  const {dialog,form,closed,showError}=formDialog(editing?'编辑进展':'添加进展',body,editing?'保存修改':'保存进展',async f=>{
    const el=f.elements, task=selectedTask(), week=monday(el.day.value);
    if(!task)throw Error('请选择所属任务。');
    const selected=state.plans.find(p=>p.week===week&&p.task_id===task);
    if(!el.title.value.trim())throw Error('请填写进展标题。');
    const payload={task_id:task,day:el.day.value,title:el.title.value.trim(),detail:el.detail.value.trim(),is_key:el.is_key.checked,attachments:await saveAttachments(),source:draft.source||'manual',client_token:clientToken};
    if(selected)payload.plan_id=selected.id;
    if(editing)Object.assign(payload,{id:entry.id,expected_updated_at:entry.updated_at});
    const result=initial._submit?await initial._submit(payload):await ctx.saveEntry(payload);
    if(initial._afterSave) {
      try{await initial._afterSave(result);}catch(error){ctx.toast('进展已保存，'+message(error));}
    }
    ctx.toast(editing?'进展已更新':'进展已记录');
    if(ctx.page==='tasks' && ctx.isCurrent())focusEntry(result?.entry_id||result?.id,!payload.is_key);
    return result;
  });
  const el=form.elements;
  const saveAttachments=bindAttachments(ctx,form,draft.attachments);
  function taskSelection(wanted){
    const week=monday(clampDay(el.day.value)||clampDay(originalDay)||clampDay(ctx.today));
    const eligible=new Set(state.plans.filter(p=>p.week===week).map(p=>p.task_id));
    for(const task of state.tasks){
      if(task.status==='active')eligible.add(task.id);
    }
    return bindTaskPicker(form,state.tasks,eligible,wanted);
  }
  let selectedTask=taskSelection(tasked);
  el.day.onchange=()=>{selectedTask=taskSelection(selectedTask());};
  form.querySelector('[data-form-newtask]').onclick=async()=>{
    try{
      if(!el.day.reportValidity())return;
      const result=await openTask({...ctx,state});
      if(result?.id&&dialog.isConnected){
        state=await ctx.api('state',{day:el.day.value||originalDay});
        selectedTask=taskSelection(result.id);
      }
    }catch(e){showError(message(e));}
  };
  return closed;
}

export function bindTasks(ctx) {
  const page=document.querySelector('#view .tw-page');
  if(!page)return;
  const getTask=id=>data(ctx).tasks.find(t=>t.id===id);
  const getEntry=id=>data(ctx).entries.find(t=>t.id===id);
  const getPlan=id=>data(ctx).plans.find(p=>p.id===id);
  const actions={
    'goto-task':id=>ctx.go('task',{id,day:ctx.day}),
    'new-task':()=>openTask(ctx),
    'new-child':id=>openTask(ctx,null,id),
    'edit-task':id=>openTask(ctx,getTask(id)),
    'new-plan':()=>openPlan(ctx),
    'prev-week':()=>ctx.go('plan',{day:clampDay(shiftDay(selectedWeek(ctx),-7))}),
    'next-week':()=>ctx.go('plan',{day:clampDay(shiftDay(selectedWeek(ctx),7))}),
    'this-week':()=>ctx.go('plan',{day:clampDay(ctx.today)}),
    'new-plan-entry':id=>{
      const day=selectedWeek(ctx)===monday(ctx.today)?clampDay(ctx.today):ctx.day;
      return openEntry(ctx,null,id,{day});
    },
    'new-entry':id=>openEntry(ctx,null,id),
    'edit-entry':id=>openEntry(ctx,getEntry(id)),
    'ai':id=>ctx.openAssistant({taskId:id}),
    'edit-task-ai':id=>ctx.openAssistant({taskId:id,intent:'edit-task'}),
    'edit-entry-ai':id=>{const entry=getEntry(id);if(entry)ctx.openAssistant({taskId:getPlan(entry.plan_id)?.task_id,entryId:id,viewDay:entry.day});}
  };
  page.onclick=async ev=>{
    const b=ev.target.closest('[data-tw]');
    if(!b)return;
    try {await actions[b.dataset.tw]?.(b.dataset.id);}catch(e){ctx.toast(message(e));}
  };
  const pendingStatuses=new Map();
  const updateLibrary=page.querySelector('.tw-workbench')?bindLibrary(ctx,page,pendingStatuses):null;
  const week=page.querySelector('#tw-plan-week');
  if(week){
    ctx.onEntrySaved=()=>{
      page.querySelector('.tw-plan-content').innerHTML=weeklyTaskList(ctx,selectedWeek(ctx),pendingStatuses);
    };
    week.onchange=()=>{if(week.reportValidity()&&inRange(week.value))ctx.go('plan',{day:week.value});};
    page.querySelector('.tw-plan-content').onclick=ev=>{
      const toggle=ev.target.closest('[data-week-branch]');
      if(!toggle)return;
      const group=document.getElementById(toggle.getAttribute('aria-controls'));
      const expanded=expandedWeeklyTasks.get(selectedWeek(ctx));
      const open=group.hidden;
      if(open)expanded.add(toggle.dataset.weekBranch);
      else expanded.delete(toggle.dataset.weekBranch);
      group.hidden=!open;
      toggle.setAttribute('aria-expanded',String(open));
    };
  }
  page.onchange=async event=>{
    const control=event.target;
    if(control.dataset.twChange!=='task-status' || !ctx.isCurrent())return;
    const task=getTask(control.dataset.id), next=control.value;
    if(next===task.status || pendingStatuses.has(task.id))return;
    pendingStatuses.set(task.id,next);
    control.disabled=true;
    try{
      const thisWeek=monday(ctx.today);
      const hasSchedule=task.auto_plan || ctx.state.plans.some(plan=>plan.task_id===task.id && plan.week===thisWeek);
      const calendarChanged=hasSchedule && (task.status==='active')!==(next==='active');
      const payload={id:task.id,status:next,expected_updated_at:task.updated_at};
      if(calendarChanged)payload.calendar_day=ctx.day;
      const saved=await ctx.api('task.status',payload);
      if(!ctx.isCurrent())return;
      task.status=next;
      task.updated_at=saved.updated_at;
      task.completed_at=next==='done'?saved.updated_at:null;
      const timestamps=page.querySelectorAll('.tw-task-times[data-task-id="'+CSS.escape(task.id)+'"]');
      for(const node of timestamps)node.outerHTML=taskTimes(task);
      if(calendarChanged){
        ctx.state.plans=ctx.state.plans.filter(p=>p.task_id!==task.id).concat(saved.plans);
        if(ctx.state.projected_plan_weeks)ctx.state.projected_plan_weeks[task.id]=saved.projected_plan_weeks;
      }else{
        for(const plan of ctx.state.plans){
          if(plan.task_id!==task.id)continue;
          plan.status=next;
          if(plan.updated_at<saved.updated_at)plan.updated_at=saved.updated_at;
        }
      }
      if(updateLibrary){
        updateLibrary(task,calendarChanged);
      }else if(calendarChanged && !saved.plans.some(p=>p.week===selectedWeek(ctx))){
        page.querySelector('.tw-plan-content').innerHTML=weeklyTaskList(ctx,selectedWeek(ctx),pendingStatuses);
      }
      ctx.toast('状态已更新');
    }catch(error){ctx.toast(message(error));}
    finally{
      pendingStatuses.delete(task.id);
      const visible=page.querySelector('[data-tw-change="task-status"][data-id="'+CSS.escape(task.id)+'"]');
      if(visible){
        visible.disabled=false;
        visible.value=task.status;
        visible.parentElement.className='tw-statusmenu tw-status-'+task.status;
      }
    }
  };
}

function bindLibrary(ctx,page,pendingStatuses) {
  let ordered=taskOrder(ctx.state.tasks);
  const byId=new Map(ctx.state.tasks.map(task=>[task.id,task]));
  const collapsedMatches=new Set(), pendingPins=new Set();
  const workbench=page.querySelector('.tw-workbench'), list=page.querySelector('.tw-tree-body');
  const content=page.querySelector('.tw-task-content'), back=page.querySelector('.tw-mobile-list');
  const query=page.querySelector('#tw-query'), kind=page.querySelector('#tw-kind'), status=page.querySelector('#tw-state');
  const year=page.querySelector('#tw-year'), month=page.querySelector('#tw-month'), week=page.querySelector('#tw-week');
  const results=page.querySelector('.tw-results-bar'), clear=page.querySelector('#tw-clear-library'), count=page.querySelector('.tw-result-count');
  let current, filters, period, plannedIds, timeline, visibleIds;

  function updateChildAction(){
    const button=content.querySelector('[data-tw="new-child"]');
    if(button)button.hidden=!canAddChild(current,byId);
  }
  function showDetail(task,missing=false) {
    list.querySelector('[aria-current]')?.removeAttribute('aria-current');
    if(task)list.querySelector('[data-id="'+CSS.escape(task.id)+'"]')?.setAttribute('aria-current','true');
    if(task===current){timeline?.setPeriod(period);return;}
    current=task;
    timeline=null;
    if(task){
      const ids=descendants(ctx.state.tasks,task.id);
      const sources=new Map();
      for(const id of ids){
        const path=taskPath(byId,id,task.id);
        sources.set(id,path || (ids.size>1?'本任务':''));
      }
      content.innerHTML=taskDetail(ctx,task,period,byId,sources);
      updateChildAction();
      if(pendingStatuses.has(task.id)){
        const control=content.querySelector('[data-tw-change="task-status"]');
        control.value=pendingStatuses.get(task.id);
        control.disabled=true;
      }
      timeline=bindTimeline(ctx,content,sources,period);
    }else if(!ctx.state.tasks.length){
      content.innerHTML=blank('建立你的第一项任务','创建任务或子任务后，可将它加入周计划。');
    }else{
      content.innerHTML=missing?blank('找不到这项任务','请从任务列表选择其他任务。'):blank('没有匹配的任务','可调整或清除筛选条件。');
    }
  }

  function writeRoute(push=false) {
    const id=workbench.dataset.detail==='true'?current?.id:null;
    const url=ctx.nav('tasks',{id,day:ctx.day===ctx.today?null:ctx.day,...filters});
    if(location.hash!==url)history[push?'pushState':'replaceState'](history.state,'',url);
  }

  function periodOptions(select,label,options,value) {
    select.innerHTML=option('',label,value)+options.map(item=>option(item.value,item.label,value)).join('');
    select.disabled=!options.length;
  }

  function setExpanded(toggle,expanded) {
    const id=toggle.dataset.branch;
    const group=document.getElementById(toggle.getAttribute('aria-controls'));
    group.hidden=!expanded;
    toggle.setAttribute('aria-expanded',String(expanded));
    const title=toggle.nextElementSibling.querySelector('strong').textContent;
    toggle.setAttribute('aria-label',(expanded?'收起':'展开')+'「'+title+'」的子任务');
    if(results.hidden){
      if(expanded)expandedTasks.add(id);
      else expandedTasks.delete(id);
    }else{
      if(expanded)collapsedMatches.delete(id);
      else collapsedMatches.add(id);
    }
  }

  function drawList(){
    list.innerHTML=taskListHTML(ordered,visibleIds,results.hidden?null:collapsedMatches,pendingPins);
  }

  function filter(periodSelection,initial=false) {
    const nextPeriod=taskPeriod(periodSelection);
    if(nextPeriod.startDay!==period?.startDay || nextPeriod.endDay!==period?.endDay){
      plannedIds=plannedTaskIds(ctx.state,nextPeriod);
    }
    period=nextPeriod;
    periodOptions(year,'全部年份',period.years,period.year);
    periodOptions(month,'全部月份',period.months,period.month);
    periodOptions(week,'全部周',period.weeks,period.week);
    filters={q:query.value,kind:kind.value,status:status.value,year:period.year,month:period.month,week:period.week};
    collapsedMatches.clear();
    renderMatches(initial);
  }

  function renderMatches(initial=false) {
    const term=filters.q.trim().toLowerCase();
    const matches=ordered.filter(({task,path})=>(!plannedIds||plannedIds.has(task.id))
      && path.toLowerCase().includes(term) && (!filters.kind||task.kind===filters.kind)
      && (!filters.status||task.status===filters.status));
    visibleIds=new Set(matches.map(({task})=>task.id));
    if(period.year)includeTaskAncestors(ordered,visibleIds);
    results.hidden=!Object.values(filters).some(Boolean);
    count.textContent='找到 '+matches.length+' 项任务';
    drawList();
    const wanted=initial?ctx.id:current?.id;
    const missing=initial && wanted && !ctx.state.tasks.some(t=>t.id===wanted);
    const selectable=workbench.dataset.detail==='true' && visibleIds.has(wanted)?ordered:matches;
    const selected=selectable.find(row=>row.task.id===wanted) || (!missing && matches[0]);
    showDetail(selected?.task||null,missing);
    if(!selected && !missing)workbench.dataset.detail='false';
    if(!initial || (wanted && !missing && selected?.task.id!==wanted))writeRoute();
  }

  const apply=()=>filter({year:year.value,month:month.value,week:week.value});
  query.oninput=apply;
  kind.onchange=status.onchange=apply;
  year.onchange=()=>filter({year:year.value});
  month.onchange=()=>filter({year:year.value,month:month.value});
  week.onchange=apply;
  clear.onclick=()=>{query.value=kind.value=status.value='';filter({});query.focus();};
  list.onclick=async event=>{
    const pin=event.target.closest('.tw-pin-toggle');
    if(pin){
      const task=byId.get(pin.dataset.pin);
      if(!task || task.parent_id || pendingPins.has(task.id))return;
      pendingPins.add(task.id);
      pin.disabled=true;
      try{
        const saved=await ctx.api('task.pin',{id:task.id,pinned:!task.pinned,expected_updated_at:task.updated_at});
        Object.assign(task,saved);
        ordered=taskOrder(ctx.state.tasks);
      }catch(error){ctx.toast(message(error));}
      finally{
        pendingPins.delete(task.id);
        if(list.isConnected){
          const focused=document.activeElement;
          drawList();
          showDetail(current);
          if(focused===pin || focused===document.body){
            list.querySelector('[data-pin="'+CSS.escape(task.id)+'"]')?.focus({preventScroll:true});
          }
        }
      }
      return;
    }
    const toggle=event.target.closest('.tw-tree-toggle');
    if(toggle){
      setExpanded(toggle,toggle.getAttribute('aria-expanded')==='false');
      return;
    }
    const row=event.target.closest('.tw-tree-row');
    if(!row)return;
    workbench.dataset.detail='true';
    showDetail(ctx.state.tasks.find(task=>task.id===row.dataset.id));
    writeRoute(true);
    if(back.offsetWidth)back.focus();
  };
  back.onclick=()=>{
    workbench.dataset.detail='false';
    writeRoute(true);
    (list.querySelector('[aria-current]')||query).focus();
  };
  filter(ctx.taskFilters,true);
  const selectedRow=list.querySelector('[aria-current]');
  if(ctx.id && selectedRow){
    let hidden=selectedRow.closest('.tw-tree-children[hidden]');
    while(hidden){
      setExpanded(hidden.previousElementSibling.querySelector('.tw-tree-toggle'),true);
      hidden=hidden.parentElement.closest('.tw-tree-children[hidden]');
    }
  }
  if(ctx.id && selectedRow && list.clientHeight){
    const offset=selectedRow.getBoundingClientRect().bottom-list.getBoundingClientRect().bottom;
    if(offset>0)list.scrollTop+=offset;
  }
  if(ctx.focus){
    const entry=ctx.state.entries.find(e=>e.id===ctx.focus);
    if(entry)focusEntry(entry.id,!entry.is_key);
  }
  ctx.onEntrySaved=(entry,plan,newMembership)=>{
    if(newMembership && period.year){
      plannedIds=plannedTaskIds(ctx.state,period);
      renderMatches();
    }
    timeline?.updateEntry(entry,plan.task_id);
  };
  return (task,calendarChanged)=>{
    updateChildAction();
    page.querySelector('.tw-active-count').textContent=ctx.state.tasks.filter(t=>t.status==='active').length;
    if(calendarChanged && period.year)plannedIds=plannedTaskIds(ctx.state,period);
    if(filters.status || (calendarChanged && period.year)){
      renderMatches();
    }else{
      const badge=list.querySelector('[data-id="'+CSS.escape(task.id)+'"] .tw-status');
      if(badge)badge.outerHTML=statusBadge(task.status);
    }
  };
}

function bindTimeline(ctx,content,sources,period) {
  const date=content.querySelector('#tw-filter-day'), sub=content.querySelector('#tw-subtask');
  const reset=content.querySelector('#tw-clear-day'), toggle=content.querySelector('#tw-key-only');
  const update=()=>{
    const day=inRange(date.value)?date.value:'';
    const selectedIds=sub?.value?descendants(ctx.state.tasks,sub.value):null;
    content.querySelector('#tw-feed').innerHTML=progressFeed(ctx,sources,period,day,selectedIds);
    reset.hidden=!(sub?.value||date.value);
  };
  toggle.onclick=()=>{keyOnly=!keyOnly;toggle.setAttribute('aria-pressed',String(keyOnly));update();};
  date.onchange=()=>{if(date.reportValidity())update();};
  if(sub)sub.onchange=update;
  reset.onclick=()=>{date.value='';if(sub)sub.value='';update();};
  function setPeriod(next){
    if(next.startDay===period.startDay && next.endDay===period.endDay)return;
    period=next;
    date.min=period.startDay||MIN_DAY;
    date.max=period.endDay||MAX_DAY;
    if(date.value && (date.value<date.min || date.value>date.max))date.value='';
    update();
  }
  function updateDate(node){
    if(node)node.querySelector('.tw-date').innerHTML=timelineDate(node.dataset.day,node.previousElementSibling?.dataset.day);
  }
  function updateEntry(entry,taskId){
    const feed=content.querySelector('#tw-feed'), stream=feed.querySelector('.tw-stream');
    if(!stream){update();return;}
    const old=stream.querySelector('[data-key="'+CSS.escape(entry.id)+'"]')?.closest('.tw-node');
    const visible=sources.has(taskId) && (!sub?.value || descendants(ctx.state.tasks,sub.value).has(taskId))
      && matchesTimelineDay(entry,period,date.value) && (!keyOnly || entry.is_key);
    if(visible && old?.dataset.day===entry.day && old.dataset.created===entry.created_at){
      old.outerHTML=timelineNode(ctx,entry,timelineDate(entry.day,old.previousElementSibling?.dataset.day),sources.get(taskId));
      return;
    }
    if(old){
      const next=old.nextElementSibling;
      old.remove();
      updateDate(next);
    }
    if(!visible){
      if(!stream.childElementCount)update();
      return;
    }
    // Only the saved row and its date neighbours can change, even on long timelines.
    let next=stream.firstElementChild;
    while(next && (next.dataset.day>entry.day ||
      (next.dataset.day===entry.day && next.dataset.created>=entry.created_at)))next=next.nextElementSibling;
    const previous=next?next.previousElementSibling:stream.lastElementChild;
    const html=timelineNode(ctx,entry,timelineDate(entry.day,previous?.dataset.day),sources.get(taskId));
    if(next)next.insertAdjacentHTML('beforebegin',html);
    else stream.insertAdjacentHTML('beforeend',html);
    updateDate(next);
  }
  return {setPeriod,updateEntry};
}
