const escape = value => String(value ?? '').replace(/[&<>"']/g, ch => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
}[ch]));
const glyphs = {
  bolt: '<path d="m12 2-8 12h6l-1 8 10-13h-7l1-7Z"/>',
  spark: '<path d="m12 3 2.2 5.8L20 11l-5.8 2.2L12 19l-2.2-5.8L4 11l5.8-2.2L12 3Z"/><path d="m19 2 .8 2.2L22 5l-2.2.8L19 8l-.8-2.2L16 5l2.2-.8L19 2Z"/>',
  server: '<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 7.5h.01M7 16.5h.01"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  send: '<path d="M12 19V5m-6 6 6-6 6 6"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7v5l3 2"/>',
  folder: '<path d="M3 6h6l2 2h10v11a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V6Z"/>',
  tune: '<path d="M4 7h7m4 0h5M4 17h3m4 0h9"/><circle cx="13" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
  chat: '<path d="M4 4h16v12H9l-5 4V4Z"/>',
  file: '<path d="M6 3h8l4 4v14H6zM13 3v5h5M9 12h6M9 16h6"/>',
  check: '<path d="m5 12 4 4 10-10"/>'
};
function icon(name, size = 16) {
  return '<svg aria-hidden="true" width="' + size + '" height="' + size + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round">' + (glyphs[name] || '') + '</svg>';
}
function key() {
  return globalThis.crypto?.randomUUID?.() || String(Date.now()) + Math.random().toString(36).slice(2);
}
const settingsUI = {tab:'models', profile:null, sample:'今天清理了 8 条告警，明天继续跟进。'};
const archiveKey = 'worklog.assistant.history.v1';
let transcripts = {};
try {
  const parsed = JSON.parse(localStorage.getItem(archiveKey) || '{}');
  if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) transcripts = parsed;
} catch {}
function persist() {
  // Keep pending work until handled, while bounding finished conversational history.
  for (const [id,log] of Object.entries(transcripts)) {
    if(!Array.isArray(log)){delete transcripts[id];continue;}
    if(log.length<=80)continue;
    transcripts[id]=log.filter((m,i)=>i>=log.length-80||m.drafts?.some(d=>!d.saved));
  }
  try { localStorage.setItem(archiveKey, JSON.stringify(transcripts)); } catch {}
}
function logFor(id) {
  if (!Array.isArray(transcripts[id])) transcripts[id] = [];
  return transcripts[id];
}
function record(id, item) {
  const log = logFor(id);
  log.push({uid:key(), ...item});
  persist();
  return log.at(-1);
}
function profileOptions(profiles, id, blank) {
  return '<option value="">' + escape(blank) + '</option>' + profiles.map(p =>
    '<option value="' + escape(p.id) + '"' + (p.id === id ? ' selected' : '') + '>' + escape(p.name) + '</option>'
  ).join('');
}
function formField(label, input, help = '') {
  return '<label class="wa-field"><span>' + escape(label) + '</span>' + input + (help ? '<small>' + escape(help) + '</small>' : '') + '</label>';
}
function sectionTitle(iconName, title) {
  return '<h2 class="wa-card-title">' + icon(iconName,17) + escape(title) + '</h2>';
}
function getProfile(settings) {
  const rows = settings.profiles || [];
  if (settingsUI.profile === 'new') return null;
  return rows.find(p => p.id === settingsUI.profile) || rows.find(p => p.id === settings.chat_profile) || rows[0] || null;
}
function modelsHTML(ctx) {
  const s = ctx.state.settings || {};
  const rows = s.profiles || [], p = getProfile(s);
  const types=[['openai-compatible','OpenAI 兼容接口'],['openai','OpenAI']];
  if (p?.provider && !types.some(pair=>pair[0]===p.provider)) types.push([p.provider,p.provider]);
  const nav = rows.map(row => '<button type="button" class="wa-profile '+(row.id===p?.id?'active':'')+'" data-profile="'+escape(row.id)+'"><span>'+icon('server')+escape(row.name)+'</span><small>'+escape(row.model)+'</small></button>').join('');
  return '<div class="wa-model-layout"><aside class="wa-model-rail"><div class="wa-kicker">模型配置</div>'+nav+
    '<button class="wa-profile-add" type="button" data-profile="new">'+icon('plus',14)+'新建连接</button></aside>'+
    '<div class="wa-stack"><section class="wa-card">'+sectionTitle('server',p?'连接详情':'新建模型连接')+
    '<form data-wa-form="model" class="wa-form"><input type="hidden" name="id" value="'+escape(p?.id)+'">'+
    '<div class="wa-grid">'+formField('连接名称','<input name="name" required maxlength="80" placeholder="如：本地推理服务" value="'+escape(p?.name)+'">')+
    formField('服务类型','<select name="provider">'+types.map(([id,name])=>'<option value="'+escape(id)+'"'+(p?.provider===id?' selected':'')+'>'+escape(name)+'</option>').join('')+'</select>')+'</div>'+
    formField('接口地址','<input name="base_url" required type="url" spellcheck="false" placeholder="https://api.openai.com/v1" value="'+escape(p?.base_url)+'">')+
    '<div class="wa-grid">'+formField('模型 ID','<input name="model" required spellcheck="false" placeholder="输入服务提供的模型名称" value="'+escape(p?.model)+'">')+
    formField('API Key','<input name="api_key" type="password" autocomplete="new-password" spellcheck="false" placeholder="'+(p?.has_key?'已保存，留空沿用':'本地服务可留空')+'">')+'</div>'+
    (p?.has_key?'<label class="wa-toggle"><input name="clear_key" type="checkbox">移除已保存的密钥</label>':'')+
    '<div class="wa-actions"><button class="btn" type="button" data-wa="test-model">测试连接</button><button class="btn primary" type="submit">保存连接</button></div><output class="wa-output" data-wa-result="model" aria-live="polite"></output></form></section>'+
    '<section class="wa-card">'+sectionTitle('tune','模型分工')+'<form data-wa-form="defaults" class="wa-form"><div class="wa-grid">'+
    formField('对话录入','<select name="chat_profile">'+profileOptions(rows,s.chat_profile,'离线记录')+'</select>')+
    formField('报告汇总','<select name="report_profile">'+profileOptions(rows,s.report_profile,'与对话录入相同')+'</select>')+
    '</div><div class="wa-actions"><button class="btn" type="submit">保存选择</button></div></form></section></div></div>';
}
function prefsHTML(ctx) {
  const s=ctx.state.settings||{};
  return '<div class="wa-settings-pair"><section class="wa-card">'+sectionTitle('tune','助手行为')+
    '<form data-wa-form="preferences" class="wa-form">'+formField('写作偏好','<textarea name="preferences" rows="5" placeholder="例如：先写成果，保留项目名称与数量，每条进展一句话。">'+escape(s.preferences)+'</textarea>')+
    '<div class="wa-actions"><button class="btn" type="button" data-wa="reset-prefs">恢复默认偏好</button><button class="btn primary" type="submit">保存偏好</button></div></form>'+
    '<details class="wa-prompt"><summary>查看内置系统提示词 <span>'+escape(s.prompt_version||'')+'</span></summary><pre>'+escape(s.prompt||'')+'</pre></details></section>'+
    '<section class="wa-card">'+sectionTitle('spark','助手试运行')+
    '<form data-wa-form="trial" class="wa-form">'+formField('测试配置','<select name="id">'+profileOptions(s.profiles||[],s.chat_profile,'离线试运行')+'</select>')+
    formField('示例输入','<textarea rows="3" required name="message">'+escape(settingsUI.sample)+'</textarea>')+
    '<small class="wa-note">使用示例任务预览匹配结果，正式工作记录不会变更。</small><div class="wa-actions"><button class="btn" type="submit">运行示例</button></div></form><div data-wa-result="trial" class="wa-trial-result" role="status"></div></section></div>';
}
function collectorHTML(ctx) {
  const c=ctx.state.collector||{};
  return '<div class="wa-settings-pair"><section class="wa-card">'+sectionTitle('folder','Codex 工作项目')+
    '<form data-wa-form="collector" class="wa-form">'+formField('项目目录','<textarea name="projects" rows="5" spellcheck="false" placeholder="每行一个本机项目的完整路径">'+escape((c.projects||[]).join('\n'))+'</textarea>','仅采集这些本地项目的 Codex 回合。配置对话模型后可用它整理回复，否则预填来源文本。')+
    '<label class="wa-toggle"><input type="checkbox" name="enabled"'+(c.enabled?' checked':'')+'>每天自动起草</label>'+
    formField('起草时间（北京时间）','<input type="time" required name="time" value="'+escape(c.time||'18:00')+'">','工作手记运行时按时采集。')+
    '<div class="wa-actions"><button class="btn primary" type="submit">保存采集设置</button></div></form></section>'+
    '<section class="wa-card">'+sectionTitle('clock','采集与核对')+'<dl class="wa-meta"><dt>自动起草</dt><dd>'+ (c.enabled?'已启用':'未启用')+
    '</dd><dt>最近运行</dt><dd>'+escape(c.last_run||'尚无记录')+'</dd>'+(c.last_message?'<dt>运行结果</dt><dd>'+escape(c.last_message)+'</dd>':'')+'</dl>'+
    '<form class="wa-form" data-wa-form="inbox">'+formField('工作日期','<input type="date" required name="day" value="'+escape(ctx.day||ctx.today)+'">')+
    '<div class="wa-actions"><button class="btn" type="submit">打开待确认记录</button></div></form></section></div>';
}

