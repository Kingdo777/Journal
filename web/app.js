import {renderTasks, renderPlan, bindTasks, openEntry, taskTimes, weeklyTaskTree, renderTaskTree} from './tasks.js';
import {escapeHTML as esc, linkifyText} from './text-links.js';
import {renderReport, bindReport} from './reports.js';
import {renderSettings, bindSettings, openAssistant, renderAssistant, bindAssistant} from './assistant.js';
import {MIN_DAY, MAX_DAY, clampDay, inRange, monday as week, shiftDay as shift} from './date-range.js';

const paths = {
  folder:'<path d="M3 7V5h7l2 2h9v12H3z"/>',
  home:'<rect x="3" y="3" width="8" height="8" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="11" width="7" height="10" rx="1.5"/><rect x="3" y="14" width="8" height="7" rx="1.5"/>',
  tasks:'<path d="m3 7 9-4 9 4-9 4zM3 12l9 4 9-4M3 17l9 4 9-4"/>',
  plan:'<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4m10-4v4M3 10h18m-14 5 2 2 4-4"/>',
  reports:'<path d="M6 3h9l3 3v15H6zM14 3v4h4M9 11h6m-6 4h6"/>',
  settings:'<path d="M4 6h16M4 12h16M4 18h16"/><circle cx="8" cy="6" r="2" fill="currentColor"/><circle cx="16" cy="12" r="2" fill="currentColor"/><circle cx="10" cy="18" r="2" fill="currentColor"/>',
  spark:'<path d="m12 3 2 5 5 2-5 2-2 5-2-5-5-2 5-2zM18 16l1 2 2 1-2 1-1 2-1-2-2-1 2-1z"/>',
  download:'<path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4"/>',
  moon:'<path d="M20 14a8.5 8.5 0 0 1-10-11A9 9 0 1 0 20 14Z"/>',
  coffee:'<path d="M4 10h12v5a5 5 0 0 1-5 5H9a5 5 0 0 1-5-5zM16 11h2a3 3 0 0 1 0 6h-2M7 3v3m4-4v4M3 22h15"/>',
  plus:'<path d="M12 5v14M5 12h14"/>',undo:'<path d="m9 4-5 5 5 5M4 9h9a6 6 0 0 1 0 12"/>',
  back:'<path d="m14 6-6 6 6 6"/>',next:'<path d="m10 6 6 6-6 6"/>',down:'<path d="m6 9 6 6 6-6"/>'
};
const labels={assistant:'工作助手',home:'本周总览',tasks:'任务库',plan:'周计划',reports:'工作报告',day:'日报',week:'周报',month:'月报',year:'年报',settings:'设置'};
const statusLabel={active:'进行中',paused:'挂起',dropped:'放弃',done:'完成'};
const periods=['day','week','month','year'];
const view=document.querySelector('#view');
const icon=id=>'<svg class="ico" viewBox="0 0 24 24" aria-hidden="true">'+(paths[id]||'')+'</svg>';
const dayLabel=d=>d.slice(5).replace('-','.');
const dateLabel=d=>Number(d.slice(5,7))+'月'+Number(d.slice(8))+'日';
const shortWeekday=d=>'周'+'日一二三四五六'[new Date(d+'T12:00:00').getDay()];
function planDeadline(plan,today){
  if(!plan.due)return '<span class="plan-deadline" title="未设置截止日期">—</span>';
  const date='<time datetime="'+esc(plan.due)+'" title="'+esc(plan.due)+'">'+esc(dayLabel(plan.due))+'</time>';
  let countdown='';
  if(plan.status!=='done'&&plan.status!=='dropped'){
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
  if(periods.includes(page)){
    opts={period:page,...opts};
    page='reports';
  }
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
  const canonical=nav(page,Object.fromEntries(params));
  if(page && location.hash!==canonical)history.replaceState(history.state,'',canonical);
  if(page==='reports'){
    page=periods.includes(params.get('period'))?params.get('period'):'day';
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
const pendingStatusWrites=new Set();
async function api(action,payload={}){
  const request=fetch('/api/'+encodeURIComponent(action),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)}).then(result);
  if(action!=='task.status')return request;
  pendingStatusWrites.add(request);
  try{return await request;}
  finally{pendingStatusWrites.delete(request);}
}
function upload(file){
  return fetch('/api/upload?name='+encodeURIComponent(file.name),{method:'POST',body:file}).then(result);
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
  const groups={'assistant-nav':['assistant'],'primary-nav':['home','tasks','plan','reports'],'settings-nav':['settings']};
  for(const[id,pages]of Object.entries(groups)){
    document.getElementById(id).innerHTML=pages.map(k=>'<a class="nav-item" data-page="'+k+'" href="'+nav(k)+'">'+icon(k==='assistant'?'spark':k)+'<span>'+labels[k]+'</span></a>').join('');
  }
}
function top(page,day){
  const section=periods.includes(page)?'reports':page;
  document.title=labels[page]+' · 工作手记';
  document.getElementById('crumb-current').textContent=labels[section];
  document.querySelectorAll('.nav-item').forEach(a=>{
    if(a.dataset.page==='reports'&&section==='reports')a.href=nav(page,{day});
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
function overviewWeek(ctx){
  const {plans,entries}=ctx.state;const monday=week(ctx.day),sunday=shift(monday,6);
  const start=clampDay(monday), end=clampDay(sunday);
  const weekly=plans.filter(p=>p.week===monday);
  const tree=weeklyTaskTree(ctx.state.tasks,weekly);
  const planNumbers=new Map();
  function numberPlans(branches){
    for(const {plan,children} of branches){
      if(plan)planNumbers.set(plan.id,planNumbers.size+1);
      numberPlans(children);
    }
  }
  numberPlans(tree);
  const work=entries.filter(e=>e.day>=start&&e.day<=end).sort((a,b)=>
    b.day.localeCompare(a.day)||b.created_at.localeCompare(a.created_at));
  return {monday,start,end,weekly,tree,planNumbers,
    byPlan:groupEntries(work,'plan_id'),byDay:groupEntries(work,'day'),
    marks:new Map((ctx.state.day_marks||[]).map(m=>[m.day,m.kind]))};
}
function planHeading(plan,numbers){
  const number=numbers.get(plan?.id);
  const label=number?'<span class="week-task-label">Task-'+number+'：</span>':'';
  return label+esc(plan?.title||'未关联任务');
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
function dayProgressTree(ctx,overview,day,items){
  if(!items.length)return '';
  const byPlan=groupEntries(items,'plan_id');
  function dayBranches(branches){
    const visible=[];
    for(const branch of branches){
      const children=dayBranches(branch.children);
      const progress=byPlan.get(branch.plan?.id);
      if(progress || children.length)visible.push({...branch,children,progress});
      if(progress)byPlan.delete(branch.plan.id);
    }
    return visible;
  }
  function row({task,plan,progress}){
    const title=plan?planHeading(plan,overview.planNumbers):esc(task?.title||'未关联任务');
    const heading=plan?'<a href="'+hrefTask(task.id,day)+'">'+title+'</a>':title;
    if(!progress)return '<h4 class="day-task-parent">'+heading+'</h4>';
    const entries=progress.map(entry=>{
      const url=task?hrefTask(task.id,day,entry.id):nav('day',{day});
      const title=linkifyText(entry.title);
      const heading=title===esc(entry.title)?'<a href="'+url+'">'+title+'</a>':
        title+' <a class="entry-permalink" href="'+url+'" aria-label="查看这条进展" title="查看这条进展">'+icon('next')+'</a>';
      return heading+keyTag(entry)+attachmentLinks(ctx,entry);
    });
    const list=entries.length===1?'<p class="day-entry-single">'+entries[0]+'</p>':
      '<ul>'+entries.map(entry=>'<li>'+entry+'</li>').join('')+'</ul>';
    return '<div class="entry-summary"><h4>'+heading+'</h4>'+list+'</div>';
  }
  const tree=renderTaskTree(dayBranches(overview.tree),row);
  return tree+Array.from(byPlan.values(),progress=>row({progress})).join('');
}
function weekDayCard(ctx,overview,day){
  const items=overview.byDay.get(day)||[];
  const mark=overview.marks.get(day);
  const today=day===ctx.today,future=day>ctx.today;
  const weekday=new Date(day+'T12:00:00').getDay();
  const weekend=weekday===0||weekday===6;
  const resting=mark==='rest'&&!items.length;
  const overtime=weekend&&!future&&(mark==='overtime'||items.length>0);
  const classes=['week-day',today?'is-today':future?'is-future':'is-past'];
  if(weekend)classes.push('is-weekend');
  if(resting)classes.push('is-rest');
  if(overtime)classes.push('is-overtime');

  const groups=dayProgressTree(ctx,overview,day,items);
  const note=resting?icon('moon')+'休息日 · 好好充电':overtime?icon('coffee')+'周末加班，辛苦啦！':'';
  const actions=[];
  function markButton(kind,symbol,label){
    return '<button type="button" class="week-day-action" data-day-mark="'+kind+'">'+icon(symbol)+label+'</button>';
  }
  if(!future){
    if(!resting)actions.push('<button type="button" class="week-day-action" data-day-entry>'+icon('plus')+'记进展</button>');
    if(mark){
      actions.push(markButton('','undo',resting?'撤销休息':'撤销加班标记'));
    }else if(!items.length){
      actions.push(markButton('rest','moon',today?'今天休息':'标为休息'));
      if(weekend)actions.push(markButton('overtime','coffee','周末加班'));
    }
  }
  const emptyText=!items.length&&!future&&!note?'<p class="week-day-empty">暂无进展</p>':'';
  return '<article class="'+classes.join(' ')+'" data-day="'+day+'" aria-labelledby="weekday-'+day+'">'+
    '<header class="week-day-head"><h3 class="week-day-label" id="weekday-'+day+'"><span class="week-day-weekday">'+
    shortWeekday(day)+'</span><time class="week-day-date" datetime="'+day+'"'+(today?' aria-current="date"':'')+'>'+dayLabel(day)+'</time></h3>'+
    '<span class="week-day-badge">'+(today?'今天':future?'未到':'已过')+'</span></header>'+
    '<div class="week-day-content">'+(note?'<p class="week-day-note">'+note+'</p>':'')+groups+emptyText+'</div>'+
    (actions.length?'<footer class="week-day-actions">'+actions.join('')+'</footer>':'')+'</article>';
}
function home(ctx,overview){
  const {monday,start,end,weekly,byPlan,planNumbers}=overview;
  const statusCount=Object.fromEntries(Object.keys(statusLabel).map(k=>[k,weekly.filter(p=>p.status===k).length]));
  const ranges='<div class="range-control"><button type="button" data-week="-1" aria-label="上一周"'+(start===MIN_DAY?' disabled':'')+'>'+icon('back')+'</button><button type="button" data-week="0">本周</button><button type="button" data-week="1" aria-label="下一周"'+(end===MAX_DAY?' disabled':'')+'>'+icon('next')+'</button></div>';
  const planUrl=nav('plan',{day:ctx.day});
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
    const title='<a href="'+hrefTask(p.task_id,ctx.day)+'" title="查看任务时间线">'+planHeading(p,planNumbers)+'</a>';
    return '<details class="goal-card"><summary class="goal-summary"><strong>'+(children.length?icon('folder'):'')+title+'</strong>'+taskTimes(task)+
      planDeadline(p,ctx.today)+'<span class="status-tag '+esc(p.status)+'">'+
      esc(statusLabel[p.status])+'</span>'+icon('down')+'</summary><div class="goal-body">'+
      (rows?'<ul>'+rows+'</ul>':'本周暂无已确认进展。')+'</div></details>';
  });
  const days=Array.from({length:7},(_,offset)=>shift(monday,offset)).filter(inRange).map(day=>weekDayCard(ctx,overview,day)).join('');
  const endYear=start.slice(0,4)===end.slice(0,4)?'':end.slice(0,4)+' 年 ';
  return '<div class="home-head"><div><h1>本周总览</h1><p class="home-range">'+start.slice(0,4)+' 年 · '+dateLabel(start)+' — '+endYear+dateLabel(end)+'</p></div>'+ranges+'</div>'+
    '<div class="home-grid"><section class="home-card"><div class="home-card-head"><h2>本周计划</h2><a href="'+planUrl+'">进入周计划</a></div>'+
    (weekly.length?'<div class="goal-head"><span>任务截止日</span><span>状态</span></div>'+list:empty('本周尚未安排任务。'))+'</section>'+
    '<aside class="home-card"><div class="home-card-head"><h2>任务进度</h2></div><div class="week-count"><b>'+statusCount.done+'</b> / '+weekly.length+' 项已完成</div><div class="goal-bar">'+['done','active','paused','dropped'].filter(k=>statusCount[k]).map(k=>'<i class="'+k+'" style="flex:'+statusCount[k]+'"></i>').join('')+'</div><div class="legend">'+['active','done','paused','dropped'].map(k=>'<span class="status-tag '+k+'">'+statusLabel[k]+'<b>'+statusCount[k]+'</b></span>').join('')+'</div></aside></div>'+
    '<section class="week-journal"><div class="week-journal-head"><h2>每日进展</h2><a href="'+nav('day',{day:ctx.day})+'">查看日报</a></div>'+
    '<div class="week-days">'+days+'</div></section>';
}
function bindHome(ctx,overview){
  view.querySelectorAll('[data-week]').forEach(button=>button.onclick=()=>{
    const delta=Number(button.dataset.week);
    go('home',delta?{day:clampDay(shift(overview.monday,delta*7))}:{});
  });
  view.querySelector('.week-days').onclick=async event=>{
    const button=event.target.closest('button');
    const card=button?.closest('.week-day');
    if(!card)return;
    const day=card.dataset.day;
    if(button.hasAttribute('data-day-entry')){
      ctx.openEntry(null,null,{day});
      return;
    }
    const kind=button.dataset.dayMark;
    if(kind===undefined)return;
    const previous=overview.marks.get(day);
    card.querySelectorAll('button').forEach(b=>b.disabled=true);
    try{
      const saved=await api('day.mark',{day,kind:kind||null});
      if(!card.isConnected)return;
      if(saved.kind)overview.marks.set(day,saved.kind);
      else overview.marks.delete(day);
      const container=card.parentElement;
      card.outerHTML=weekDayCard(ctx,overview,day);
      const updated=container.querySelector('[data-day="'+day+'"]');
      if(saved.kind==='rest')updated.classList.add('just-rested');
      updated.querySelector('[data-day-mark="'+(saved.kind?'':previous)+'"]')?.focus({preventScroll:true});
    }catch(error){
      toast(error.message);
      card.querySelectorAll('button').forEach(b=>b.disabled=false);
    }
  };
}
async function refresh(){
  clearTimeout(homeRollover);
  const mySeq=++seq;const r=route();top(r.page,r.day);
  try{
    // If the user navigates during a save, the new page needs the committed status.
    if(pendingStatusWrites.size){
      await Promise.allSettled(pendingStatusWrites);
      if(mySeq!==seq)return;
    }
    const request=r.day?{day:r.day}:{};
    if(r.page==='tasks')request.include_plan_calendar=true;
    const state=await api('state',request);
    if(mySeq!==seq)return;
    const ctx={...r,day:r.day||clampDay(state.today),today:state.today,state,esc,week,shift,nav,go,api,refresh,upload,toast,isCurrent:()=>mySeq===seq,fileUrl:id=>'/files/'+encodeURIComponent(id)};
    ctx.openEntry=(entry=null,task=null,initial={})=>openEntry(ctx,entry,task,initial);
    ctx.openAssistant=(opts={})=>openAssistant(ctx,opts);
    const overview=r.page==='home'?overviewWeek(ctx):null;
    const renderer={assistant:renderAssistant,tasks:renderTasks,plan:renderPlan,settings:renderSettings}[r.page]||renderReport;
    const html=overview?home(ctx,overview):await renderer(ctx);if(mySeq!==seq)return;
    view.innerHTML=html;
    if(r.page==='assistant')bindAssistant();
    if(['tasks','plan'].includes(r.page))bindTasks(ctx);
    if(periods.includes(r.page))await bindReport(ctx);
    if(r.page==='settings')await bindSettings(ctx);
    if(overview){
      bindHome(ctx,overview);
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
