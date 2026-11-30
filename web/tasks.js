const STATUS = {active: '进行中', paused: '挂起', dropped: '放弃', done: '完成'};
const KINDS = {short: '短期任务', long: '长期任务', ongoing: '常设任务', recurring: '周期任务'};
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
function taskOrder(tasks, compare=(a,b)=>b.created_at.localeCompare(a.created_at)) {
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
function taskChoices(tasks,selected,include=()=>true) {
  return taskOrder(tasks,(a,b)=>a.title.localeCompare(b.title,'zh-CN')).filter(({task})=>include(task))
    .map(({task,path})=>option(task.id,path,selected)).join('');
}

export function renderTasks(ctx) {
  const {tasks}=data(ctx);
  const rows=taskOrder(tasks);
  return '<section class="tw-page"><div class="tw-page-head"><div><h1>任务库</h1><p>'+tasks.length+' 项任务，'+tasks.filter(t=>t.status==='active').length+' 项进行中</p></div>'+button('new-task','新建任务','plus',true)+'</div>'+
    (tasks.length?'<div class="tw-listtools"><label class="tw-search">'+icon('search')+'<input id="tw-query" placeholder="搜索任务或子任务" autocomplete="off"></label><select aria-label="按类型筛选" id="tw-kind">'+option('','全部类型','')+Object.entries(KINDS).map(([k,v])=>option(k,v)).join('')+'</select><select id="tw-state" aria-label="按状态筛选">'+option('','全部状态','')+Object.entries(STATUS).map(([k,v])=>option(k,v)).join('')+'</select></div>'+
    '<div class="tw-table-wrap"><table class="tw-table"><thead><tr><th>任务名称</th><th>类型</th><th>状态</th><th>截止日期</th></tr></thead><tbody>'+rows.map(({task,depth})=>'<tr data-task-row data-text="'+esc(taskPath(tasks,task.id).toLowerCase())+'" data-kind="'+esc(task.kind)+'" data-status="'+esc(task.status)+'"><td><button class="tw-task-name" data-tw="goto-task" data-id="'+esc(task.id)+'" style="--level:'+Math.min(6,depth)+'">'+icon(depth?'branch':'archive')+esc(task.title)+'</button></td><td>'+esc(KINDS[task.kind])+'</td><td>'+statusBadge(task.status)+'</td><td class="tw-mono">'+esc(task.due||'—')+'</td></tr>').join('')+'</tbody></table></div><p class="tw-empty-filter" hidden>没有匹配的任务。</p>':blank('建立你的第一项任务','创建任务或子任务后，可将它加入周计划。'))+'</section>';
}

function entryFiles(ctx, entry) {
  return (entry.attachments||[]).map(file=>'<a class="tw-file" href="'+esc(ctx.fileUrl(file.id))+'" target="_blank" rel="noopener">'+icon('clip')+esc(file.name)+'</a>').join('');
}
function timelineDate(day, showYear) {
  const year=showYear?'<small>'+esc(day.slice(0,4))+'</small>':'';
  return '<time datetime="'+esc(day)+'" title="'+esc(day)+'">'+year+esc(shortDate(day))+'</time>';
}
function timelineNode(ctx,task,byTask,item,dateLabel) {
  const {entry,event}=item;
  let title,statusChange,details;
  if(entry) {
    title=entry.title;
    const files=entryFiles(ctx,entry);
    details='<div class="tw-detail-text">'+esc(entry.detail||entry.title)+'</div>'+
      (files?'<div class="tw-files">'+files+'</div>':'')+
      '<div class="tw-node-actions">'+itemButton('edit-entry','编辑',entry.id)+itemButton('edit-entry-ai','AI 编辑',entry.id)+'</div>';
  } else {
    const reopened=event.after==='active'&&['done','dropped'].includes(event.before);
    title=(event.task_id===task.id?'':(byTask.get(event.task_id)?.title||'子任务')+' · ')+(reopened?'重新开启任务':'状态变更');
    statusChange=STATUS[event.before]+' → '+STATUS[event.after];
    details='<div class="tw-detail-text">'+esc((byTask.get(event.task_id)?.title||task.title)+'：'+statusChange)+'</div>';
  }
  const nodeClass=event?' tw-state-node':entry.is_key?' tw-key-node':' tw-ordinary-node';
  const tag=entry?.is_key?'<span class="entry-key-tag">关键进展</span>':'';
  const open=entry && !entry.is_key?' open':'';
  return '<div class="tw-node'+nodeClass+'"><div class="tw-date">'+dateLabel+'</div><span class="tw-dot" aria-hidden="true"></span><details class="tw-node-detail"'+open+' data-key="'+esc((entry||event).id)+'"><summary><span><strong>'+tag+esc(title)+'</strong>'+(statusChange?'<small>'+esc(statusChange)+'</small>':'')+'</span>'+icon('down')+'</summary><div class="tw-node-body">'+details+'</div></details></div>';
}

let previousTask;
let keyOnly=false;

function eventFeed(ctx, task, ids, dayFilter='') {
  const {tasks,plans,entries,events}=data(ctx);
  const byPlan=new Map(plans.map(plan=>[plan.id,plan]));
  const byTask=new Map(tasks.map(task=>[task.id,task]));
  const items=[];
  for(const entry of entries) {
    const plan=byPlan.get(entry.plan_id);
    if(plan && ids.has(plan.task_id) && (!dayFilter || entry.day===dayFilter)) {
      items.push({day:entry.day,stamp:entry.created_at,entry});
    }
  }
  for(const event of events) {
    if(event.before && ids.has(event.task_id) && (!dayFilter || event.day===dayFilter)) {
      items.push({day:event.day,stamp:event.created_at,event});
    }
  }
  if(!items.length)return blank(dayFilter?'当天暂无已确认进展':'暂无进展记录',dayFilter?'可选择其他日期，或在此补记当天的工作。':'为当前工作周添加一条实际进展，即可在此查看。');
  const visible=keyOnly?items.filter(item=>item.entry?.is_key):items;
  if(!visible.length)return blank('暂无关键进展','关闭「仅看关键进展」可查看全部记录。');
  visible.sort((a,b)=>b.day.localeCompare(a.day)||b.stamp.localeCompare(a.stamp));
  const rows=visible.map((item,index)=>{
    const prior=visible[index-1]?.day;
    const label=item.day===prior?'':timelineDate(item.day,item.day.slice(0,4)!==prior?.slice(0,4));
    return timelineNode(ctx,task,byTask,item,label);
  });
  return '<div class="tw-stream">'+rows.join('')+'</div>';
}
export function renderTask(ctx) {
  const {tasks}=data(ctx), task=tasks.find(t=>t.id===taskId(ctx));
  if(!task)return '<section class="tw-page">'+blank('找不到这项任务','请返回任务库选择任务。',button('goto-tasks','返回任务库','archive'))+'</section>';
  if(previousTask!==task.id){keyOnly=false;previousTask=task.id;}
  const children=descendants(tasks,task.id); children.delete(task.id);
  const tree='<aside class="tw-tree"><div class="tw-tree-head">'+itemButton('goto-tasks','任务库','')+button('new-task','新建任务','plus')+'</div><div class="tw-tree-body">'+taskOrder(tasks).map(({task:t,depth})=>'<button class="tw-tree-row'+(t.id===task.id?' tw-current':'')+'" data-tw="goto-task" data-id="'+esc(t.id)+'" style="--level:'+Math.min(4,depth)+'" title="'+esc(taskPath(tasks,t.id))+'">'+icon(depth?'branch':'archive')+'<span>'+esc(t.title)+'</span></button>').join('')+'</div></aside>';
  return '<section class="tw-page tw-workbench">'+tree+'<div class="tw-task-canvas"><nav class="tw-crumb">'+itemButton('goto-tasks','任务库','')+icon('arrow')+'任务详情</nav><div class="tw-page-head"><div><div class="tw-title-line"><h1>'+esc(task.title)+'</h1>'+statusSelect(task,'task-status',task.id)+'</div><div class="tw-detail-meta">'+sections([KINDS[task.kind],...(task.due?['截止 '+task.due]:[]),...(task.parent_id?['上级 · '+taskPath(tasks,task.parent_id)]:[]),...(task.kind==='recurring'&&task.repeat_days?['每 '+task.repeat_days+' 天一次']:[])])+'</div></div><div class="tw-actions">'+button('ai','AI 记录','ai',false,'data-id="'+esc(task.id)+'"')+button('new-entry','添加进展','plus',true,'data-id="'+esc(task.id)+'"')+'</div></div>'+
    '<div class="tw-timeline-top"><h2>进展时间线</h2><div class="tw-inline">'+itemButton('edit-task','任务设置',task.id)+itemButton('edit-task-ai','用 AI 编辑任务',task.id)+itemButton('new-child','添加子任务',task.id)+'</div></div>'+
    '<div class="tw-listtools tw-filters"><button type="button" id="tw-key-only" class="tw-btn" aria-pressed="'+keyOnly+'" aria-controls="tw-feed">'+icon('filter')+'仅看关键进展</button>'+(children.size?'<select id="tw-subtask" aria-label="筛选子任务">'+option('','任务及全部子任务','')+tasks.filter(t=>children.has(t.id)).map(t=>option(t.id,taskPath(tasks,t.id))).join('')+'</select>':'')+'<label class="tw-date-filter">'+icon('calendar')+'<input type="date" id="tw-filter-day" aria-label="按工作日期定位"></label><button type="button" id="tw-clear-day" class="tw-link" hidden>清除筛选</button></div><div id="tw-feed">'+eventFeed(ctx,task,descendants(tasks,task.id))+'</div></div></section>';
}

export function renderPlan(ctx) {
  const {tasks,plans,entries}=data(ctx), week=selectedWeek(ctx);
  const progressCounts=new Map();
  for(const entry of entries)progressCounts.set(entry.plan_id,(progressCounts.get(entry.plan_id)||0)+1);
  const rows=plans.filter(plan=>plan.week===week).map(plan=>{
    const title=taskPath(tasks,plan.task_id)||plan.title;
    return '<li>'+itemButton('goto-task',title,plan.task_id)+
      '<span class="tw-plan-count">'+(progressCounts.get(plan.id)||0)+' 条进展</span>'+
      '<span class="status-tag '+esc(plan.status)+'">'+esc(STATUS[plan.status])+'</span></li>';
  }).join('');
  return '<section class="tw-page"><div class="tw-page-head"><div><h1>周计划</h1><p>'+esc(week+' — '+shiftDay(week,6))+'</p></div>'+
    button('new-plan','添加周计划','plus',true)+'</div>'+
    '<div class="tw-plan-bar">'+button('prev-week','上一周','',false)+'<input type="date" id="tw-plan-week" aria-label="选择工作周" value="'+esc(week)+'">'+button('next-week','下一周','',false)+itemButton('this-week','本周','')+'</div>'+
    (rows?'<ul class="tw-plan-list">'+rows+'</ul>':blank('本周还没有计划任务','选择进行中的任务或子任务，也可以新建任务加入本周计划。'))+'</section>';
}

function data(ctx) { return ctx.state; }
function submissionToken() {
  const bytes=crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes,byte=>byte.toString(16).padStart(2,'0')).join('');
}
function taskId(ctx) { return ctx.id; }
function selectedWeek(ctx) { return monday(ctx.day||ctx.today); }
function message(error) { return error?.message||String(error); }
function focusEntry(id, ordinary) {
  if(!id)return;
  const toggle=document.getElementById('tw-key-only');
  if(ordinary && toggle?.getAttribute('aria-pressed')==='true')toggle.click();
  const nodes=document.querySelectorAll('#tw-feed .tw-node-detail');
  const node=Array.from(nodes).find(el=>el.dataset.key===id);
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
    '<div class="tw-cycle-options" hidden><label class="tw-check"><input type="checkbox" name="auto_plan" '+(task?.auto_plan?'checked':'')+'> 到期自动加入周计划</label>'+
    '<fieldset class="tw-recurrence" hidden disabled><legend>周期规则</legend><div class="tw-form-grid">'+inputField('anchor','首次执行日期','date',task?.anchor||'','required')+inputField('repeat_days','每隔多少天执行','number',String(task?.repeat_days??''),'required min="1" step="1"')+'</div></fieldset></div>';
  const {form,closed}=formDialog(editing?'编辑任务':parentId?'添加子任务':'新建任务',body,'保存任务',async f=>{
    const el=f.elements, kind=el.kind.value;
    const payload={title:el.title.value.trim(),kind,parent_id:el.parent_id.value||null,due:el.due.value||null};
    if(!payload.title)throw Error('请输入任务名称。');
    if(editing)Object.assign(payload,{id:task.id,expected_updated_at:task.updated_at});
    if(kind==='recurring'){
      payload.auto_plan=el.auto_plan.checked;
      if(payload.auto_plan)Object.assign(payload,{repeat_days:Number(el.repeat_days.value),anchor:el.anchor.value});
    }
    const res=await ctx.api('task.save',payload);await refreshed(ctx,editing?'任务已更新':'任务已创建');return res;
  });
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
  const choices=taskChoices(tasks,'',t=>t.status==='active'&&!joined.has(t.id));
  const mode=choices?'<div class="tw-plan-mode" role="group" aria-label="添加方式">'+
    '<label><input type="radio" name="mode" value="existing" checked> 选择已有任务</label>'+
    '<label><input type="radio" name="mode" value="create"> 新建任务</label></div>':'';
  const select=choices?'<fieldset class="tw-plan-fields" data-existing-task>'+
    selectField('task_id','进行中的任务或子任务',option('','选择任务','')+choices,'required')+'</fieldset>':'';
  const create='<fieldset class="tw-plan-fields" data-create-task'+(choices?' disabled hidden':'')+'>'+
    inputField('title','新任务名称','text','','required')+
    '<div class="tw-form-grid">'+selectField('kind','任务类型',Object.entries(KINDS).map(([k,v])=>option(k,v,'short')).join(''))+
    selectField('parent_id','上级任务',option('','独立任务','')+taskChoices(tasks,'',t=>t.status==='active'))+'</div></fieldset>';
  const clientToken=submissionToken();
  const {form,closed}=formDialog(choices?'添加周计划':'新建任务并加入周计划',mode+select+create,'加入周计划',async f=>{
    const el=f.elements;
    const payload={week};
    if(choices&&el.mode.value==='existing'){
      payload.task_id=el.task_id.value;
    }else{
      const title=el.title.value.trim();
      if(!title)throw Error('请输入新任务名称。');
      payload.new_task={title,kind:el.kind.value,parent_id:el.parent_id.value||null};
      payload.client_token=clientToken;
    }
    const result=await ctx.api('plan.save',payload);
    await refreshed(ctx,'已加入周计划');
    return result;
  });
  if(choices){
    const existing=form.querySelector('[data-existing-task]'), fresh=form.querySelector('[data-create-task]');
    for(const radio of form.elements.mode)radio.onchange=()=>{
      const create=form.elements.mode.value==='create';
      existing.hidden=existing.disabled=create;
      fresh.hidden=fresh.disabled=!create;
      (create?form.elements.title:form.elements.task_id).focus();
    };
  }
  return closed;
}

