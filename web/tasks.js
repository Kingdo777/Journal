const STATUS = {active: '进行中', paused: '挂起', dropped: '放弃', done: '完成'};
const KINDS = {short: '短期任务', long: '长期任务', ongoing: '常设任务', recurring: '周期任务'};
const ORIGINS = {planned: '周初计划', added: '周中新增', carried: '上周延续', recurring: '周期执行'};
const ICON_PATH = {
  plus: '<path d="M12 5v14M5 12h14"/>',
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
function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
function localISO(date) {
  return date.getFullYear()+'-'+String(date.getMonth()+1).padStart(2,'0')+'-'+String(date.getDate()).padStart(2,'0');
}
function shiftDay(day, n) {
  const d = new Date(day+'T12:00:00');
  d.setDate(d.getDate()+n);
  return localISO(d);
}
function monday(day) {
  return shiftDay(day,-((new Date(day+'T12:00:00').getDay()+6)%7));
}
function shortDate(day) { return day ? day.slice(5).replace('-','.') : '—'; }
function option(value, label, selected) {
  return '<option value="'+esc(value)+'"'+(String(value)===String(selected)?' selected':'')+'>'+esc(label)+'</option>';
}
function statusBadge(status) {
  return '<span class="tw-status tw-status-'+esc(status)+'"><i></i>'+esc(STATUS[status] || status)+'</span>';
}
function allowedStatuses(task) {
  return ['ongoing','recurring'].includes(task?.kind) ? ['active','paused','dropped'] : Object.keys(STATUS);
}
function statusSelect(task, action, id) {
  return '<label class="tw-statusmenu tw-status-'+esc(task.status)+'"><i></i><select aria-label="更改状态" data-tw-change="'+action+'" data-id="'+esc(id)+'">'+allowedStatuses(task).map(k=>option(k,STATUS[k],task.status)).join('')+'</select>'+icon('down')+'</label>';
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
function taskPath(tasks,id) {
  const labels=[], seen=new Set();
  let current = tasks.find(t=>t.id===id);
  while(current&&!seen.has(current.id)) {
    labels.unshift(current.title); seen.add(current.id);
    current = tasks.find(t=>t.id===current.parent_id);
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
function taskOrder(tasks) {
  const rows=[], seen=new Set(), ordered=tasks.slice().sort((a,b)=>a.title.localeCompare(b.title,'zh-CN'));
  const ids=new Set(tasks.map(task=>task.id)), children=new Map();
  for(const task of ordered) {
    if(!children.has(task.parent_id)) children.set(task.parent_id, []);
    children.get(task.parent_id).push(task);
  }
  function visit(task, depth) {
    if(seen.has(task.id)) return;
    seen.add(task.id);
    rows.push({task,depth});
    for(const child of children.get(task.id)||[]) visit(child,depth+1);
  }
  ordered.filter(t=>!ids.has(t.parent_id)).forEach(t=>visit(t,0));
  ordered.forEach(t=>visit(t,0));
  return rows;
}
function taskChoices(tasks,selected) {
  return taskOrder(tasks).map(({task,depth})=>option(task.id,'　'.repeat(depth)+task.title,selected)).join('');
}

export function renderTasks(ctx) {
  const {tasks}=data(ctx);
  const rows=taskOrder(tasks);
  return '<section class="tw-page"><div class="tw-page-head"><div><h1>任务库</h1><p>'+tasks.length+' 项任务，'+tasks.filter(t=>t.status==='active').length+' 项进行中</p></div>'+button('new-task','新建任务','plus',true)+'</div>'+
    (tasks.length?'<div class="tw-listtools"><label class="tw-search">'+icon('search')+'<input id="tw-query" placeholder="搜索任务或子任务" autocomplete="off"></label><select aria-label="按类型筛选" id="tw-kind">'+option('','全部类型','')+Object.entries(KINDS).map(([k,v])=>option(k,v)).join('')+'</select><select id="tw-state" aria-label="按状态筛选">'+option('','全部状态','')+Object.entries(STATUS).map(([k,v])=>option(k,v)).join('')+'</select></div>'+
    '<div class="tw-table-wrap"><table class="tw-table"><thead><tr><th>任务名称</th><th>类型</th><th>状态</th><th>截止日期</th></tr></thead><tbody>'+rows.map(({task,depth})=>'<tr data-task-row data-text="'+esc(taskPath(tasks,task.id).toLowerCase())+'" data-kind="'+esc(task.kind)+'" data-status="'+esc(task.status)+'"><td><button class="tw-task-name" data-tw="goto-task" data-id="'+esc(task.id)+'" style="--level:'+Math.min(6,depth)+'">'+icon(depth?'branch':'archive')+esc(task.title)+'</button></td><td>'+esc(KINDS[task.kind])+'</td><td>'+statusBadge(task.status)+'</td><td class="tw-mono">'+esc(task.due||'—')+'</td></tr>').join('')+'</tbody></table></div><p class="tw-empty-filter" hidden>没有匹配的任务。</p>':blank('建立你的第一项任务','先创建任务或子任务，再为它安排本周目标。'))+'</section>';
}

function entryFiles(ctx, entry) {
  return (entry.attachments||[]).map(file=>'<a class="tw-file" href="'+esc(ctx.fileUrl(file.id))+'" target="_blank" rel="noopener">'+icon('clip')+esc(file.name)+'</a>').join('');
}
function eventFeed(ctx, task, ids, dayFilter='') {
  const {tasks,plans,entries,events}=data(ctx), byPlan=new Map(plans.map(p=>[p.id,p])), byTask=new Map(tasks.map(t=>[t.id,t]));
  const feed=[];
  for(const entry of entries) {
    const plan=byPlan.get(entry.plan_id);
    if(plan&&ids.has(plan.task_id)&&(!dayFilter||entry.day===dayFilter)) feed.push({kind:'entry',day:entry.day,stamp:entry.created_at||'',entry,plan});
  }
  for(const ev of events) {
    if(ids.has(ev.task_id)&&ev.before&&(!dayFilter||ev.day===dayFilter))feed.push({kind:'status',day:ev.day,stamp:ev.created_at||'',event:ev});
  }
  feed.sort((a,b)=>b.day.localeCompare(a.day)||String(b.stamp).localeCompare(String(a.stamp)));
  if(!feed.length) return blank(dayFilter?'当天暂无已确认进展':'暂无进展记录',dayFilter?'可选择其他日期，或在此补记当天的工作。':'为当前工作周添加一条实际进展，即可在此查看。');
  let lastDay='',lastYear='';
  return '<div class="tw-stream">'+feed.map(item=>{
    const newYear=lastYear!==item.day.slice(0,4), dayChanged=lastDay!==item.day;
    lastDay=item.day; lastYear=item.day.slice(0,4);
    let title='',sub='',details='',parentLabel='';
    if(item.kind==='entry') {
      const {entry,plan}=item;
      title=entry.title;
      parentLabel=byTask.get(plan.task_id)?.title;
      sub=plan.task_id!==task.id?parentLabel:'';
      details='<div class="tw-detail-text">'+esc(entry.detail||entry.title)+'</div><div class="tw-detail-meta">'+sections([...(sub?['子任务 · '+sub]:[]),'周目标 · '+plan.title,...(plan.occurrence?['执行期 · '+plan.occurrence]:[])])+'</div><div class="tw-files">'+entryFiles(ctx,entry)+'</div><div class="tw-node-actions">'+itemButton('edit-entry','编辑进展',entry.id)+itemButton('edit-entry-ai','用 AI 修改',entry.id)+itemButton('goto-day','查看当天日报',entry.day)+(entry.source==='codex'?itemButton('codex-source','查看 Codex 来源',entry.id):'')+'</div>';
    } else {
      const e=item.event, reopened=e.after==='active'&&['done','dropped'].includes(e.before);
      title=(e.task_id===task.id?'':(byTask.get(e.task_id)?.title||'子任务')+' · ')+(reopened?'重新开启任务':'状态变更');
      sub=STATUS[e.before]+' → '+STATUS[e.after];
      details='<div class="tw-detail-text">'+esc((byTask.get(e.task_id)?.title||task.title)+'：'+sub)+'</div>';
    }
    return '<div class="tw-node'+(item.kind==='status'?' tw-state-node':'')+'"><div class="tw-date">'+(dayChanged?'<time datetime="'+esc(item.day)+'" title="'+esc(item.day)+'">'+(newYear?'<small>'+esc(lastYear)+'</small>':'')+esc(shortDate(item.day))+'</time>':'')+'</div><span class="tw-dot" aria-hidden="true"></span><details class="tw-node-detail" data-key="'+esc(item.entry?.id||item.event?.id)+'"><summary><span><strong>'+esc(title)+'</strong>'+(sub?'<small>'+esc(sub)+'</small>':'')+'</span>'+icon('down')+'</summary><div class="tw-node-body">'+details+'</div></details></div>';
  }).join('')+'</div>';
}
export function renderTask(ctx) {
  const {tasks}=data(ctx), task=tasks.find(t=>t.id===taskId(ctx));
  if(!task)return '<section class="tw-page">'+blank('找不到这项任务','请返回任务库选择任务。',button('goto-tasks','返回任务库','archive'))+'</section>';
  const children=descendants(tasks,task.id); children.delete(task.id);
  const tree='<aside class="tw-tree"><div class="tw-tree-head">'+itemButton('goto-tasks','任务库','')+button('new-task','新建任务','plus')+'</div><div class="tw-tree-body">'+taskOrder(tasks).map(({task:t,depth})=>'<button class="tw-tree-row'+(t.id===task.id?' tw-current':'')+'" data-tw="goto-task" data-id="'+esc(t.id)+'" style="--level:'+Math.min(4,depth)+'" title="'+esc(taskPath(tasks,t.id))+'">'+icon(depth?'branch':'archive')+'<span>'+esc(t.title)+'</span></button>').join('')+'</div></aside>';
  return '<section class="tw-page tw-workbench">'+tree+'<div class="tw-task-canvas"><nav class="tw-crumb">'+itemButton('goto-tasks','任务库','')+icon('arrow')+'任务详情</nav><div class="tw-page-head"><div><div class="tw-title-line"><h1>'+esc(task.title)+'</h1>'+statusSelect(task,'task-status',task.id)+'</div><div class="tw-detail-meta">'+sections([KINDS[task.kind],...(task.due?['截止 '+task.due]:[]),...(task.parent_id?['上级 · '+taskPath(tasks,task.parent_id)]:[]),...(task.kind==='recurring'?['每 '+task.repeat_days+' 天一次']:[])])+'</div></div><div class="tw-actions">'+button('ai','AI 记录','ai',false,'data-id="'+esc(task.id)+'"')+button('new-entry','添加进展','plus',true,'data-id="'+esc(task.id)+'"')+'</div></div>'+
    '<div class="tw-timeline-top"><h2>进展时间线</h2><div class="tw-inline">'+itemButton('edit-task','任务设置',task.id)+itemButton('new-child','添加子任务',task.id)+'</div></div>'+
    '<div class="tw-listtools tw-filters">'+(children.size?'<select id="tw-subtask" aria-label="筛选子任务">'+option('','任务及全部子任务','')+tasks.filter(t=>children.has(t.id)).map(t=>option(t.id,taskPath(tasks,t.id))).join('')+'</select>':'')+'<label class="tw-date-filter">'+icon('calendar')+'<input type="date" id="tw-filter-day" aria-label="按工作日期定位"></label><button type="button" id="tw-clear-day" class="tw-link" hidden>清除筛选</button></div><div id="tw-feed">'+eventFeed(ctx,task,descendants(tasks,task.id))+'</div></div></section>';
}

export function renderPlan(ctx) {
  const {tasks,plans,entries}=data(ctx), week=selectedWeek(ctx), active=plans.filter(p=>p.week===week);
  const period=week+' — '+shiftDay(week,6);
  return '<section class="tw-page"><div class="tw-page-head"><div><h1>周计划</h1><p>'+esc(period)+'</p></div><div class="tw-actions">'+button('new-plan','添加周目标','plus',true)+'</div></div>'+
    '<div class="tw-plan-bar">'+button('prev-week','上一周','',false)+'<input type="date" id="tw-plan-week" aria-label="选择工作周" value="'+esc(week)+'">'+button('next-week','下一周','',false)+itemButton('this-week','本周','')+'</div>'+
    (active.length?'<div class="tw-goal-list">'+active.map(p=>{const task=tasks.find(t=>t.id===p.task_id);
      const count=entries.filter(e=>e.plan_id===p.id).length;
      return '<article class="tw-goal"><div class="tw-goal-main"><div class="tw-detail-meta">'+itemButton('goto-task',task?.title||'所属任务',p.task_id)+'<span>'+esc(ORIGINS[p.origin]||p.origin)+'</span></div><h3>'+esc(p.title)+'</h3><div class="tw-detail-meta">'+sections([...(p.due?['截止 '+p.due]:[]),...(p.occurrence?['执行期 '+p.occurrence]:[]),count+' 条进展'])+'</div></div><div class="tw-actions">'+statusSelect({status:p.status},'plan-status',p.id)+itemButton('edit-plan','编辑目标',p.id)+'</div></article>';}).join('')+'</div>':blank('本周还没有计划项',tasks.length?'从任务库中选择一项任务，写下本周要完成的目标。':'先创建任务，再安排这周的具体工作。',tasks.length?'':button('new-task','新建任务','plus')))+'</section>';
}

function data(ctx) { return ctx.state; }
function taskId(ctx) { return ctx.id; }
function selectedWeek(ctx) { return monday(ctx.day||ctx.today); }
function message(error) { return error?.message||String(error); }
function focusEntry(id) {
  if(!id)return;
  const nodes=document.querySelectorAll('#tw-feed .tw-node-detail');
  const node=Array.from(nodes).find(el=>el.dataset.key===id);
  if(node){node.open=true;node.scrollIntoView({block:'nearest'});}
}
async function refreshed(ctx, successText) {
  try {await ctx.refresh();ctx.toast(successText);}
  catch(error){ctx.toast(successText+'，刷新视图失败：'+message(error));}
}
function inputField(name,title,type,value='',props='') {
  return '<label class="tw-field"><span>'+esc(title)+'</span><input name="'+name+'" type="'+type+'" value="'+esc(value)+'" '+props+'></label>';
}
function selectField(name,title,options,props='') {
  return '<label class="tw-field"><span>'+esc(title)+'</span><select name="'+name+'" '+props+'>'+options+'</select></label>';
}
function formDialog(title, body, submitLabel, onSubmit) {
  const dialog=document.createElement('dialog');
  dialog.className='tw-dialog'; dialog.setAttribute('aria-label',title);
  dialog.innerHTML='<form class="tw-form"><header><h2>'+esc(title)+'</h2><button type="button" class="tw-iconbutton" data-dismiss aria-label="关闭">'+icon('close')+'</button></header><div class="tw-form-main">'+body+'<p class="tw-error" role="alert" hidden></p></div><footer><button type="button" class="tw-btn" data-dismiss>取消</button><button type="submit" class="tw-btn tw-primary">'+esc(submitLabel)+'</button></footer></form>';
  document.body.append(dialog);
  const form=dialog.querySelector('form'), submit=form.querySelector('[type=submit]'), error=form.querySelector('.tw-error');
  let result=null, busy=false, resolveClosed;
  const closed = new Promise(resolve=>{resolveClosed=resolve;});
  function showError(value) { error.textContent=value; error.hidden=!value; }
  dialog.addEventListener('close',()=>{dialog.remove(); resolveClosed(result);},{once:true});
  dialog.addEventListener('cancel',ev=>{if(busy)ev.preventDefault();});
  dialog.querySelectorAll('[data-dismiss]').forEach(el=>el.onclick=()=>{if(!busy)dialog.close();});
  form.onsubmit=async ev=>{
    ev.preventDefault();
    if(busy||!form.reportValidity())return;
    busy=true; submit.disabled=true; submit.textContent='正在保存…'; showError('');
    try {
      result=await onSubmit(form);
      dialog.close();
    } catch(e) { showError(message(e)); }
    finally {busy=false;submit.disabled=false;submit.textContent=submitLabel;}
  };
  dialog.showModal();
  return {dialog,form,closed,showError};
}

export function openTask(ctx, task=null, parentId=null) {
  const {tasks}=data(ctx), editing=!!task?.id;
  const excluded=editing?descendants(tasks,task.id):new Set();
  const available=tasks.filter(t=>!excluded.has(t.id));
  const kind=task?.kind||'short';
  const body=inputField('title','任务名称','text',task?.title||'','required autofocus placeholder="例如，开发日报系统"')+
    '<div class="tw-form-grid">'+selectField('kind','任务类型',Object.entries(KINDS).map(([k,v])=>option(k,v,kind)).join(''))+
    inputField('due','截止日期（可选）','date',task?.due||'')+'</div>'+
    selectField('parent_id','所属上级任务',option('','独立任务',task?.parent_id||parentId||'')+taskChoices(available,task?.parent_id||parentId))+
    '<fieldset class="tw-recurrence"><legend>周期规则</legend><div class="tw-form-grid">'+inputField('anchor','首次执行日期','date',task?.anchor||ctx.today)+inputField('repeat_days','每隔多少天执行','number',String(task?.repeat_days||7),'min="1" step="1"')+'</div><label class="tw-check"><input type="checkbox" name="auto_plan" '+(task?.auto_plan?'checked':'')+'> 到期自动加入周计划</label></fieldset>';
  const {form,closed}=formDialog(editing?'编辑任务':parentId?'添加子任务':'新建任务',body,'保存任务',async f=>{
    const el=f.elements, kind=el.kind.value;
    const payload={title:el.title.value.trim(),kind,parent_id:el.parent_id.value||null,due:el.due.value||null};
    if(!payload.title)throw Error('请输入任务名称。');
    if(editing)Object.assign(payload,{id:task.id,expected_updated_at:task.updated_at});
    if(kind==='recurring')Object.assign(payload,{repeat_days:Number(el.repeat_days.value),anchor:el.anchor.value,auto_plan:el.auto_plan.checked});
    const res=await ctx.api('task.save',payload);await refreshed(ctx,editing?'任务已更新':'任务已创建');return res;
  });
  function update() {
    const field=form.querySelector('.tw-recurrence'), show=form.elements.kind.value==='recurring';
    field.hidden=!show; field.disabled=!show;
    for(const key of ['repeat_days','anchor'])form.elements[key].required=show;
  }
  form.elements.kind.onchange=update; update(); return closed;
}

export function openPlan(ctx, plan=null, preferredTaskId=null, initialDay=null) {
  const editing=!!plan?.id, start=monday(plan?.week||initialDay||ctx.day||ctx.today);
  let tasks=data(ctx).tasks.slice();
  const body='<div class="tw-field-line">'+selectField('task_id','关联任务或子任务',option('','选择任务','')+taskChoices(tasks,plan?.task_id||preferredTaskId),'required '+(editing?'disabled':''))+
    (editing?'':'<button class="tw-link" type="button" data-form-newtask>新建任务</button>')+'</div>'+
    inputField('title','本周目标','text',plan?.title||'','required placeholder="这项任务本周要做到哪一步？"')+
    '<div class="tw-form-grid">'+inputField('week','所属周（周一）','date',start,'required '+(editing?'readonly':''))+inputField('due','目标截止日期（可选）','date',plan?.due||'')+'</div>'+
    '<div class="tw-occurrence">'+inputField('occurrence','本次执行日期（可选）','date',plan?.occurrence||'',editing?'readonly':'')+'</div>';
  const {form,closed,showError}=formDialog(editing?'编辑周目标':'添加周目标',body,'保存目标',async f=>{
    const el=f.elements, task=tasks.find(t=>t.id===el.task_id.value);
    if(!task)throw Error('请先选择一个任务。');
    const payload={title:el.title.value.trim(),task_id:task.id,week:monday(el.week.value),due:el.due.value||null};
    if(!payload.title)throw Error('请填写本周目标。');
    if(task.kind==='recurring'&&el.occurrence.value)payload.occurrence=el.occurrence.value;
    if(editing)Object.assign(payload,{id:plan.id,expected_updated_at:plan.updated_at});
    const res=await ctx.api('plan.save',payload);await refreshed(ctx,editing?'周目标已更新':'已加入周计划');return res;
  });
  const el=form.elements;
  function update() {form.querySelector('.tw-occurrence').hidden=tasks.find(t=>t.id===el.task_id.value)?.kind!=='recurring';}
  el.task_id.onchange=update; el.week.onchange=()=>{if(el.week.value)el.week.value=monday(el.week.value);};
  const add=form.querySelector('[data-form-newtask]');
  if(add)add.onclick=async()=>{
    try {
      const result=await openTask(ctx);
      if(result?.id){const state=await ctx.api('state',{day:el.week.value||start});tasks=state.tasks;el.task_id.innerHTML=option('','选择任务','')+taskChoices(tasks,result.id);update();}
    }catch(e){showError(message(e));}
  };
  update();return closed;
}

export function openEntry(ctx, entry=null, preferredTaskId=null, initial={}) {
  const editing=!!entry?.id, draft={...(entry||{}),...initial}, originalDay=draft.day||((ctx.page==='day')?ctx.day:null)||ctx.today;
  let state=data(ctx), plans=state.plans, request=0, planLoading=false;
  const files=(draft.attachments||[]).map(f=>({id:f.id,name:f.name})), pending=[];
  const clientToken=crypto.randomUUID();
  const tasked=preferredTaskId||state.plans.find(p=>p.id===draft.plan_id)?.task_id||'';
  const body='<div class="tw-form-grid">'+inputField('day','实际工作日期','date',originalDay,'required')+selectField('task_id','所属任务',option('','全部任务',tasked)+taskChoices(state.tasks,tasked))+'</div>'+
    '<div class="tw-field-line">'+selectField('plan_id','关联周计划项','','required')+'<button class="tw-link" type="button" data-form-plan>添加周目标</button></div>'+
    inputField('title','进展标题','text',draft.title||'','required placeholder="用一句话记录本次成果"')+
    '<label class="tw-field"><span>具体内容</span><textarea rows="4" name="detail" placeholder="可补充过程、结果或阻塞">'+esc(draft.detail||'')+'</textarea></label>'+
    '<div class="tw-field"><span>附件</span><div class="tw-files" data-filelist></div><label class="tw-upload">'+icon('clip')+' 添加图片或文件<input type="file" multiple name="upload"></label></div>';
  const {dialog,form,closed,showError}=formDialog(editing?'编辑进展':'添加进展',body,editing?'保存修改':'保存进展',async f=>{
    const el=f.elements, selected=plans.find(p=>p.id===el.plan_id.value);
    if(planLoading)throw Error('正在载入所选日期的周目标，请稍后保存。');
    if(!selected||selected.week!==monday(el.day.value))throw Error('请选择实际工作日期所属周的一项计划。');
    if(!el.title.value.trim())throw Error('请填写进展标题。');
    while(pending.length) {
      const saved=await ctx.upload(pending[0]);files.push({id:saved.id,name:saved.name});pending.shift();drawFiles();
    }
    const payload={plan_id:selected.id,day:el.day.value,title:el.title.value.trim(),detail:el.detail.value.trim(),attachments:files.slice(),source:draft.source||'manual',client_token:clientToken};
    if(editing)Object.assign(payload,{id:entry.id,expected_updated_at:entry.updated_at});
    const result=initial._submit?await initial._submit(payload):await ctx.api('entry.save',payload);
    if(initial._afterSave) {
      try{await initial._afterSave(result);}catch(error){ctx.toast('进展已保存，'+message(error));}
    }
    await refreshed(ctx,editing?'进展已更新':'进展已记录');
    if(ctx.page==='task')focusEntry(result?.entry_id||result?.id);
    return result;
  });
  const el=form.elements;
  function drawFiles() {
    const picker=form.querySelector('[data-filelist]');
    picker.innerHTML=[...files,...pending].map((f,i)=>'<span class="tw-file">'+icon('file')+esc(f.name)+'<button type="button" aria-label="移除 '+esc(f.name)+'" data-remove="'+i+'">'+icon('close')+'</button></span>').join('');
    picker.querySelectorAll('[data-remove]').forEach(b=>b.onclick=()=>{
      const i=Number(b.dataset.remove);
      if(i<files.length)files.splice(i,1);else pending.splice(i-files.length,1);
      drawFiles();
    });
  }
  function updatePlans(wanted) {
    const current=el.task_id.value, week=monday(el.day.value||originalDay);
    const ids=current?descendants(state.tasks,current):null;
    const choices=plans.filter(p=>p.week===week&&(!ids||ids.has(p.task_id)));
    const chosen=choices.some(p=>p.id===wanted)?wanted:choices.length===1?choices[0].id:'';
    el.plan_id.innerHTML=option('',choices.length?'选择本周计划项':'这个范围还没有周目标',chosen)+choices.map(p=>option(p.id,(current===p.task_id?'':(state.tasks.find(t=>t.id===p.task_id)?.title||'任务')+' · ')+p.title,chosen)).join('');
  }
  async function loadPlans(wanted) {
    const day=el.day.value;
    if(!day)return;
    const token=++request;
    planLoading=true; el.plan_id.disabled=true;
    try {
      const response=await ctx.api('state',{day});
      if(token!==request||!dialog.isConnected)return;
      state=response;plans=response.plans;
      const selected=el.task_id.value;
      el.task_id.innerHTML=option('','全部任务',selected)+taskChoices(state.tasks,selected);
      updatePlans(wanted);showError('');
    }catch(e){if(token===request)showError(message(e));}
    finally {if(token===request){planLoading=false;el.plan_id.disabled=false;}}
  }
  el.upload.onchange=()=>{pending.push(...el.upload.files);el.upload.value='';drawFiles();};
  el.task_id.onchange=()=>updatePlans('');
  el.day.onchange=()=>loadPlans(el.plan_id.value);
  form.querySelector('[data-form-plan]').onclick=async()=>{
    try{
      const result=await openPlan(ctx,null,el.task_id.value||null,el.day.value||originalDay);
      if(result?.id){el.task_id.value='';await loadPlans(result.id);}
    }catch(e){showError(message(e));}
  };
  drawFiles();updatePlans(draft.plan_id);
  if(monday(originalDay)!==selectedWeek(ctx)||!plans.some(p=>p.week===monday(originalDay)))loadPlans(draft.plan_id);
  return closed;
}

export function bindTasks(ctx) {
  const page=document.querySelector('#view .tw-page');
  if(!page)return;
  const getTask=id=>data(ctx).tasks.find(t=>t.id===id);
  const getEntry=id=>data(ctx).entries.find(t=>t.id===id);
  const getPlan=id=>data(ctx).plans.find(p=>p.id===id);
  async function showSource(id) {
    const source=await ctx.api('collector.source',{entry_id:id});
    const dl=document.createElement('dialog');
    dl.className='tw-dialog';dl.setAttribute('aria-label','Codex 来源');
    dl.innerHTML='<div class="tw-form"><header><h2>Codex 来源</h2><button type="button" class="tw-iconbutton" aria-label="关闭">'+icon('close')+'</button></header><div class="tw-form-main"><div class="tw-detail-meta"></div><p class="tw-detail-text"></p></div></div>';
    dl.querySelector('.tw-detail-meta').textContent=[source.project,source.day,source.session_id,source.native_turn_id].filter(Boolean).join(' · ');
    dl.querySelector('p').textContent=source.raw||'暂无来源正文。';
    dl.querySelector('button').onclick=()=>dl.close();dl.addEventListener('close',()=>dl.remove(),{once:true});
    document.body.append(dl);dl.showModal();
  }
  const actions={
    'goto-task':id=>ctx.go('task',{id,day:ctx.day}),
    'goto-tasks':()=>ctx.go('tasks'),
    'goto-day':id=>ctx.go('day',{day:id}),
    'new-task':()=>openTask(ctx),
    'new-child':id=>openTask(ctx,null,id),
    'edit-task':id=>openTask(ctx,getTask(id)),
    'new-plan':()=>openPlan(ctx),
    'edit-plan':id=>openPlan(ctx,getPlan(id)),
    'prev-week':()=>ctx.go('plan',{day:shiftDay(selectedWeek(ctx),-7)}),
    'next-week':()=>ctx.go('plan',{day:shiftDay(selectedWeek(ctx),7)}),
    'this-week':()=>ctx.go('plan',{day:ctx.today}),
    'new-entry':id=>openEntry(ctx,null,id),
    'edit-entry':id=>openEntry(ctx,getEntry(id)),
    'ai':id=>ctx.openAssistant({taskId:id}),
    'edit-entry-ai':id=>{const entry=getEntry(id);if(entry)ctx.openAssistant({taskId:getPlan(entry.plan_id)?.task_id,entryId:id,viewDay:entry.day});},
    'codex-source':showSource
  };
  page.onclick=async ev=>{
    const b=ev.target.closest('[data-tw]');
    if(!b)return;
    try {await actions[b.dataset.tw]?.(b.dataset.id);}catch(e){ctx.toast(message(e));}
  };
  page.querySelectorAll('[data-tw-change]').forEach(el=>el.onchange=async()=>{
    const isTask=el.dataset.twChange==='task-status', rec=isTask?getTask(el.dataset.id):getPlan(el.dataset.id);
    try {
      el.disabled=true;await ctx.api(isTask?'task.status':'plan.status',{id:rec.id,status:el.value,expected_updated_at:rec.updated_at});await ctx.refresh();ctx.toast('状态已更新');
    }catch(e){el.value=rec.status;ctx.toast(message(e));}
    finally{el.disabled=false;}
  });
  const query=page.querySelector('#tw-query'), kind=page.querySelector('#tw-kind'), status=page.querySelector('#tw-state');
  if(query){
    const filter=()=>{
      let count=0;for(const tr of page.querySelectorAll('[data-task-row]')) {
        const show=tr.dataset.text.includes(query.value.toLowerCase().trim())&&(!kind.value||tr.dataset.kind===kind.value)&&(!status.value||tr.dataset.status===status.value);
        tr.hidden=!show;if(show)count++;
      }
      page.querySelector('.tw-empty-filter').hidden=count>0;
    };
    query.oninput=filter;kind.onchange=filter;status.onchange=filter;
  }
  const date=page.querySelector('#tw-filter-day'), sub=page.querySelector('#tw-subtask'), reset=page.querySelector('#tw-clear-day');
  if(date){
    const update=()=>{const task=getTask(taskId(ctx));page.querySelector('#tw-feed').innerHTML=eventFeed(ctx,task,descendants(data(ctx).tasks,sub?.value||task.id),date.value);reset.hidden=!(sub?.value||date.value);};
    date.onchange=update;if(sub)sub.onchange=update;reset.onclick=()=>{date.value='';if(sub)sub.value='';update();};
  }
  const week=page.querySelector('#tw-plan-week');
  if(week)week.onchange=()=>{if(week.value)ctx.go('plan',{day:week.value});};
  if(ctx.page==='task'&&ctx.focus)focusEntry(ctx.focus);
}
