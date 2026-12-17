import {renderTasks, renderPlan, bindTasks, openPlan, openEntry, taskTimes, weeklyTaskTree, renderTaskTree} from './tasks.js';
import {escapeHTML as esc, linkifyText} from './text-links.js';
import {renderReport, bindReport} from './reports.js';
import {renderSettings, bindSettings, openAssistant, renderAssistant, bindAssistant, hasUnsavedAssistantWork} from './assistant.js';
import {MIN_DAY, MAX_DAY, calendarDay, clampDay, inRange, monday as week, shiftDay as shift} from './date-range.js';

const paths = {
  folder:'<path d="M3 7V5h7l2 2h9v12H3z"/>',
  home:'<rect x="3" y="3" width="8" height="8" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="11" width="7" height="10" rx="1.5"/><rect x="3" y="14" width="8" height="7" rx="1.5"/>',
  tasks:'<path d="m3 7 9-4 9 4-9 4zM3 12l9 4 9-4M3 17l9 4 9-4"/>',
  reports:'<path d="M6 3h9l3 3v15H6zM14 3v4h4M9 11h6m-6 4h6"/>',
  settings:'<path d="M4 6h16M4 12h16M4 18h16"/><circle cx="8" cy="6" r="2" fill="currentColor"/><circle cx="16" cy="12" r="2" fill="currentColor"/><circle cx="10" cy="18" r="2" fill="currentColor"/>',
  spark:'<path d="m12 3 2 5 5 2-5 2-2 5-2-5-5-2 5-2zM18 16l1 2 2 1-2 1-1 2-1-2-2-1 2-1z"/>',
  download:'<path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4"/>',
  moon:'<path d="M20 14a8.5 8.5 0 0 1-10-11A9 9 0 1 0 20 14Z"/>',
  coffee:'<path d="M4 10h12v5a5 5 0 0 1-5 5H9a5 5 0 0 1-5-5zM16 11h2a3 3 0 0 1 0 6h-2M7 3v3m4-4v4M3 22h15"/>',
  back:'<path d="m14 6-6 6 6 6"/>',next:'<path d="m10 6 6 6-6 6"/>',down:'<path d="m6 9 6 6 6-6"/>',
  check:'<path d="m5 12 4 4L19 6"/>',pause:'<path d="M9 6v12m6-12v12"/>',close:'<path d="m6 6 12 12M18 6 6 18"/>'
};
const labels={assistant:'工作助手',home:'本周总览',tasks:'任务库',plan:'周计划',reports:'工作报告',week:'周报',month:'月报',year:'年报',settings:'设置'};
const statusLabel={active:'进行中',paused:'挂起',dropped:'放弃',done:'完成'};
const statusIcons={done:'check',paused:'pause',dropped:'close'};
const periods=['week','month','year'];
const view=document.querySelector('#view');
const icon=id=>'<svg class="ico" viewBox="0 0 24 24" aria-hidden="true">'+(paths[id]||'')+'</svg>';
const dayLabel=d=>d.slice(5).replace('-','.');
const dateLabel=d=>Number(d.slice(5,7))+'月'+Number(d.slice(8))+'日';
const shortWeekday=d=>'周'+'日一二三四五六'[new Date(d+'T12:00:00').getDay()];
function planDeadline(plan,today){
  if(!plan.due)return '<span class="plan-deadline" title="未设置截止日期">—</span>';
  const date='<time datetime="'+esc(plan.due)+'" title="'+esc(plan.due)+'">'+esc(dayLabel(plan.due))+'</time>';
  let countdown='';
  if(today && plan.status!=='done' && plan.status!=='dropped'){
    // Both ISO dates represent calendar days; UTC midnight avoids daylight-saving offsets.
    const days=(Date.parse(plan.due)-Date.parse(today))/86400000;
    const urgency=days<0?'overdue':days===0?'today':days<=3?'soon':'upcoming';
    const label=days<0?'超期 '+(-days)+' 天':days===0?'今天截止':'剩余 '+days+' 天';
    countdown='<span class="deadline-count '+urgency+'">'+label+'</span>';
  }
  return '<span class="plan-deadline">'+date+countdown+'</span>';
}
let seq=0, toastTimeout, homeRollover;
function nav(page,opts={}){
  if(page==='task')page='tasks';
  if(page==='day')page='week';
  if(periods.includes(page)){
    opts={period:page,...opts};
    page='reports';
  }
  if(page==='reports'&&!periods.includes(opts.period))opts={...opts,period:'week'};
  const params=new URLSearchParams(Object.entries(opts).filter(([,v])=>v!==null&&v!==undefined&&v!==''));
  return '#'+page+(params.size?'?'+params.toString():'');
}
function route(){
  const raw=location.hash.slice(1).split('?'), params=new URLSearchParams(raw[1]||'');
  let page=raw[0];
  for(const key of ['day','viewDay']){
    if(!params.has(key))continue;
    const bounded=clampDay(params.get(key));
    if(bounded)params.set(key,bounded);
    else params.delete(key);
  }
  if(page==='task')page='tasks';
  if(page==='day')page='week';
  const canonical=nav(page,Object.fromEntries(params));
  if(page && location.hash!==canonical)history.replaceState(history.state,'',canonical);
  if(page==='reports'){
    page=periods.includes(params.get('period'))?params.get('period'):'week';
  }
  return {page:Object.hasOwn(labels,page)?page:'home',id:params.get('id'),day:params.get('day'),focus:params.get('focus'),
    taskFilters:Object.fromEntries(['q','kind','status','year','month','week'].map(key=>[key,params.get(key)||''])),
    assistant:{taskId:params.get('task'),entryId:params.get('entry'),viewDay:params.get('viewDay'),day:params.get('day'),mode:params.get('mode')}};
}
async function result(response){
  const data=await response.json().catch(()=>({error:'本机服务未返回有效数据'}));
  if(!response.ok)throw new Error(data.error||'操作失败');
  return data;
}
const pendingViewWrites=new Set();
let pendingRequests=0;
async function request(url,options){
  pendingRequests++;
  try{return await result(await fetch(url,options));}
  finally{pendingRequests--;}
}

