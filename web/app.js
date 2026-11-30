import {renderTasks, renderTask, renderPlan, bindTasks, openEntry} from './tasks.js';
import {renderReport, bindReport} from './reports.js';
import {renderSettings, bindSettings, openAssistant, syncAssistant} from './assistant.js';

const paths = {
  home:'<rect x="3" y="3" width="8" height="8" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="11" width="7" height="10" rx="1.5"/><rect x="3" y="14" width="8" height="7" rx="1.5"/>',
  tasks:'<path d="m3 7 9-4 9 4-9 4zM3 12l9 4 9-4M3 17l9 4 9-4"/>',
  plan:'<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4m10-4v4M3 10h18m-14 5 2 2 4-4"/>',
  day:'<path d="M6 3h9l3 3v15H6zM14 3v4h4M9 11h6m-6 4h6"/>',
  week:'<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18m-13 4v3m4-3v3m4-3v3"/>',
  month:'<path d="M4 20V4m0 16h16M8 16v-4m5 4V8m5 8V5"/>',
  year:'<path d="M4 5h6a3 3 0 0 1 2 1 3 3 0 0 1 2-1h6v14h-6a3 3 0 0 0-2 1 3 3 0 0 0-2-1H4zM12 6v14"/>',
  settings:'<path d="M4 6h16M4 12h16M4 18h16"/><circle cx="8" cy="6" r="2" fill="currentColor"/><circle cx="16" cy="12" r="2" fill="currentColor"/><circle cx="10" cy="18" r="2" fill="currentColor"/>',
  spark:'<path d="m12 3 2 5 5 2-5 2-2 5-2-5-5-2 5-2zM18 16l1 2 2 1-2 1-1 2-1-2-2-1 2-1z"/>',
  back:'<path d="m14 6-6 6 6 6"/>',next:'<path d="m10 6 6 6-6 6"/>',down:'<path d="m6 9 6 6 6-6"/>'
};
const labels={home:'本周总览',tasks:'任务库',task:'任务详情',plan:'周计划',day:'日报',week:'周报',month:'月报',year:'年报',settings:'设置'};
const statusLabel={active:'进行中',paused:'挂起',dropped:'放弃',done:'完成'};
const periods=['day','week','month','year'];
const view=document.querySelector('#view');
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const icon=id=>'<svg class="ico" viewBox="0 0 24 24" aria-hidden="true">'+(paths[id]||'')+'</svg>';
const dayOfDate=d=>[d.getFullYear(),String(d.getMonth()+1).padStart(2,'0'),String(d.getDate()).padStart(2,'0')].join('-');
function shift(day,n){const d=new Date(day+'T12:00:00');d.setDate(d.getDate()+n);return dayOfDate(d);}
const week=day=>shift(day,-(new Date(day+'T12:00:00').getDay()+6)%7);
const dayLabel=d=>d.slice(5).replace('-','.');
const dateLabel=d=>Number(d.slice(5,7))+'月'+Number(d.slice(8))+'日';
const shortWeekday=d=>'周'+'日一二三四五六'[new Date(d+'T12:00:00').getDay()];
let workspace=localStorage.getItem('work-journal.workspace')||'demo';
if(!['personal','demo'].includes(workspace))workspace='personal';
let seq=0, latest=null, toastTimeout;
function nav(page,opts={}){
  const params=new URLSearchParams(Object.entries(opts).filter(([,v])=>v!==null&&v!==undefined&&v!==''));
  return '#'+page+(params.size?'?'+params.toString():'');
}
function route(){
  const raw=location.hash.slice(1).split('?'), params=new URLSearchParams(raw[1]||'');
  return {page:Object.hasOwn(labels,raw[0])?raw[0]:'home',id:params.get('id'),day:params.get('day'),focus:params.get('focus')};
}
async function result(response){
  const data=await response.json().catch(()=>({error:'本机服务未返回有效数据'}));
  if(!response.ok)throw new Error(data.error||'操作失败');
  return data;
}
function api(action,payload={}){
  return fetch('/api/'+encodeURIComponent(action),{method:'POST',headers:{'Content-Type':'application/json','X-Workspace':workspace},body:JSON.stringify(payload)}).then(result);
}
function upload(file){
  return fetch('/api/upload?name='+encodeURIComponent(file.name),{method:'POST',headers:{'X-Workspace':workspace},body:file}).then(result);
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
function hrefTask(id,day){return nav('task',{id,day});}
function navbar(){
  const groups={'primary-nav':['home','tasks','plan'],'report-nav':periods,'settings-nav':['settings']};
  for(const[id,pages]of Object.entries(groups)){
    document.getElementById(id).innerHTML=pages.map(k=>'<a class="nav-item" data-page="'+k+'" href="'+nav(k)+'">'+icon(k)+'<span>'+labels[k]+'</span></a>').join('');
  }
  document.getElementById('workspace').value=workspace;
  document.getElementById('space-label').textContent=workspace==='demo'?'示例工作区':'';
  document.getElementById('assistant-toggle').innerHTML=icon('spark')+'工作助手';
}
function top(page){
  document.title=labels[page]+' · 工作手记';
  document.getElementById('crumb-current').textContent=labels[page];
  document.querySelectorAll('.nav-item').forEach(a=>{
    if(a.dataset.page===(page==='task'?'tasks':page))a.setAttribute('aria-current','page');
    else a.removeAttribute('aria-current');
  });
}
function empty(text,caption,page){
  return '<p class="empty-msg">'+text+(page?' <a href="'+nav(page)+'">'+caption+'</a>':'')+'</p>';
}
function home(ctx){
  const {tasks,plans,entries}=ctx.state;const monday=week(ctx.day),sunday=shift(monday,6);
  const taskMap=new Map(tasks.map(t=>[t.id,t])), planMap=new Map(plans.map(p=>[p.id,p]));
  const taskName=p=>taskMap.get(p.task_id)?.title||'任务';
  const weekly=plans.filter(p=>p.week===monday).sort((a,b)=>(a.status==='done')-(b.status==='done')||(a.due||'9999').localeCompare(b.due||'9999')||a.title.localeCompare(b.title,'zh'));
  const work=entries.filter(e=>e.day>=monday&&e.day<=sunday).sort((a,b)=>b.day.localeCompare(a.day)||b.created_at.localeCompare(a.created_at));
  const statusCount=Object.fromEntries(Object.keys(statusLabel).map(k=>[k,weekly.filter(p=>p.status===k).length]));
  const groups=Map.groupBy?Map.groupBy(work,e=>e.day):work.reduce((m,e)=>m.set(e.day,[...(m.get(e.day)||[]),e]),new Map());
  const ranges='<div class="range-control"><button type="button" data-week="-1" aria-label="上一周">'+icon('back')+'</button><button type="button" data-week="0">本周</button><button type="button" data-week="1" aria-label="下一周">'+icon('next')+'</button></div>';
  const planUrl=nav('plan',{day:ctx.day});
  const list=weekly.map(p=>{
    const these=work.filter(e=>e.plan_id===p.id);
    return '<details class="goal-card"><summary class="goal-summary"><span><strong>'+esc(p.title)+'</strong><small>'+esc(taskName(p))+(p.origin==='carried'?' · 上周延续':'')+'</small></span><time>'+esc(p.due?dayLabel(p.due):'—')+'</time><span class="status-tag '+esc(p.status)+'">'+esc(statusLabel[p.status])+'</span>'+icon('down')+'</summary><div class="goal-body">'+(these.length?'<ul>'+these.map(e=>'<li>'+esc(dayLabel(e.day))+'　'+esc(e.title)+(e.attachments?.length?' · '+e.attachments.length+' 个附件':'')+'</li>').join('')+'</ul>':'本周暂无已确认进展。<br>')+'<a class="text-link" href="'+hrefTask(p.task_id,ctx.day)+'">查看任务时间线</a></div></details>';
  }).join('');
  const days=Array.from(groups,([d,items])=>'<div class="day-block"><div class="day-stamp"><b>'+esc(dayLabel(d))+'</b><span>'+shortWeekday(d)+'</span></div><div class="day-items">'+items.map(e=>{
    const p=planMap.get(e.plan_id);
    return '<div class="entry-summary"><a href="'+(p?nav('task',{id:p.task_id,day:e.day,focus:e.id}):nav('day',{day:e.day}))+'">'+esc(e.title)+'</a><small>'+esc(p?.title||'')+(e.attachments?.length?' · '+e.attachments.length+' 个附件':'')+'</small></div>';
  }).join('')+'</div></div>').join('');
  const deadlines=weekly.filter(p=>p.due&&!['done','dropped'].includes(p.status)).sort((a,b)=>a.due.localeCompare(b.due)).slice(0,4);
  return '<div class="home-head"><div><h1>本周总览</h1><p class="home-range">'+monday.slice(0,4)+' 年 · '+dateLabel(monday)+' — '+dateLabel(sunday)+'</p></div>'+ranges+'</div>'+
    '<div class="home-grid"><div class="home-left"><section class="home-card"><div class="home-card-head"><h2>本周计划</h2><a href="'+planUrl+'">进入周计划</a></div>'+
    (weekly.length?'<div class="goal-head"><span>目标 / 任务</span><span>截止</span><span>状态</span><span></span></div>'+list:empty('本周还没有目标。已有任务可在周计划中选入。','打开任务库','tasks'))+'</section>'+
    '<section class="home-card daily-card"><div class="home-card-head"><h2>每日进展</h2><a href="'+nav('day',{day:ctx.day})+'">查看日报</a></div>'+(days||empty('本周暂无已确认的进展。','填写日报','day'))+'</section></div>'+
    '<aside class="home-right"><section class="home-card"><div class="home-card-head"><h2>目标进度</h2></div><div class="week-count"><b>'+statusCount.done+'</b> / '+weekly.length+' 项已完成</div><div class="goal-bar">'+['done','active','paused','dropped'].filter(k=>statusCount[k]).map(k=>'<i class="'+k+'" style="flex:'+statusCount[k]+'"></i>').join('')+'</div><div class="legend">'+['active','done','paused','dropped'].map(k=>'<span class="status-tag '+k+'">'+statusLabel[k]+'<b>'+statusCount[k]+'</b></span>').join('')+'</div></section>'+
    '<section class="home-card"><div class="home-card-head"><h2>目标截止日</h2></div>'+(deadlines.length?'<ul class="deadlines">'+deadlines.map(p=>'<li><a href="'+hrefTask(p.task_id,ctx.day)+'">'+esc(p.title)+'</a><time>'+esc(dayLabel(p.due))+'</time></li>').join('')+'</ul>':empty('本周目标没有待跟进的截止日。'))+'</section></aside></div>';
}
async function refresh(){
  const mySeq=++seq;const r=route();top(r.page);
  try{
    const state=await api('state',r.day?{day:r.day}:{});
    if(mySeq!==seq)return;
    const ctx={...r,day:r.day||state.today,today:state.today,state,workspace,esc,week,shift,go,api,refresh,upload,toast,fileUrl:id=>'/files/'+encodeURIComponent(id)+'?space='+workspace};
    ctx.openEntry=(entry=null,task=null,initial={})=>openEntry(ctx,entry,task,initial);
    ctx.openAssistant=(opts={})=>openAssistant(ctx,opts);
    latest=ctx;
    syncAssistant(ctx);
    const renderer={home,tasks:renderTasks,task:renderTask,plan:renderPlan,settings:renderSettings}[r.page]||renderReport;
    const html=await renderer(ctx);if(mySeq!==seq)return;
    view.innerHTML=html;
    if(['tasks','task','plan'].includes(r.page))bindTasks(ctx);
    if(periods.includes(r.page))await bindReport(ctx);
    if(r.page==='settings')await bindSettings(ctx);
    if(r.page==='home')view.querySelectorAll('[data-week]').forEach(b=>b.onclick=()=>{const amount=Number(b.dataset.week);go('home',{day:amount?shift(week(ctx.day),amount*7):ctx.today});});
  }catch(error){
    if(mySeq!==seq)return;
    view.innerHTML='<section class="home-card"><div class="home-card-head"><h2>页面暂时无法打开</h2></div><p class="empty-msg">'+esc(error.message)+'　<button class="btn" id="retry">重试</button></p></section>';
    document.querySelector('#retry').onclick=refresh;
  }
}
navbar();window.addEventListener('hashchange',()=>{document.querySelector('#sidebar').classList.remove('open');refresh();});
document.querySelector('#workspace').onchange=e=>{localStorage.setItem('work-journal.workspace',e.target.value);location.replace(location.pathname+'#home');location.reload();};
document.querySelector('#assistant-toggle').onclick=()=>latest?.openAssistant(latest.page==='task'?{taskId:latest.id}:{});
document.querySelector('#menu-toggle').onclick=()=>document.querySelector('#sidebar').classList.toggle('open');
document.querySelector('.main-shell').addEventListener('click',e=>{if(e.target.id!=='menu-toggle')document.querySelector('#sidebar').classList.remove('open');});
refresh();