let active = null;
const running = new Set();
const pendingSaves = new Set();
function contextId(ctx, opts) {
  return (ctx.workspace || 'personal') + '|'+ (opts.taskId ? 'task:'+opts.taskId : 'workspace');
}
export function syncAssistant(ctx) {
  if(!active||active.ctx.workspace!==ctx.workspace)return;
  active.ctx=ctx;
}
function activeJob(id) { return running.has(id); }
function drawerNode() { return document.getElementById('wa-assistant'); }
function scrollBottom() {
  requestAnimationFrame(()=>{const node=drawerNode()?.querySelector('.wa-chat-feed');if(node)node.scrollTop=node.scrollHeight;});
}
function closeDrawer() {
  const returnTo=active?.returnTo;
  drawerNode()?.remove();
  document.querySelector('.wa-backdrop')?.remove();
  document.removeEventListener('keydown',drawerKeydown);
  active=null;
  if(returnTo?.isConnected) returnTo.focus({preventScroll:true});
}
function drawerKeydown(e) {
  if(e.key==='Escape' && !document.querySelector('dialog[open], [aria-modal="true"]:not(#wa-assistant)'))closeDrawer();
}
function contextTask(a) {return (a.ctx.state.tasks||[]).find(t=>t.id===a.opts.taskId);}
function chatHeader(a) {
  const t=contextTask(a), model=a.ctx.state.settings||{};
  const p=(model.profiles||[]).find(p=>p.id===model.chat_profile);
  const editing=(a.ctx.state.entries||[]).find(item=>item.id===a.opts.entryId);
  const subtitle=(t?t.title:'工作空间')+(editing?' · '+editing.day:'');
  return '<div class="wa-drawer-head"><div class="wa-avatar">'+icon('spark',19)+'</div><div class="wa-heading-group"><h2>工作助手</h2><p title="'+escape(subtitle)+'">'+escape(subtitle)+'</p></div>'+
    '<button class="wa-icon-btn" type="button" data-drawer="close" aria-label="关闭工作助手">'+icon('close',17)+'</button></div>'+
    '<div class="wa-drawer-tabs"><button data-tab="chat" class="'+(a.tab==='chat'?'active':'')+'" type="button">'+icon('chat',14)+'对话</button><button data-tab="codex" class="'+(a.tab==='codex'?'active':'')+'" type="button">'+icon('folder',14)+'Codex 取材</button>'+
    '<span class="wa-mode" title="'+escape(p?.name||'使用离线记录模式')+'">'+escape(p?.name||'离线记录')+'</span></div>';
}
function draftCard(a,msg,draft,idx) {
  const plan=(a.ctx.state.plans||[]).find(p=>p.id===draft.plan_id);
  const content=(draft.detail && draft.detail!==draft.title) ? '<p>'+escape(draft.detail)+'</p>':'';
  return '<div class="wa-draft"><div class="wa-draft-label">'+icon('file',13)+escape(draft.saved?'已保存':draft.entry_id||draft.id?'修订草稿':'进展草稿')+'</div>'+
    '<strong>'+escape(draft.title||'未命名进展')+'</strong>'+content+
    '<div class="wa-draft-meta"><time>'+escape(draft.day)+'</time><span>'+escape(plan?.title||'待选择周计划')+'</span></div>'+
    (draft.saved?'':'<div class="wa-actions">'+(draft.plan_id?'<button class="btn primary" type="button" data-confirm-index="'+idx+'" data-msg="'+escape(msg.uid)+'">确认写入</button>':'')+
    '<button class="btn" type="button" data-draft-index="'+idx+'" data-msg="'+escape(msg.uid)+'">'+(draft.plan_id?'编辑':'选择周目标并编辑')+'</button></div>')+'</div>';
}
function statusName(code){return ({active:'进行中',paused:'挂起',dropped:'放弃',done:'完成'})[code]||code;}
function chatMessage(a,m){
  if(m.kind==='snapshot'){
    return '<article class="wa-message wa-bot"><div class="wa-author">'+icon('file',13)+' 报告快照</div><strong>'+escape(m.label||'已发送到当前对话')+'</strong><details class="wa-snapshot"><summary>查看报告正文</summary><pre>'+escape(m.content)+'</pre></details></article>';
  }
  const role=m.role==='user'?'wa-user':'wa-bot';
  const buttons=(m.drafts||[]).map((d,i)=>draftCard(a,m,d,i)).join('');
  const t=(a.ctx.state.tasks||[]).find(t=>t.id===m.status_change?.task_id);
  const status=m.status_change?'<div class="wa-draft"><div class="wa-draft-label">状态变更</div><strong>'+escape(t?.title||'任务')+' · '+escape(statusName(m.status_change.status))+'</strong>'+
    (m.statusDone?'<small>已更新</small>':'<button class="btn" type="button" data-status-msg="'+escape(m.uid)+'">确认变更</button>')+'</div>':'';
  return '<article class="wa-message '+role+'">'+(m.role==='user'?'':'<div class="wa-author">'+icon('spark',12)+' '+escape(m.mode==='offline'?'离线助手':'工作助手')+'</div>')+
    '<div class="wa-message-text">'+escape(m.content)+'</div>'+buttons+status+'</article>';
}
function chatHTML(a) {
  const history=logFor(a.key);
  const t=contextTask(a);
  const empty='<div class="wa-chat-empty"><div class="wa-empty-mark">'+icon('spark',23)+'</div><h3>'+ (t?'记录任务进展':'今天推进了什么？')+'</h3><p>'+ (t?'说说这项工作的进展，助手会整理到对应的周目标。':'可以记一条工作进展，也可以查询已经确认的工作记录。')+'</p><div class="wa-quick">'+
    '<button type="button" data-example="'+escape(t?'这个任务今天有什么进展？':'今天工作进展如何？')+'">查看今天进展</button>'+
    '<button type="button" data-example="给我看本周周报">查看本周周报</button></div></div>';
  return '<div class="wa-chat-feed" aria-live="polite">'+(history.length?history.map(m=>chatMessage(a,m)).join(''):empty)+(activeJob(a.key)?'<div class="wa-thinking">正在整理…</div>':'')+'</div>'+
    '<form class="wa-composer"><textarea name="message" rows="2" aria-label="发送给工作助手" placeholder="记录进展，或询问工作情况…">'+escape(a.composer||'')+'</textarea>'+
    '<div><small>Enter 发送 · Shift + Enter 换行</small><button type="submit" class="wa-send" aria-label="发送消息"'+(activeJob(a.key)?' disabled':'')+'>'+icon('send',16)+'</button></div></form>';
}
function inboxHTML(a) {
  let body='';
  if(a.loading)body='<p class="wa-note">正在读取候选记录…</p>';
  else if(a.inboxError) body='<p class="wa-error">'+escape(a.inboxError)+'</p>';
  else {
    const list=(a.items||[]).filter(v=>v.status==='pending');
    body=list.map(d=>{
      const taskPlan=(a.ctx.state.plans||[]).find(p=>p.id===d.plan_id);
      return '<article class="wa-candidate"><small>'+icon('folder',13)+' '+escape(d.project)+'</small><strong>'+escape(d.title)+'</strong>'+
        (d.detail&&d.detail!==d.title?'<p>'+escape(d.detail)+'</p>':'')+
        '<div class="wa-draft-meta"><span>'+escape(taskPlan?.title||'待选择周计划')+'</span></div>'+
        '<div class="wa-actions"><button class="btn" type="button" data-candidate="'+escape(d.id)+'">编辑并确认</button><button class="wa-link" type="button" data-source="'+escape(d.id)+'">查看来源</button><button class="wa-link" type="button" data-ignore="'+escape(d.id)+'">忽略</button></div>'+
        '<div class="wa-source" role="status" hidden></div><details class="wa-edit-candidate"><summary>修改待确认草稿</summary>'+
        '<form class="wa-form" data-candidate-edit="'+escape(d.id)+'">'+formField('标题','<input name="title" required value="'+escape(d.title)+'">')+
        formField('详情','<textarea name="detail" rows="3">'+escape(d.detail)+'</textarea>')+
        '<div class="wa-actions"><button class="btn" type="submit">暂存修改</button></div></form></details></article>';
    }).join('');
    if(!body)body='<div class="wa-inbox-empty">'+icon('folder',24)+'<h3>当天暂无待确认记录</h3><p>可手动采集所选本地项目的 Codex 活动。</p></div>';
  }
  return '<div class="wa-inbox"><form class="wa-inbox-tool"><label>工作日期<input name="day" type="date" aria-label="采集工作日期" value="'+escape(a.day)+'" required></label>'+
    '<button class="btn primary" type="submit"'+(a.collecting?' disabled':'')+'>'+escape(a.collecting?'采集中…':'采集当日记录')+'</button></form>'+
    (a.lastMessage?'<p class="wa-inbox-info" role="status">'+escape(a.lastMessage)+'</p>':'')+
    body+'<div class="wa-inbox-settings"><button type="button" class="wa-link" data-drawer="settings">'+icon('tune',14)+' 设置采集项目</button></div></div>';
}
function paint(a,scroll=false){
  const el=drawerNode();if(!el||a!==active)return;
  const formerScroll=el.querySelector('.wa-chat-feed')?.scrollTop||0;
  el.innerHTML=chatHeader(a)+(a.tab==='chat'?chatHTML(a):inboxHTML(a));
  if(a.tab==='chat'){
    const feed=el.querySelector('.wa-chat-feed');
    if(scroll)scrollBottom();else if(feed)feed.scrollTop=formerScroll;
  }
}
async function loadInbox(a) {
  const day=a.day, generation=++a.inboxGeneration;
  a.loading=true;a.inboxError='';paint(a);
  try{const r=await a.ctx.api('collector.list',{day});if(a.day===day&&a.inboxGeneration===generation)a.items=r.items||[];}
  catch(err){if(a.inboxGeneration===generation)a.inboxError=err.message;}
  finally{if(a.inboxGeneration===generation){a.loading=false;paint(a);}}
}
async function submitMessage(a,message) {
  message=String(message||'').trim();
  if(!message||activeJob(a.key))return;
  const thread=logFor(a.key), prev=thread.at(-1);
  const old=thread.filter(x=>x.role==='assistant'||x.role==='user').slice(-12).map(x=>({role:x.role,content:x.content}));
  record(a.key,{role:'user',content:message});
  a.composer='';running.add(a.key);paint(a,true);
  try{
    if (/^(确认(写入|记录|保存|全部)?|保存(草稿)?|记入日报|写入日报)[。！!\s]*$/.test(message) && prev?.role==='assistant' && prev.drafts?.some(d=>!d.saved)){
      let saved=0,unassigned=0;
      for(const [i,d] of prev.drafts.entries()){
        if(d.saved)continue;
        if(!d.plan_id){unassigned++;continue;}
        await saveDraft(a,prev,i);saved++;
      }
      const note=[saved?'已写入 '+saved+' 条进展。':'',unassigned?'另有 '+unassigned+' 条待选择周目标，可从上方草稿卡片补全。':''].join('');
      record(a.key,{role:'assistant',content:note});if(saved)await a.ctx.refresh();
      return;
    }
    if (/^确认(变更|修改|切换)?[。！!\s]*$/.test(message) && prev?.status_change && !prev.statusDone){
      await applyStatus(a,prev);
      record(a.key,{role:'assistant',content:'任务状态已更新为「'+statusName(prev.status_change.status)+'」。'});
      return;
    }
    const result=await a.ctx.api('assistant.chat',{message,day:a.opts.day||a.ctx.today,task_id:a.opts.taskId||'',entry_id:a.opts.entryId||'',view_day:a.opts.viewDay||'',history:old});
    const body=result.reply||result.message||result.report?.text||'';
    const report=result.report?.text;
    record(a.key,{role:'assistant',content:report&&!body.includes(report)?body+'\n\n'+report:body,mode:result.mode,drafts:result.drafts||[],status_change:result.status_change});
  }catch(err){record(a.key,{role:'assistant',content:'这次请求未完成。'+(err.message||'请重试。')});a.composer=message;}
  finally{running.delete(a.key);if(active?.key===a.key){paint(active,true);drawerNode()?.querySelector('.wa-composer textarea')?.focus({preventScroll:true});}}
}
async function applyStatus(a,msg){
  const sc=msg.status_change, task=(a.ctx.state.tasks||[]).find(t=>t.id===sc.task_id);
  if(!task)throw Error('找不到这项任务，请刷新后再试。');
  await a.ctx.api('task.status',{id:sc.task_id,status:sc.status,expected_updated_at:task.updated_at});
  msg.statusDone=true;persist();await a.ctx.refresh();paint(a);
}
function draftToken(msg,index){return 'chat-'+msg.uid+'-'+index;}
async function saveDraft(a,msg,idx){
  const d=msg?.drafts?.[Number(idx)];
  if(!d||d.saved)return;
  const token=draftToken(msg,idx);
  if(pendingSaves.has(token))throw Error('这条进展正在保存，请稍候。');
  if(!d.plan_id)throw Error('请先为进展选择工作当周的计划项。');
  pendingSaves.add(token);
  try{
    const p={day:d.day,plan_id:d.plan_id,title:d.title,detail:d.detail||'',attachments:d.attachments||[],source:d.source||'assistant',client_token:token};
    if(d.id||d.entry_id){p.id=d.entry_id||d.id;if(d.expected_updated_at)p.expected_updated_at=d.expected_updated_at;}
    const result=await a.ctx.api('entry.save',p);
    d.saved=true;d.savedEntryId=result.id;
  }finally{pendingSaves.delete(token);persist();}
}
function openDraft(a,uid,i){
  const msg=logFor(a.key).find(m=>m.uid===uid), draft=msg?.drafts?.[Number(i)];
  if(!draft||draft.saved)return;
  const id=draft.entry_id||draft.id;
  const original=id?(a.ctx.state.entries||[]).find(e=>e.id===id):null;
  if(id&&!original){a.ctx.toast('找不到原进展，请刷新后重新查询。');return;}
  if(original && draft.expected_updated_at && draft.expected_updated_at!==original.updated_at){
    a.ctx.toast('原进展已更新，请重新生成修订草稿。');return;
  }
  const initial={...draft};
  if(!original)delete initial.id;
  initial._submit=p=>a.ctx.api('entry.save',{...p,client_token:draftToken(msg,i)});
  initial._afterSave=(saved)=>{draft.saved=true;draft.savedEntryId=saved?.id;persist();paint(a);};
  a.ctx.openEntry(original,a.opts.taskId||null,initial);
}
function openCandidate(a,id){
  const candidate=(a.items||[]).find(d=>d.id===id);
  if(!candidate)return;
  const {day,plan_id,title,detail,source,attachments}=candidate;
  a.ctx.openEntry(null,null,{day,plan_id,title,detail,attachments:attachments||[],source:source||'codex',
    _submit:p=>a.ctx.api('collector.confirm',{...p,id}),
    _afterSave:()=>loadInbox(a)});
}
async function runCollector(a) {
  if(a.collecting)return;
  a.collecting=true;a.lastMessage='';paint(a);
  const day=a.day;
  try{
    const r=await a.ctx.api('collector.run',{day});
    if(a.day===day)a.lastMessage=r.message||('新增 '+(r.added||0)+' 条候选记录');
    await a.ctx.refresh();
  }catch(err){a.lastMessage=err.message;}
  finally{a.collecting=false;await loadInbox(a);}
}
function bindDrawer(el,a) {
  el.addEventListener('click',async e=>{
    const b=e.target.closest('button');if(!b||active!==a)return;
    try{
      if(b.dataset.drawer==='close'){closeDrawer();return;}
      if(b.dataset.drawer==='settings'){closeDrawer();settingsUI.tab='collector';a.ctx.go('settings');return;}
      if(b.dataset.tab){a.tab=b.dataset.tab;if(a.tab==='codex')await loadInbox(a);else paint(a,true);return;}
      if(b.dataset.example){await submitMessage(a,b.dataset.example);return;}
      if(b.hasAttribute('data-confirm-index')){
        const m=logFor(a.key).find(m=>m.uid===b.dataset.msg);b.disabled=true;
        try{await saveDraft(a,m,b.dataset.confirmIndex);await a.ctx.refresh();paint(a);a.ctx.toast('进展已记录');}finally{b.disabled=false;}
        return;
      }
      if(b.hasAttribute('data-draft-index')){openDraft(a,b.dataset.msg,b.dataset.draftIndex);return;}
      if(b.dataset.statusMsg){
        const m=logFor(a.key).find(m=>m.uid===b.dataset.statusMsg);
        if(m&&!m.statusDone&&m.status_change){
          b.disabled=true;
          try{await applyStatus(a,m);}
          finally{b.disabled=false;}
        }
        return;
      }
      if(b.dataset.candidate){openCandidate(a,b.dataset.candidate);return;}
      if(b.dataset.source){
        const box=b.closest('article').querySelector('.wa-source');
        if(!box.hidden){box.hidden=true;b.textContent='查看来源';return;}
        b.disabled=true;
        try{const ref=await a.ctx.api('collector.source',{id:b.dataset.source});box.textContent=ref.raw||'无可读正文';box.hidden=false;b.textContent='收起来源';}
        finally{b.disabled=false;}return;
      }
      if(b.dataset.ignore){b.disabled=true;try{await a.ctx.api('collector.ignore',{id:b.dataset.ignore});await loadInbox(a);}finally{b.disabled=false;}}
    }catch(err){errorNote(a.ctx,err);}
  });
  el.addEventListener('input',e=>{if(e.target.matches('.wa-composer textarea'))a.composer=e.target.value;});
  el.addEventListener('change',async e=>{if(e.target.matches('.wa-inbox-tool input[name=day]')&&e.target.value){a.day=e.target.value;a.lastMessage='';await loadInbox(a);}});
  el.addEventListener('keydown',e=>{
    if(e.target.matches('.wa-composer textarea')&&e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&e.keyCode!==229){e.preventDefault();e.target.form.requestSubmit();}
  });
  el.addEventListener('submit',async e=>{
    e.preventDefault();
    if(e.target.matches('[data-candidate-edit]')){
      const f=e.target, b=e.submitter;if(b)b.disabled=true;
      try{await a.ctx.api('collector.update',{id:f.dataset.candidateEdit,title:f.elements.title.value,detail:f.elements.detail.value});a.ctx.toast('草稿修改已保存');await loadInbox(a);}
      catch(err){errorNote(a.ctx,err);}finally{if(b)b.disabled=false;}return;
    }
    if(e.target.matches('.wa-composer'))await submitMessage(a,e.target.elements.message.value);
    if(e.target.matches('.wa-inbox-tool')){a.day=e.target.elements.day.value;await runCollector(a);}
  });
}
export function openAssistant(ctx,opts={}) {
  const previous=document.activeElement;
  const id=contextId(ctx,opts);
  const retained=active?.key===id?active.composer:'';
  if(active)closeDrawer();
  const a={ctx,opts,key:id,tab:opts.mode==='codex'?'codex':'chat',day:opts.day||ctx.day||ctx.today,returnTo:previous,
    composer:opts.message||retained||'',items:[],inboxGeneration:0};
  active=a;
  if(opts.reportText){record(id,{kind:'snapshot',label:opts.reportTitle||'已发送到当前对话',content:String(opts.reportText)});}
  const backdrop=document.createElement('div');backdrop.className='wa-backdrop';backdrop.addEventListener('click',closeDrawer);document.body.append(backdrop);
  const el=document.createElement('aside');el.id='wa-assistant';el.className='wa-drawer';el.setAttribute('role','dialog');el.setAttribute('aria-label','工作助手');
  document.body.append(el);document.addEventListener('keydown',drawerKeydown);bindDrawer(el,a);paint(a,true);
  if(a.tab==='codex')void loadInbox(a);else el.querySelector('.wa-composer textarea')?.focus({preventScroll:true});
}
export function renderSettings(ctx) {
  const tabs=[['models','模型连接'],['preferences','助手提示词'],['collector','Codex 取材']];
  return '<div class="wa-settings" id="wa-settings"><header class="wa-page-head"><h1>设置</h1></header><nav class="wa-tabs" aria-label="设置分类">'+
    tabs.map(([id,label])=>'<button type="button" data-wa-tab="'+id+'" class="'+(settingsUI.tab===id?'active':'')+'">'+label+'</button>').join('')+
    '</nav><div class="wa-settings-body">'+({models:modelsHTML,preferences:prefsHTML,collector:collectorHTML}[settingsUI.tab])(ctx)+'</div></div>';
}
function errorNote(ctx, error) {
  ctx.toast(error?.message || String(error || '操作失败'));
}
function rerenderSettings(ctx) {
  const el=document.getElementById('wa-settings');
  if (el) { el.outerHTML=renderSettings(ctx); bindSettings(ctx); }
}
function modelPayload(form) {
  const data=Object.fromEntries(new FormData(form));
  if (!data.id) delete data.id;
  data.clear_key=!!form.elements.clear_key?.checked;
  return data;
}
export function bindSettings(ctx) {
  const root=document.getElementById('wa-settings');
  if (!root || root.dataset.bound) return;
  root.dataset.bound='1';
  root.addEventListener('click',async e=>{
    const b=e.target.closest('button');
    if(!b) return;
    if (b.dataset.waTab) {settingsUI.tab=b.dataset.waTab;rerenderSettings(ctx);return;}
    if (b.dataset.profile) {settingsUI.profile=b.dataset.profile;rerenderSettings(ctx);return;}
    if(b.dataset.wa==='reset-prefs') {
      const field=b.form.elements.preferences; field.value=''; field.focus(); return;
    }
    if(b.dataset.wa!=='test-model'||!b.form.reportValidity())return;
    const out=root.querySelector('[data-wa-result="model"]');
    b.disabled=true;out.textContent='正在测试连接…';
    try { const res=await ctx.api('model.test',modelPayload(b.form));out.textContent=res.message||(res.ok?'连接成功':'连接失败');out.dataset.ok=String(!!res.ok); }
    catch(err){out.textContent=err.message;out.dataset.ok='false';}finally{b.disabled=false;}
  });
  root.addEventListener('submit',async e=>{
    const form=e.target.closest('form[data-wa-form]');
    if(!form)return;
    e.preventDefault();
    const action=form.dataset.waForm, data=Object.fromEntries(new FormData(form)), submit=e.submitter;
    if(submit)submit.disabled=true;
    try {
      if(action==='inbox'){openAssistant(ctx,{day:data.day,mode:'codex'});return;}
      if(action==='trial'){
        settingsUI.sample=data.message;
        const out=root.querySelector('[data-wa-result="trial"]');out.textContent='正在试运行…';
        try{
          const result=await ctx.api('model.trial',data);
          out.innerHTML='<strong>'+escape(result.mode==='offline'?'离线预览':'模型预览')+'</strong><p>'+escape(result.reply||result.message)+'</p>'+
            (result.drafts||[]).map(d=>'<div class="wa-trial-draft"><b>'+escape(d.title)+'</b><p>'+escape(d.detail)+'</p></div>').join('');
        }catch(err){out.textContent=err.message;}return;
      }
      if(action==='model'){
        const res=await ctx.api('model.save',modelPayload(form));settingsUI.profile=res.profile?.id||res.id||null;
      }else if(action==='defaults'){await ctx.api('model.default',data);}
      else if(action==='preferences'){await ctx.api('model.prefs',{preferences:data.preferences});}
      else if(action==='collector'){await ctx.api('collector.save',{projects:data.projects.split(/\r?\n/).map(x=>x.trim()).filter(Boolean),enabled:form.elements.enabled.checked,time:data.time});}
      await ctx.refresh();ctx.toast('设置已保存');
    }catch(err){errorNote(ctx,err);}finally{if(submit)submit.disabled=false;}
  });
}