// The desktop host asks before closing a window to install a downloaded update.
window.workJournalCanRestart=()=>!pendingRequests && !document.querySelector('dialog[open]') && !hasUnsavedAssistantWork();

async function api(action,payload={}){
  const response=request('/api/'+encodeURIComponent(action),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
  if(action!=='task.status' && action!=='entry.save' && action!=='day.mark')return response;
  pendingViewWrites.add(response);
  try{return await response;}
  finally{pendingViewWrites.delete(response);}
}
async function saveEntry(ctx,payload){
  const currentAtSubmit=ctx.isCurrent();
  const versionAtSubmit=payload.id?ctx.state.entries.find(e=>e.id===payload.id)?.updated_at:null;
  const saved=await api('entry.save',{...payload,include_changes:true,view_day:ctx.day});
  // A parent form may still be open after its nested “新建任务” form refreshed the page.
  if(!currentAtSubmit){await refresh();return saved;}
  if(!ctx.isCurrent())return saved;
  const {entry,plan}=saved, state=ctx.state;
  if(!entry || !plan || !state.tasks.some(task=>task.id===plan.task_id)){
    await refresh();
    return saved;
  }
  const membership=state.plans.findIndex(p=>p.task_id===plan.task_id && p.week===plan.week);
  const oldPlan=state.plans[membership];
  const index=state.entries.findIndex(e=>e.id===entry.id), previous=state.entries[index];
  // An overlapping edit or an old membership alias needs a fresh authoritative snapshot.
  if((oldPlan && (oldPlan.id!==plan.id || oldPlan.updated_at!==plan.updated_at)) ||
      (previous && previous.updated_at!==entry.updated_at && previous.updated_at!==versionAtSubmit)){
    await refresh();
    return saved;
  }
  // A first entry can put a task in this week's plan and next week's preview.
  if(membership<0 && plan.week===week(ctx.today) && (ctx.page==='tasks' || ctx.page==='plan')){
    await refresh();
    return saved;
  }
  if(membership<0)state.plans.push(plan);
  else state.plans[membership]=plan;
  if(previous && previous.day===entry.day && previous.created_at===entry.created_at)state.entries[index]=entry;
  else{
    if(previous)state.entries.splice(index,1);
    const next=state.entries.findIndex(e=>e.day<entry.day || (e.day===entry.day && e.created_at<entry.created_at));
    state.entries.splice(next<0?state.entries.length:next,0,entry);
  }
  state.day_marks=state.day_marks.filter(mark=>mark.day!==entry.day || mark.kind!=='rest');
  try{ctx.onEntrySaved?.(entry,plan,membership<0);}
  catch{await refresh();}
  return saved;
}
function upload(file){
  return request('/api/upload?name='+encodeURIComponent(file.name),{method:'POST',body:file});
}
function toast(message){
  const box=document.querySelector('#toast-area'),node=document.createElement('div');node.className='app-toast';node.textContent=message;
  box.replaceChildren(node);clearTimeout(toastTimeout);toastTimeout=setTimeout(()=>box.replaceChildren(),3600);
}
function go(page,opts={}){
  const hash=nav(page,opts);
  if(location.hash===hash)return refresh();
  location.hash=hash;
}
function hrefTask(id,day,focus){return nav('task',{id,day,focus});}
function navbar(){
  const groups={'assistant-nav':['assistant'],'primary-nav':['home','tasks','reports'],'settings-nav':['settings']};
  for(const[id,pages]of Object.entries(groups)){
    document.getElementById(id).innerHTML=pages.map(k=>'<a class="nav-item" data-page="'+k+'" href="'+nav(k)+'">'+icon(k==='assistant'?'spark':k)+'<span>'+labels[k]+'</span></a>').join('');
  }
}
function top(page,day){
  const section=periods.includes(page)?'reports':page;
  document.title=labels[page]+' · 工作手记';
  document.getElementById('crumb-current').textContent=labels[section];
  document.querySelectorAll('.nav-item').forEach(a=>{
    if(a.dataset.page==='reports')a.href=section==='reports'?nav(page,{day}):nav('reports');
    if(a.dataset.page===section)a.setAttribute('aria-current','page');
    else a.removeAttribute('aria-current');
  });
}
function empty(text,caption,page){
  return '<p class="empty-msg">'+text+(page?' <a href="'+nav(page)+'">'+caption+'</a>':'')+'</p>';
}
function groupEntries(entries,field){
  const groups=new Map();
  for(const entry of entries){
    const key=entry[field];
    if(!groups.has(key))groups.set(key,[]);
    groups.get(key).push(entry);
  }
  return groups;
}
function tasksAtWeekEnd(tasks,events,end){
  const statuses=new Map(),completed=new Map();
  // Events arrive newest first. Rewind later changes to recover each status at the cutoff.
  for(const event of events){
    if(event.day>end && event.before)statuses.set(event.task_id,event.before);
    if(event.day<=end && event.after==='done' && !completed.has(event.task_id)){
      completed.set(event.task_id,event.created_at);
    }
  }
  return tasks.map(task=>({...task,status:statuses.get(task.id)??task.status,completed_at:completed.get(task.id)}));
}
function overviewWeek(ctx){
  const {plans,entries}=ctx.state;const monday=week(ctx.day),sunday=shift(monday,6);
  const start=clampDay(monday), end=clampDay(sunday);
  const weekly=plans.filter(p=>p.week===monday);
  const historical=ctx.page==='week' && end<ctx.today;
  const tasks=historical?tasksAtWeekEnd(ctx.state.tasks,ctx.state.events,end):ctx.state.tasks;
  const tree=weeklyTaskTree(tasks,weekly);
  const numberedPlans=new Map();
  function numberPlans(branches){
    for(const {task,plan,children} of branches){
      if(plan)numberedPlans.set(plan.id,{task,plan,number:numberedPlans.size+1});
      numberPlans(children);
    }
  }
  numberPlans(tree);
  const work=entries.filter(e=>e.day>=start&&e.day<=end).sort((a,b)=>
    b.day.localeCompare(a.day)||b.created_at.localeCompare(a.created_at));
  return {monday,start,end,weekly,tree,numberedPlans,countdownDay:historical?null:ctx.today,
    byPlan:groupEntries(work,'plan_id'),byDay:groupEntries(work,'day'),
    marks:new Map((ctx.state.day_marks||[]).map(m=>[m.day,m.kind]))};
}
function planHeading(plan,numberedPlans,dropped=false){
  const number=numberedPlans.get(plan?.id)?.number;
  const label=number?'<span class="week-task-label">Task-'+number+'：</span>':'';
  const title=esc(plan?.title||'未关联任务');
  return label+(dropped?'<s>'+title+'</s>':title);
}
function keyTag(entry){
  return entry.is_key?' <span class="entry-key-tag">关键进展</span>':'';
}
function attachmentLinks(ctx,entry){
  return (entry.attachments||[]).map(file=>{
    const name=esc(file.name);
    return ' <a class="entry-download" href="'+esc(ctx.fileUrl(file.id))+'" download="'+name+
      '" title="下载附件">'+icon('download')+'<span>'+name+'</span></a>';
  }).join('');
}
function dayProgressGroups(ctx,overview,day,items){
  if(!items.length)return '';
  const byPlan=groupEntries(items,'plan_id');
  function renderGroup({task,plan,progress}){
    const heading=plan?'<a href="'+hrefTask(task.id,day)+'">'+planHeading(plan,overview.numberedPlans)+'</a>':'未关联任务';
    const entries=progress.map(entry=>{
      const title=linkifyText(entry.title);
      if(!task)return title+keyTag(entry)+attachmentLinks(ctx,entry);
      const url=hrefTask(task.id,day,entry.id);
      const heading=title===esc(entry.title)?'<a href="'+url+'">'+title+'</a>':
        title+' <a class="entry-permalink" href="'+url+'" aria-label="查看这条进展" title="查看这条进展">'+icon('next')+'</a>';
      return heading+keyTag(entry)+attachmentLinks(ctx,entry);
    });
    const list='<ul>'+entries.map(entry=>'<li>'+entry+'</li>').join('')+'</ul>';
    return '<div class="entry-summary"><h4>'+heading+'</h4>'+list+'</div>';
  }
  const groups=[];
  for(const {task,plan} of overview.numberedPlans.values()){
    const progress=byPlan.get(plan.id);
    if(!progress)continue;
    groups.push(renderGroup({task,plan,progress}));
    byPlan.delete(plan.id);
  }
  for(const progress of byPlan.values())groups.push(renderGroup({progress}));
  return groups.join('');
}
function weekDayCard(ctx,overview,day){
  const items=overview.byDay.get(day)||[];
  const mark=overview.marks.get(day);
  const today=day===ctx.today,future=day>ctx.today;
  const calendar=calendarDay(day,ctx.state.calendar_days);
  const eligible=calendar.restDay&&!future;
  const overtime=eligible&&(mark==='overtime'||items.length>0);
  const resting=eligible&&!overtime;
  const classes=['week-day',today?'is-today':future?'is-future':'is-past'];
  if(calendar.restDay)classes.push('is-day-off');
  if(resting)classes.push('is-rest');
  if(overtime)classes.push('is-overtime');

  const groups=dayProgressGroups(ctx,overview,day,items);
  const holiday=calendar.kind==='holiday';
  const makeup=calendar.kind==='workday';
  const schedule=holiday||makeup?'<span class="week-schedule '+calendar.kind+'"><b>'+
    (holiday?'休':'班')+'</b>'+esc(calendar.name)+(makeup?'补班':'')+'</span>':'';
  const note=resting?icon('moon')+'休息日 · 好好充电':overtime?icon('coffee')+
    (holiday?'假日加班，辛苦啦！':'周末加班，辛苦啦！'):'';
  const toggle=ctx.page==='home'&&eligible&&!items.length?'<button type="button" class="week-mark" data-day-mark="'+
    (resting?'overtime':'rest')+'">'+(resting?'标记加班':'改为休息')+'</button>':'';
  const attendance=note?'<div class="week-attendance"><p class="week-day-note">'+note+'</p>'+toggle+'</div>':'';
  const emptyText=!items.length&&!future&&!note?'<p class="week-day-empty">暂无进展</p>':'';
  return '<article class="'+classes.join(' ')+'" data-day="'+day+'" aria-labelledby="weekday-'+day+'">'+
    '<header class="week-day-head"><h3 class="week-day-label" id="weekday-'+day+'"><span class="week-day-weekday">'+
    shortWeekday(day)+'</span><time class="week-day-date" datetime="'+day+'"'+(today?' aria-current="date"':'')+'>'+dayLabel(day)+'</time>'+schedule+'</h3>'+
    '<span class="week-day-badge">'+(today?'今天':future?'未到':'已过')+'</span></header>'+
    '<div class="week-day-content">'+attendance+groups+emptyText+'</div></article>';
}
function weekOverview(ctx,overview,allowAddTask=false){
  const {monday,weekly,byPlan,numberedPlans}=overview;
  const list=renderTaskTree(overview.tree,({task,plan:p,children})=>{
    if(!p)return '<div class="goal-parent"><strong>'+icon('folder')+esc(task.title)+'</strong>'+taskTimes(task)+'</div>';
    const rows=(byPlan.get(p.id)||[]).map(entry=>{
      const detail=(entry.detail||'').trim();
      const files=attachmentLinks(ctx,entry);
      return '<li><time datetime="'+esc(entry.day)+'">'+esc(dayLabel(entry.day))+'</time>'+
        '<div><strong>'+linkifyText(entry.title)+'</strong>'+keyTag(entry)+
        (detail&&detail!==entry.title.trim()?'<p>'+linkifyText(detail)+'</p>':'')+
        (files?'<div class="goal-entry-files">'+files+'</div>':'')+'</div></li>';
    }).join('');
    const status=esc(task.status), statusIcon=statusIcons[task.status];
    const title='<a href="'+hrefTask(p.task_id,ctx.day)+'" title="查看任务时间线">'+planHeading(p,numberedPlans,task.status==='dropped')+'</a>';
    return '<details class="goal-card" data-status="'+status+'"><summary class="goal-summary"><strong>'+
      (children.length?icon('folder'):'')+title+'</strong>'+taskTimes(task)+
      planDeadline(p,overview.countdownDay)+'<span class="status-tag '+status+'">'+
      (statusIcon?icon(statusIcon):'')+esc(statusLabel[task.status])+'</span>'+icon('down')+'</summary><div class="goal-body">'+
      (rows?'<ul>'+rows+'</ul>':'本周暂无已确认进展。')+'</div></details>';
  });
  const weekDates=Array.from({length:7},(_,offset)=>shift(monday,offset)).filter(inRange);
  const todayIndex=weekDates.indexOf(ctx.today);
  if(todayIndex>0){
    const daysThroughToday=weekDates.splice(0,todayIndex+1);
    weekDates.unshift(...daysThroughToday.reverse());
  }
  const days=weekDates.map(day=>weekDayCard(ctx,overview,day)).join('');
  const addTask=allowAddTask?'<button type="button" class="btn primary" id="home-add-task" aria-haspopup="dialog">添加任务</button>':'';
  return '<div class="home-grid"><section class="home-card"><div class="home-card-head"><h2>本周计划</h2>'+addTask+'</div>'+
    (weekly.length?'<div class="goal-head"><span>任务截止日</span><span>状态</span></div>'+list:empty('本周尚未安排任务。'))+'</section>'+
    '<section class="home-card week-journal"><div class="home-card-head"><h2>每日进展</h2></div>'+
    '<div class="week-days">'+days+'</div></section></div>';
}
function home(ctx,overview){
  const {start,end}=overview;
  const ranges='<div class="range-control"><button type="button" data-week="-1" aria-label="上一周"'+(start===MIN_DAY?' disabled':'')+'>'+icon('back')+'</button><button type="button" data-week="0">本周</button><button type="button" data-week="1" aria-label="下一周"'+(end===MAX_DAY?' disabled':'')+'>'+icon('next')+'</button></div>';
  const endYear=start.slice(0,4)===end.slice(0,4)?'':end.slice(0,4)+' 年 ';
  return '<div class="home-head"><div><h1>本周总览</h1><p class="home-range">'+start.slice(0,4)+' 年 · '+dateLabel(start)+' — '+endYear+dateLabel(end)+'</p></div>'+ranges+'</div>'+weekOverview(ctx,overview,true);
}
function bindHome(ctx,overview){
  view.querySelector('#home-add-task').onclick=()=>openPlan(ctx);
  const days=view.querySelector('.week-days');
  days.onclick=async event=>{
    const button=event.target.closest('[data-day-mark]');
    if(!button||button.disabled||!ctx.isCurrent())return;
    const card=button.closest('.week-day'), day=card.dataset.day;
    button.disabled=true;
    try{
      const saved=await api('day.mark',{day,kind:button.dataset.dayMark});
      if(!ctx.isCurrent())return;
      overview.marks.set(day,saved.kind);
      card.outerHTML=weekDayCard(ctx,overview,day);
      if(event.detail===0)days.querySelector('[data-day="'+day+'"] [data-day-mark]')?.focus({preventScroll:true});
    }catch(error){
      if(!ctx.isCurrent())return;
      button.disabled=false;
      toast(error.message||'标记未保存，请重试');
    }
  };
  view.querySelectorAll('[data-week]').forEach(button=>button.onclick=()=>{
    const delta=Number(button.dataset.week);
    go('home',delta?{day:clampDay(shift(overview.monday,delta*7))}:{});
  });
}
async function refresh(){
  clearTimeout(homeRollover);
  const mySeq=++seq;const r=route();top(r.page,r.day);
  try{
    // If the user navigates during a save, the next view needs the committed data.
    if(pendingViewWrites.size){
      await Promise.allSettled(pendingViewWrites);
      if(mySeq!==seq)return;
    }
    const request=r.day?{day:r.day}:{};
    if(r.page==='tasks')request.include_plan_calendar=true;
    const state=await api('state',request);
    if(mySeq!==seq)return;
    const ctx={...r,day:r.day||clampDay(state.today),today:state.today,state,esc,week,shift,nav,go,api,refresh,upload,toast,isCurrent:()=>mySeq===seq,fileUrl:id=>'/files/'+encodeURIComponent(id)};
    ctx.saveEntry=payload=>saveEntry(ctx,payload);
    ctx.openEntry=(entry=null,task=null,initial={})=>openEntry(ctx,entry,task,initial);
    ctx.openAssistant=(opts={})=>openAssistant(ctx,opts);
    const overview=r.page==='home'?overviewWeek(ctx):null;
    if(r.page==='week')ctx.weekOverview=()=>weekOverview(ctx,overviewWeek(ctx));
    const renderer={assistant:renderAssistant,tasks:renderTasks,plan:renderPlan,settings:renderSettings}[r.page]||renderReport;
    const html=overview?home(ctx,overview):await renderer(ctx);if(mySeq!==seq)return;
    view.innerHTML=html;
    if(r.page==='assistant')bindAssistant();
    if(['tasks','plan'].includes(r.page))bindTasks(ctx);
    if(periods.includes(r.page))await bindReport(ctx);
    if(r.page==='settings')await bindSettings(ctx);
    if(overview)bindHome(ctx,overview);
    if(overview||r.page==='week'){
      // Move the today marker (and the default week) at midnight in Shanghai.
      const dayMs=24*60*60*1000;
      const elapsed=(Date.now()+8*60*60*1000)%dayMs;
      homeRollover=setTimeout(refresh,dayMs-elapsed+100);
    }
  }catch(error){
    if(mySeq!==seq)return;
    view.innerHTML='<section class="home-card"><div class="home-card-head"><h2>页面暂时无法打开</h2></div><p class="empty-msg">'+esc(error.message)+'　<button class="btn" id="retry">重试</button></p></section>';
    document.querySelector('#retry').onclick=refresh;
  }
}
navbar();window.addEventListener('hashchange',()=>{document.querySelector('#sidebar').classList.remove('open');refresh();});
document.querySelector('#assistant-nav').addEventListener('click',()=>document.querySelector('#sidebar').classList.remove('open'));
document.querySelector('#menu-toggle').onclick=()=>document.querySelector('#sidebar').classList.toggle('open');
document.querySelector('.main-shell').addEventListener('click',e=>{if(e.target.id!=='menu-toggle')document.querySelector('#sidebar').classList.remove('open');});
refresh();