export function openEntry(ctx, entry=null, preferredTaskId=null, initial={}) {
  const editing=!!entry?.id, draft={...(entry||{}),...initial}, originalDay=draft.day||((ctx.page==='day')?ctx.day:null)||ctx.today;
  let state=data(ctx);
  const files=(draft.attachments||[]).map(f=>({id:f.id,name:f.name})), pending=[];
  const clientToken=submissionToken();
  const tasked=state.plans.find(p=>p.id===draft.plan_id)?.task_id||draft.task_id||preferredTaskId||'';
  const body=inputField('day','实际工作日期','date',originalDay,'required')+
    '<div class="tw-field-line">'+selectField('task_id','所属任务','','required')+
    '<button class="tw-link" type="button" data-form-newtask>新建任务</button></div>'+
    inputField('title','进展标题','text',draft.title||'','required placeholder="用一句话记录本次成果"')+
    '<label class="tw-check tw-key-check"><input name="is_key" type="checkbox"'+(draft.is_key?' checked':'')+'> 标为关键进展</label>'+
    '<label class="tw-field"><span>具体内容</span><textarea rows="4" name="detail" placeholder="可补充过程、结果或阻塞">'+esc(draft.detail||'')+'</textarea></label>'+
    '<div class="tw-field"><span>附件</span><div class="tw-files" data-filelist></div><label class="tw-upload">'+icon('clip')+' 添加图片或文件<input type="file" multiple name="upload"></label></div>';
  const {dialog,form,closed,showError}=formDialog(editing?'编辑进展':'添加进展',body,editing?'保存修改':'保存进展',async f=>{
    const el=f.elements, task=el.task_id.value, week=monday(el.day.value);
    if(!task)throw Error('请选择所属任务。');
    const selected=state.plans.find(p=>p.week===week&&p.task_id===task);
    if(!el.title.value.trim())throw Error('请填写进展标题。');
    while(pending.length) {
      const saved=await ctx.upload(pending[0]);files.push({id:saved.id,name:saved.name});pending.shift();drawFiles();
    }
    const payload={task_id:task,day:el.day.value,title:el.title.value.trim(),detail:el.detail.value.trim(),is_key:el.is_key.checked,attachments:files.slice(),source:draft.source||'manual',client_token:clientToken};
    if(selected)payload.plan_id=selected.id;
    if(editing)Object.assign(payload,{id:entry.id,expected_updated_at:entry.updated_at});
    const result=initial._submit?await initial._submit(payload):await ctx.api('entry.save',payload);
    if(initial._afterSave) {
      try{await initial._afterSave(result);}catch(error){ctx.toast('进展已保存，'+message(error));}
    }
    await refreshed(ctx,editing?'进展已更新':'进展已记录');
    if(ctx.page==='task')focusEntry(result?.entry_id||result?.id,!payload.is_key);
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
  function updateTasks(wanted){
    const week=monday(el.day.value||originalDay);
    const members=new Set(state.plans.filter(p=>p.week===week).map(p=>p.task_id));
    const choices=taskChoices(state.tasks,wanted,t=>t.status==='active'||members.has(t.id));
    el.task_id.innerHTML=option('','选择任务或子任务','')+choices;
    el.task_id.value=wanted;
    if(el.task_id.selectedIndex<0)el.task_id.value='';
  }
  el.upload.onchange=()=>{pending.push(...el.upload.files);el.upload.value='';drawFiles();};
  el.day.onchange=()=>updateTasks(el.task_id.value);
  form.querySelector('[data-form-newtask]').onclick=async()=>{
    try{
      const result=await openTask({...ctx,state});
      if(result?.id&&dialog.isConnected){
        state=await ctx.api('state',{day:el.day.value||originalDay});
        updateTasks(result.id);
      }
    }catch(e){showError(message(e));}
  };
  drawFiles();updateTasks(tasked);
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
    'goto-tasks':()=>ctx.go('tasks'),
    'new-task':()=>openTask(ctx),
    'new-child':id=>openTask(ctx,null,id),
    'edit-task':id=>openTask(ctx,getTask(id)),
    'new-plan':()=>openPlan(ctx),
    'prev-week':()=>ctx.go('plan',{day:shiftDay(selectedWeek(ctx),-7)}),
    'next-week':()=>ctx.go('plan',{day:shiftDay(selectedWeek(ctx),7)}),
    'this-week':()=>ctx.go('plan',{day:ctx.today}),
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
  page.querySelectorAll('[data-tw-change]').forEach(el=>el.onchange=async()=>{
    const rec=getTask(el.dataset.id);
    try {
      el.disabled=true;await ctx.api('task.status',{id:rec.id,status:el.value,expected_updated_at:rec.updated_at});await ctx.refresh();ctx.toast('状态已更新');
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
    const toggle=page.querySelector('#tw-key-only');
    const update=()=>{const task=getTask(taskId(ctx));page.querySelector('#tw-feed').innerHTML=eventFeed(ctx,task,descendants(data(ctx).tasks,sub?.value||task.id),date.value);reset.hidden=!(sub?.value||date.value);};
    toggle.onclick=()=>{
      keyOnly=!keyOnly;
      toggle.setAttribute('aria-pressed',String(keyOnly));
      update();
    };
    date.onchange=update;if(sub)sub.onchange=update;reset.onclick=()=>{date.value='';if(sub)sub.value='';update();};
  }
  const week=page.querySelector('#tw-plan-week');
  if(week)week.onchange=()=>{if(week.value)ctx.go('plan',{day:week.value});};
  if(ctx.page==='task'&&ctx.focus){
    const entry=getEntry(ctx.focus);
    if(entry)focusEntry(entry.id,!entry.is_key);
  }
}
