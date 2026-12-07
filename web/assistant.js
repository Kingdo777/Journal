import {MIN_DAY, MAX_DAY, inRange} from './date-range.js';
import {escapeHTML as escape, linkifyText} from './text-links.js';
import {renderMarkdown} from './markdown.js';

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
export const showCodexCollection = false;
const settingsUI = {profile:null};
const archiveKey = 'worklog.assistant.history.v1';
const threadKey = 'personal|workspace';
const missingModelReply = '模型不可用，请先添加模型。';
let transcripts = {};
try {
  const parsed = JSON.parse(localStorage.getItem(archiveKey) || '{}');
  if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) transcripts = parsed;
} catch {}
// Old task conversations have no timestamps. Keep their original message order and task identity.
const oldTaskMessages=[];
for(const [id,messages] of Object.entries(transcripts)){
  if(id.startsWith('personal|task:')&&Array.isArray(messages)){
    for(const message of messages){
      oldTaskMessages.push({...message,taskId:id.slice('personal|task:'.length),fromTaskHistory:true});
    }
    delete transcripts[id];
  }
}
if(oldTaskMessages.length){
  transcripts[threadKey]=[...oldTaskMessages,...logFor(threadKey)];
  persist();
}
function persist() {
  // Keep pending work until handled, while bounding finished conversational history.
  for (const [id,log] of Object.entries(transcripts)) {
    if(!Array.isArray(log)){delete transcripts[id];continue;}
    if(log.length<=80)continue;
    transcripts[id]=log.filter((m,i)=>i>=log.length-80||m.fromTaskHistory||m.attachments?.length||
      m.drafts?.some(d=>!d.saved)||(m.operation&&!m.operationState));
  }
  try { localStorage.setItem(archiveKey, JSON.stringify(transcripts)); } catch {}
}
function logFor(id) {
  if (!Array.isArray(transcripts[id])) transcripts[id] = [];
  return transcripts[id];
}
function record(id, item) {
  const log = logFor(id);
  if(item.role==='assistant')item.format='markdown';
  log.push({uid:key(), ...item});
  persist();
  return log.at(-1);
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
    '<section class="wa-card">'+sectionTitle('server',p?'连接详情':'新建模型连接')+
    '<form data-wa-form="model" class="wa-form"><input type="hidden" name="id" value="'+escape(p?.id)+'">'+
    '<div class="wa-grid">'+formField('连接名称','<input name="name" required maxlength="80" placeholder="如：本地推理服务" value="'+escape(p?.name)+'">')+
    formField('服务类型','<select name="provider">'+types.map(([id,name])=>'<option value="'+escape(id)+'"'+(p?.provider===id?' selected':'')+'>'+escape(name)+'</option>').join('')+'</select>')+'</div>'+
    formField('接口地址','<input name="base_url" required type="url" spellcheck="false" placeholder="https://api.openai.com/v1" value="'+escape(p?.base_url)+'">')+
    '<div class="wa-grid">'+formField('模型 ID','<input name="model" required spellcheck="false" placeholder="输入服务提供的模型名称" value="'+escape(p?.model)+'">')+
    formField('API Key','<input name="api_key" type="password" autocomplete="new-password" spellcheck="false" placeholder="'+(p?.has_key?'已保存，留空沿用':'本地服务可留空')+'">')+'</div>'+
    (p?.has_key?'<label class="wa-toggle"><input name="clear_key" type="checkbox">移除已保存的密钥</label>':'')+
    '<div class="wa-actions">'+(p?'<button class="btn" type="button" data-wa="remove-model">删除连接</button>':'')+
    '<button class="btn" type="button" data-wa="test-model">测试连接</button><button class="btn primary" type="submit">保存连接</button></div><output class="wa-output" data-wa-result="model" aria-live="polite"></output></form></section></div>';
}
function prefsHTML(ctx) {
  const s=ctx.state.settings||{};
  return '<section class="wa-card">'+sectionTitle('tune','助手行为')+
    '<form data-wa-form="preferences" class="wa-form">'+formField('写作偏好','<textarea name="preferences" rows="5" placeholder="例如：先写成果，保留项目名称与数量，每条进展一句话。">'+escape(s.preferences)+'</textarea>')+
    '<div class="wa-actions"><button class="btn" type="button" data-wa="reset-prefs">恢复默认偏好</button><button class="btn primary" type="submit">保存偏好</button></div></form>'+
    '<details class="wa-prompt"><summary>查看内置系统提示词 <span>'+escape(s.prompt_version||'')+'</span></summary><pre>'+escape(s.prompt||'')+'</pre></details></section>';
}
const localHostPattern=/^(?:localhost|127\.[\d.]+|\[::1\]|0\.0\.0\.0)$/i;
function officeCallbackURL(path, lanHost) {
  if (!path) return '';
  const url = new URL('.', document.baseURI);
  if (lanHost && localHostPattern.test(url.hostname)) url.hostname = lanHost;
  url.pathname += path.replace(/^\/+/, '');
  return url.href;
}
function officeBotHTML(config) {
  const callback = officeCallbackURL(config.callback_path, config.lan_host);
  const reachability=localHostPattern.test(location.hostname)&&(!config.lan_host||localHostPattern.test(config.lan_host))
    ?'当前是本机地址，请用办公软件能访问的 IP 或域名打开本页，再复制地址。'
    :'将此地址填入办公软件的消息回调设置。公网平台需要可从公网访问的地址。';
  return '<div class="wa-settings-pair"><section class="wa-card">'+sectionTitle('chat','机器人连接')+
    '<form class="wa-form" data-office-config>'+
    formField('服务地址（URL）','<input name="url" type="url" required spellcheck="false" placeholder="https://office.example.com" value="'+escape(config.url)+'">','填写办公软件提供的服务根地址。')+
    formField('APP ID','<input name="app_id" required spellcheck="false" value="'+escape(config.app_id)+'">')+
    formField('Token','<input name="token" type="password" autocomplete="new-password" spellcheck="false"'+
      (config.has_token?' placeholder="已保存，留空沿用"':' required')+'>',
      '更换服务地址或 APP ID 时，请重新输入 Token，保存后复制新的回调地址。')+
    '<div class="wa-actions"><button class="btn primary" type="submit">保存配置</button></div>'+
    '<output class="wa-output" data-office-delivery data-ok="false" aria-live="polite">'+escape(config.delivery_error)+'</output></form></section>'+
    '<section class="wa-card">'+sectionTitle('server','消息回调')+
    formField('Callback URL','<input data-office-callback readonly spellcheck="false" placeholder="保存配置后生成" value="'+escape(callback)+'">',
      reachability+' Windows 桌面版运行时监听 TCP 3002。防火墙可仅放行办公平台的来源地址。')+
    '<div class="wa-actions wa-copy-callback"><button class="btn" type="button" data-office-copy'+(callback?'':' disabled')+'>复制地址</button></div></section></div>';
}
async function bindOfficeBot(panel, ctx) {
  let config;
  try {
    config=await ctx.api('office.settings');
  } catch(error) {
    if(!panel.isConnected)return;
    panel.innerHTML='<p class="wa-error" role="alert">'+escape(error.message)+'</p><button class="btn" type="button">重新读取</button>';
    panel.querySelector('button').onclick=()=>bindOfficeBot(panel,ctx);
    return;
  }
  if(!panel.isConnected)return;
  panel.innerHTML=officeBotHTML(config);
  const form=panel.querySelector('[data-office-config]');
  const {url,app_id,token}=form.elements;
  const callback=panel.querySelector('[data-office-callback]');
  const copy=panel.querySelector('[data-office-copy]');
  function updateConnectionFields(){
    const sameConnection=url.value.trim().replace(/\/+$/,'')===(config.url||'').replace(/\/+$/,'') && app_id.value.trim()===(config.app_id||'');
    token.required=!config.has_token||!sameConnection;
    token.placeholder=token.required?'':'已保存，留空沿用';
    callback.value=sameConnection?officeCallbackURL(config.callback_path,config.lan_host):'';
    copy.disabled=!callback.value;
  }
  form.oninput=updateConnectionFields;
  copy.onclick=async()=>{
    try {
      await navigator.clipboard.writeText(callback.value);
    } catch {
      callback.focus();
      callback.select();
      let copied=false;
      try{copied=document.execCommand('copy');}catch{}
      if(!copied){ctx.toast('已选中回调地址，请手动复制');return;}
    }
    ctx.toast('已复制回调地址');
  };
  form.onsubmit=async e=>{
    e.preventDefault();
    const payload={url:url.value.trim(),app_id:app_id.value.trim()};
    if(token.value)payload.token=token.value;
    for(const control of form.elements)control.disabled=true;
    try{
      const saved=await ctx.api('office.save',payload);
      if(!panel.isConnected)return;
      config=saved;
      url.defaultValue=url.value=saved.url;
      app_id.defaultValue=app_id.value=saved.app_id;
      token.value='';
      updateConnectionFields();
      form.querySelector('[data-office-delivery]').textContent=saved.delivery_error||'';
      ctx.toast('机器人配置已保存');
    }catch(error){if(panel.isConnected)errorNote(ctx,error);}
    finally{for(const control of form.elements)control.disabled=false;}
  };
}
function collectorHTML(ctx) {
  const c=ctx.state.collector||{};
  return '<div class="wa-settings-pair"><section class="wa-card">'+sectionTitle('folder','Codex 工作项目')+
    '<form data-wa-form="collector" class="wa-form">'+formField('项目目录','<textarea name="projects" rows="5" spellcheck="false" placeholder="每行一个本机项目的完整路径">'+escape((c.projects||[]).join('\n'))+'</textarea>','仅采集这些本地项目的 Codex 回合。可用工作助手当前选择的模型整理回复。')+
    '<label class="wa-toggle"><input type="checkbox" name="enabled"'+(c.enabled?' checked':'')+'>每天自动起草</label>'+
    formField('起草时间（北京时间）','<input type="time" required name="time" value="'+escape(c.time||'18:00')+'">','工作手记运行时按时采集。')+
    '<div class="wa-actions"><button class="btn primary" type="submit">保存采集设置</button></div></form></section>'+
    '<section class="wa-card">'+sectionTitle('clock','采集与核对')+'<dl class="wa-meta"><dt>自动起草</dt><dd>'+ (c.enabled?'已启用':'未启用')+
    '</dd><dt>最近运行</dt><dd>'+escape(c.last_run||'尚无记录')+'</dd>'+(c.last_message?'<dt>运行结果</dt><dd>'+escape(c.last_message)+'</dd>':'')+'</dl>'+
    '<form class="wa-form" data-wa-form="inbox">'+formField('工作日期','<input type="date" min="'+MIN_DAY+'" max="'+MAX_DAY+'" required name="day" value="'+escape(ctx.day||ctx.today)+'">')+
    '<div class="wa-actions"><button class="btn" type="submit">打开待确认记录</button></div></form></section></div>';
}

let active = null;
let incoming = null;
const running = new Map();
const pendingSaves = new Set();
const pendingOperations = new Set();

export function hasUnsavedAssistantWork(){
  if(running.size || pendingSaves.size || pendingOperations.size || active?.composer || active?.pendingFiles.length)return true;
  // A recovered tab may still have its composer draft before the assistant page is opened.
  if(!active){
    try{if(sessionStorage.getItem(composerKey))return true;}catch{}
  }
  const forms=document.querySelectorAll('#wa-settings form:not([data-wa-form="inbox"]), form[data-candidate-edit]');
  for(const form of forms){
    for(const field of form.elements){
      if(field instanceof HTMLSelectElement){
        const original=Array.from(field.options).find(option=>option.defaultSelected) || field.options[0];
        if(field.value!==original?.value)return true;
      }else if(field.type==='checkbox'){
        if(field.checked!==field.defaultChecked)return true;
      }else if((field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement) && field.value!==field.defaultValue){
        return true;
      }
    }
  }
  return false;
}

function activeJob(id) { return running.has(id); }
function canSend(a) { return !activeJob(a.key) && Boolean(a.composer.trim() || a.pendingFiles.length); }
function assistantNode() { return document.getElementById('wa-assistant'); }
function canClearHistory(a) {
  return logFor(a.key).length>0 && !activeJob(a.key) && !pendingSaves.size && !pendingOperations.size;
}
function updateClearButton(a) {
  const button=assistantNode()?.querySelector('[data-clear-history]');
  if(button)button.disabled=!canClearHistory(a);
}
function clearHistory(a) {
  if(!canClearHistory(a)||!window.confirm('清空此浏览器中的全部助手对话？已保存的任务和进展会保留。'))return;
  localStorage.removeItem(archiveKey);
  transcripts={};
  a.retrySend=null;
  paint(a);
  assistantNode()?.querySelector('.wa-composer textarea')?.focus({preventScroll:true});
}
window.addEventListener('storage',event=>{
  if(event.storageArea===localStorage && event.key===archiveKey && event.newValue===null){
    transcripts={};
    if(active){
      active.retrySend=null;
      if(assistantNode())paint(active);
    }
  }
});
const nativeComposerSizing=CSS.supports('field-sizing','content');
function fitComposer(){
  if(nativeComposerSizing)return;
  const field=assistantNode()?.querySelector('.wa-composer textarea');
  if(!field)return;
  field.style.height='auto';
  field.style.height=field.scrollHeight+'px';
}
if(!nativeComposerSizing)window.addEventListener('resize',fitComposer);
function scrollBottom() {
  requestAnimationFrame(()=>{const node=assistantNode()?.querySelector('.wa-chat-feed');if(node)node.scrollTop=node.scrollHeight;});
}
function contextTask(a) {return (a.ctx.state.tasks||[]).find(t=>t.id===a.opts.taskId);}
function chatHeader(a) {
  const clear=a.tab==='chat'?'<button type="button" class="wa-clear-history" data-clear-history'+(canClearHistory(a)?'':' disabled')+'>清空历史记录</button>':'';
  return '<header class="wa-assistant-head"><div class="wa-avatar">'+icon('spark',19)+'</div><div class="wa-heading-group"><h1>工作助手</h1></div>'+clear+'</header>'+
    '<div class="wa-assistant-tabs"><button data-tab="chat" class="'+(a.tab==='chat'?'active':'')+'" type="button">'+icon('chat',14)+'对话</button>'+
    (showCodexCollection?'<button data-tab="codex" class="'+(a.tab==='codex'?'active':'')+'" type="button">'+icon('folder',14)+'Codex 取材</button>':'')+'</div>';
}

function selectedProfile(a) {
  const settings=a.ctx.state.settings;
  return a.modelChange?.id || settings?.chat_profile || settings?.profiles?.[0]?.id || '';
}
function modelPicker(a) {
  const profiles=a.ctx.state.settings?.profiles||[], id=selectedProfile(a);
  if(!profiles.length)return '<a class="wa-model-setup" href="'+escape(a.ctx.nav('settings',{focus:'models'}))+'">配置模型</a>';
  const current=profiles.find(p=>p.id===id);
  const options=profiles.map(p=>{
    const duplicates=profiles.filter(other=>other.id!==p.id&&other.name===p.name);
    let label=p.name;
    if(duplicates.length)label+=' · '+p.model;
    if(duplicates.some(other=>other.model===p.model))label+=' · '+p.base_url;
    if(duplicates.some(other=>other.model===p.model&&other.base_url===p.base_url))label+=' · '+p.id.slice(0,8);
    return '<button type="button" class="wa-model-option" role="menuitemradio" tabindex="-1" data-model-option="'+
      escape(p.id)+'" aria-checked="'+(p.id===id)+'" title="'+escape(label)+'"><span>'+escape(label)+'</span>'+
      (p.id===id?icon('check',15):'')+'</button>';
  }).join('');
  const name=escape(current?.name||'选择模型');
  return '<button type="button" class="wa-model-trigger" data-model-trigger aria-controls="wa-model-menu" '+
    'aria-haspopup="menu" aria-expanded="false" aria-label="选择模型，当前为'+name+'"'+
    (a.modelChange?' aria-disabled="true"':'')+(activeJob(a.key)?' disabled':'')+'>'+icon('bolt',13)+'<span>'+name+'</span></button>'+
    '<div class="wa-model-menu" id="wa-model-menu" role="menu" aria-label="选择模型" hidden>'+
    '<div class="wa-model-caption" aria-hidden="true">选择模型</div>'+options+'</div>';
}
function setModelMenu(control,open) {
  const menu=control.querySelector('.wa-model-menu');
  menu.hidden=!open;
  control.querySelector('[data-model-trigger]').setAttribute('aria-expanded',String(open));
  if(open)(menu.querySelector('[aria-checked="true"]')||menu.querySelector('[data-model-option]')).focus();
}
document.addEventListener('pointerdown',e=>{
  const menu=document.getElementById('wa-model-menu');
  if(menu&&!menu.hidden&&!menu.parentElement.contains(e.target))setModelMenu(menu.parentElement,false);
});
async function reloadModelSettings(a) {
  const settings=await a.ctx.api('model.list');
  Object.assign(a.ctx.state.settings,settings);
  return settings.profiles;
}
async function chooseProfile(a,button) {
  if(a.modelChange||activeJob(a.key))return;
  const control=button.closest('.wa-model-control'), id=button.dataset.modelOption;
  setModelMenu(control,false);
  control.querySelector('[data-model-trigger]').focus({preventScroll:true});
  if(id===selectedProfile(a))return;
  const save=a.ctx.api('model.default',{profile_id:id}).then(()=>{
    a.ctx.state.settings.chat_profile=id;
    return true;
  },async error=>{
    errorNote(a.ctx,error);
    try { await reloadModelSettings(a); } catch {}
    return false;
  });
  a.modelChange={id,save};
  control.innerHTML=modelPicker(a);
  control.querySelector('[data-model-trigger]').focus({preventScroll:true});
  const saved=await save;
  a.modelChange=null;
  const current=assistantNode()?.querySelector('.wa-model-control');
  if(!current)return;
  if(saved){
    current.querySelector('[data-model-trigger]')?.removeAttribute('aria-disabled');
  }else{
    const hadFocus=current.contains(document.activeElement);
    current.innerHTML=modelPicker(a);
    if(hadFocus)current.querySelector('button, a')?.focus({preventScroll:true});
  }
}
function draftCard(a,msg,draft,idx) {
  const plan=(a.ctx.state.plans||[]).find(p=>p.id===draft.plan_id);
  const content=(draft.detail && draft.detail!==draft.title) ? '<p>'+linkifyText(draft.detail)+'</p>':'';
  return '<div class="wa-draft"><div class="wa-draft-label">'+icon('file',13)+escape(draft.saved?'已保存':draft.entry_id||draft.id?'修订草稿':'进展草稿')+'</div>'+
    '<strong>'+linkifyText(draft.title||'未命名进展')+'</strong>'+content+
    '<div class="wa-draft-meta"><time>'+escape(draft.day)+'</time><span>'+escape(plan?.title||'待选择任务')+'</span>'+
    (draft.is_key?'<span class="entry-key-tag">关键进展</span>':'')+
    (draft.attachments?.length?'<span>'+draft.attachments.length+' 个附件</span>':'')+'</div>'+
    (draft.saved?'':'<div class="wa-actions">'+(draft.plan_id?'<button class="btn primary" type="button" data-confirm-index="'+idx+'" data-msg="'+escape(msg.uid)+'">确认写入</button>':'')+
    '<button class="btn" type="button" data-draft-index="'+idx+'" data-msg="'+escape(msg.uid)+'">'+(draft.plan_id?'编辑':'选择任务并编辑')+'</button></div>')+'</div>';
}
function statusName(code){return ({active:'进行中',paused:'挂起',dropped:'放弃',done:'完成'})[code]||code;}
const destinations={home:'本周总览',tasks:'任务库',task:'任务详情',plan:'周计划',reports:'工作报告',day:'周报',week:'周报',month:'月报',year:'年报',settings:'设置',assistant:'工作助手'};
function navigationLink(ctx,nav) {
  if(!nav||!Object.hasOwn(destinations,nav.page))return '';
  if(nav.page==='assistant'&&nav.focus==='attachments')return '<button class="btn" type="button" data-choose-attachment>选择附件</button>';
  if(nav.page==='task'&&!nav.id)return '';
  const params={};
  if(nav.page==='task'&&typeof nav.id==='string')params.id=nav.id;
  if(typeof nav.day==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(nav.day))params.day=nav.day;
  if(typeof nav.focus==='string'&&nav.focus.length<=120)params.focus=nav.focus;
  return '<a class="btn" href="'+escape(ctx.nav(nav.page,params))+'">打开'+destinations[nav.page]+'</a>';
}
// Hide database keys printed by early releases while preserving the stored follow-up context.
function replyHTML(message) {
  let text=String(message.content??'');
  if(message.role!=='assistant')return escape(text);
  if(text.startsWith('- ') && text.includes('\n  ID：')) {
    const rows=text.slice(2).split('\n- ');
    const recordLine=/^(?:[^\n]+ · (?:进行中|挂起|放弃|完成)(?: · 已置顶)?(?: · 截止 \d{4}-\d{2}-\d{2})?|\d{4}-\d{2}-\d{2} · [^\n]+ · [^\n]+)\n/;
    const keyLine=/\n  ID：(?:[a-f0-9]{32}|p:\d{4}-\d{2}-\d{2}:(?:r:)?[a-f0-9]{32}(?::\d{4}-\d{2}-\d{2})?)$/;
    if(rows.every(row=>recordLine.test(row) && keyLine.test(row))){
      text='- '+rows.map(row=>row.replace(keyLine,'')).join('\n- ');
    }
  }
  // Historical queries used explicit global numbering and indentation for follow-ups.
  const legacy=!message.format && message.references?.length && /^([^\n*#]+)\n\n((?: *「[^\n]+」下的任务| *\d+\. |[^\n]*\n• |• )[\s\S]*)$/.exec(text);
  if(legacy)return '<p><strong>'+escape(legacy[1])+'</strong></p><div class="wa-legacy-lines">'+linkifyText(legacy[2])+'</div>';
  return renderMarkdown(text);
}

function displayOperationSummary(op) {
  // Match only reference fields generated by an old confirmation card.
  const fields={'记录':'id','任务':'task_id','周计划任务':'plan_id','上级任务':'parent_id','助手模型':'profile_id'};
  return String(op.summary??'').replace(/^(记录|任务|周计划任务|上级任务|助手模型)：([^\n]+)（([^（）\n]+)）$/gm,
    (line,label,title,id)=>{
      const field=fields[label];
      return [op.params,op.params?.new_task,op.params?.new_parent].some(params=>params?.[field]===id)?label+'：'+title:line;
    });
}
function operationCard(message) {
  const op=message.operation;
  if(!op)return '';
  const locked=pendingOperations.has(op.token)?' disabled':'';
  const state=message.operationState;
  const confirmLabel=op.action==='work.record'&&op.params?.task_title?'确认新增并记录':'确认执行';
  const actions=state?'<div class="journal-md wa-receipt">'+renderMarkdown(state==='done'?(message.operationReply||'已执行'):'已取消')+'</div>':
    '<div class="wa-actions"><button class="btn primary" type="button" data-run-operation="'+escape(message.uid)+'"'+locked+'>'+confirmLabel+'</button>'+
    '<button class="btn" type="button" data-cancel-operation="'+escape(message.uid)+'"'+locked+'>取消</button></div>';
  const hasTaskContent=['task.save','entry.save','work.record','collector.confirm'].includes(op.action)||op.params?.new_task;
  const text=displayOperationSummary(op);
  const summary=op.summary_markdown?'<div class="journal-md wa-operation-summary">'+renderMarkdown(op.summary_markdown)+'</div>':
    '<p>'+(hasTaskContent?linkifyText(text):escape(text))+'</p>';
  return '<section class="wa-draft"><strong>'+escape(op.title||'待确认操作')+'</strong>'+summary+actions+'</section>';
}
function chatMessage(a,m){
  if(m.kind==='snapshot'){
    return '<article class="wa-message wa-bot"><div class="wa-author">'+icon('file',13)+' 报告快照</div><strong>'+escape(m.label||'已发送到当前对话')+'</strong><details class="wa-snapshot"><summary>查看报告正文</summary><div class="journal-md">'+renderMarkdown(m.content)+'</div></details></article>';
  }
  const role=m.role==='user'?'wa-user':'wa-bot';
  const buttons=(m.drafts||[]).map((d,i)=>draftCard(a,m,d,i)).join('');
  const t=(a.ctx.state.tasks||[]).find(t=>t.id===m.status_change?.task_id);
  const status=m.status_change?'<div class="wa-draft"><div class="wa-draft-label">状态变更</div><strong>'+escape(t?.title||'任务')+' · '+escape(statusName(m.status_change.status))+'</strong>'+
    (m.statusDone?'<small>已更新</small>':'<button class="btn" type="button" data-status-msg="'+escape(m.uid)+'">确认变更</button>')+'</div>':'';
  const attachments=(m.attachments||[]).map(file=>{
    const label=icon('file',14)+escape(file.name);
    return file.id?'<a class="wa-file" href="'+escape(a.ctx.fileUrl(file.id))+'" target="_blank" rel="noopener">'+label+'</a>':
      '<span class="wa-file" title="附件尚未归档">'+label+'</span>';
  }).join('');
  const issue=m.sendError||(m.sending && running.get(a.key)!==m?'发送已中断，请重新发送。':'');
  const choices=m.choices?.length&&m===logFor(threadKey).at(-1)?'<div class="wa-quick">'+m.choices.map(choice=>
    '<button type="button" data-example="'+escape(choice.message)+'">'+escape(choice.label)+'</button>').join('')+'</div>':'';
  return '<article class="wa-message '+role+'">'+(m.role==='user'?'':'<div class="wa-author">'+icon('spark',12)+' 工作助手</div>')+
    (m.content?'<div class="wa-message-text'+(m.role==='assistant'?' journal-md':'')+'">'+replyHTML(m)+'</div>':'')+(attachments?'<div class="wa-files">'+attachments+'</div>':'')+buttons+status+operationCard(m)+navigationLink(a.ctx,m.navigation)+choices+'</article>'+
    (issue?'<article class="wa-message wa-bot"><div class="wa-message-text wa-error">'+escape(issue)+'</div></article>':'');
}
function chatHTML(a) {
  const history=logFor(a.key);
  const pending=running.get(a.key);
  const thinking=pending && !pending.sendError && history.includes(pending);
  const t=contextTask(a);
  const queries=[
    ['查看今天进展',t?'这个任务今天有什么进展？':'今天工作进展如何？'],
    ['查看本周关键进展'],
    ['查看本周计划'],
    ['查看任务清单'],
    ['查看周报','打开周报']
  ];
  const prompts=queries.map(([label,message=label])=>
    '<button type="button" data-example="'+escape(message)+'">'+escape(label)+'</button>').join('');
  const empty='<div class="wa-chat-empty"><div class="wa-empty-mark">'+icon('spark',23)+'</div><h3>'+ (t?'记录任务进展':'今天推进了什么？')+'</h3><p>'+ (t?'说说这项工作的进展，助手会记录到对应任务。':'可以记一条工作进展，也可以查询已经确认的工作记录。')+'</p><div class="wa-quick">'+
    (t?'':'<button type="button" data-template="记录：">记录工作进展</button><button type="button" data-template="新建任务：">新建任务</button>')+
    prompts+'</div></div>';
  const disabled=activeJob(a.key)?' disabled':'';
  const taskChip=t?'<span class="wa-file">'+icon('folder',14)+'<span class="wa-chip-name" title="'+escape(t.title)+'">'+escape(t.title)+'</span><button type="button" data-clear-context aria-label="取消任务关联"'+disabled+'>'+icon('close',12)+'</button></span>':'';
  const files=a.pendingFiles.map(({file},index)=>'<span class="wa-file">'+icon('file',14)+'<span class="wa-chip-name" title="'+escape(file.name)+'">'+escape(file.name)+'</span><button type="button" data-remove-file="'+index+'" aria-label="'+escape('移除 '+file.name)+'"'+disabled+'>'+icon('close',12)+'</button></span>').join('');
  return '<div class="wa-chat-feed" aria-live="polite">'+(history.length?history.map(m=>chatMessage(a,m)).join(''):empty)+(thinking?'<div class="wa-thinking" role="status"><span aria-hidden="true"></span>正在思考…</div>':'')+'</div>'+
    '<form class="wa-composer" aria-label="消息输入框">'+(t||files?'<div class="wa-files">'+taskChip+files+'</div>':'')+
    '<textarea name="message" rows="1" aria-label="发送给工作助手" placeholder="记录进展，或询问工作情况…"'+(activeJob(a.key)?' readonly':'')+'>'+escape(a.composer)+'</textarea>'+
    '<div class="wa-composer-tools"><button type="button" class="wa-add-file" data-pick-files aria-label="添加附件" title="添加附件（也可粘贴文件或图片，附件仅归档）"'+disabled+'>'+icon('plus',19)+'</button><input name="files" type="file" multiple hidden>'+
    '<div class="wa-model-control">'+modelPicker(a)+'</div>'+
    '<button type="submit" class="wa-send" aria-label="发送消息" title="发送消息（Enter 发送，Shift + Enter 换行）"'+(canSend(a)?'':' disabled')+'>'+icon('send',18)+'</button></div></form>';
}
function inboxHTML(a) {
  let body='';
  if(a.loading)body='<p class="wa-note">正在读取候选记录…</p>';
  else if(a.inboxError) body='<p class="wa-error">'+escape(a.inboxError)+'</p>';
  else {
    const list=(a.items||[]).filter(v=>v.status==='pending');
    body=list.map(d=>{
      const taskPlan=(a.ctx.state.plans||[]).find(p=>p.id===d.plan_id);
      return '<article class="wa-candidate"><small>'+icon('folder',13)+' '+escape(d.project)+'</small><strong>'+linkifyText(d.title)+'</strong>'+
        (d.detail&&d.detail!==d.title?'<p>'+linkifyText(d.detail)+'</p>':'')+
        '<div class="wa-draft-meta"><span>'+escape(taskPlan?.title||'待选择任务')+'</span></div>'+
        '<div class="wa-actions"><button class="btn" type="button" data-candidate="'+escape(d.id)+'">编辑并确认</button><button class="wa-link" type="button" data-source="'+escape(d.id)+'">查看来源</button><button class="wa-link" type="button" data-ignore="'+escape(d.id)+'">忽略</button></div>'+
        '<div class="wa-source" role="status" hidden></div><details class="wa-edit-candidate"><summary>修改待确认草稿</summary>'+
        '<form class="wa-form" data-candidate-edit="'+escape(d.id)+'">'+formField('标题','<input name="title" required value="'+escape(d.title)+'">')+
        formField('详情','<textarea name="detail" rows="3">'+escape(d.detail)+'</textarea>')+
        '<div class="wa-actions"><button class="btn" type="submit">暂存修改</button></div></form></details></article>';
    }).join('');
    if(!body)body='<div class="wa-inbox-empty">'+icon('folder',24)+'<h3>当天暂无待确认记录</h3><p>可手动采集所选本地项目的 Codex 活动。</p></div>';
  }
  return '<div class="wa-inbox"><form class="wa-inbox-tool"><label>工作日期<input name="day" type="date" min="'+MIN_DAY+'" max="'+MAX_DAY+'" aria-label="采集工作日期" value="'+escape(a.day)+'" required></label>'+
    '<button class="btn primary" type="submit"'+(a.collecting?' disabled':'')+'>'+escape(a.collecting?'采集中…':'采集当日记录')+'</button></form>'+
    (a.lastMessage?'<p class="wa-inbox-info" role="status">'+escape(a.lastMessage)+'</p>':'')+
    body+'<div class="wa-inbox-settings"><button type="button" class="wa-link" data-drawer="settings">'+icon('tune',14)+' 设置采集项目</button></div></div>';
}
function paint(a,scroll=false){
  const el=assistantNode();if(!el||a!==active)return;
  const formerScroll=el.querySelector('.wa-chat-feed')?.scrollTop||0;
  el.innerHTML=chatHeader(a)+(a.tab==='chat'?chatHTML(a):inboxHTML(a));
  if(a.tab==='chat'){
    fitComposer();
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
function historyMessage(item) {
  let content=item.content;
  if(item.kind==='snapshot')content='已归档报告「'+item.label+'」\n'+content;
  if(item.operation){
    const op=item.operation;
    const state={done:'已执行',cancelled:'已取消'}[item.operationState]||'待确认';
    const taskOrPlan=['task.save','task.status','plan.save'].includes(op.action);
    // Other cards can contain connection settings, local paths or archive contents.
    content=[state+' · '+op.title,item.operationRefs,taskOrPlan && op.summary,item.operationReply,content].filter(Boolean).join('\n');
  }
  const history={role:item.role==='assistant'?'assistant':'user',content};
  if(history.role==='assistant' && Array.isArray(item.references))history.references=item.references.slice(0,20);
  return history;
}
async function submitMessage(a,message,pendingFiles=[],selection=null) {
  message=String(message||'').trim();
  if((!message&&!pendingFiles.length)||activeJob(a.key))return;
  const opts=a.opts, profileId=selectedProfile(a), modelChange=a.modelChange;
  const thread=logFor(a.key), queuedFiles=pendingFiles.splice(0);
  const retry=a.retrySend;
  a.retrySend=null;
  if(retry && thread.at(-1)===retry.item && retry.opts===opts && retry.message===message &&
      queuedFiles.length===retry.files.length && queuedFiles.every((file,i)=>file===retry.files[i])){
    // Submitting the restored draft again replaces the failed attempt.
    thread.pop();
    selection=retry.selection;
  }
  const prev=thread.at(-1);
  const old=thread.filter(x=>!x.sending && !x.sendError && (x.content||x.operation)).slice(-12).map(historyMessage);
  const choiceFiles=selection?(prev?.choiceAttachments||[]):[];
  const item=record(a.key,{role:'user',content:selection||message,sending:true,
    attachments:[...choiceFiles,...queuedFiles.map(f=>f.uploaded||{name:f.file.name})]});
  const live=()=>logFor(a.key).includes(item);
  function reply(content,extra={}){
    if(live())record(a.key,{role:'assistant',content,...extra});
  }
  const prompt=a.prompt;
  if(a.composer.trim()===message)a.composer='';
  saveComposer(a);
  running.set(a.key,item);
  paint(a,true);
  try{
    const selectionSaved=!modelChange || await modelChange.save;
    if(!selectionSaved && selectedProfile(a))throw new Error('模型选择未保存，请核对后重试。');
    if(prompt && message===prompt.trim() && (await reloadModelSettings(a)).length){
      throw new Error('请补充具体内容后发送。');
    }
    for(const [i,queued] of queuedFiles.entries()){
      if(!live())return;
      queued.uploaded??=await a.ctx.upload(queued.file);
      if(!live())return;
      item.attachments[choiceFiles.length+i]=queued.uploaded;
      persist();
      paint(a);
    }
    const attachments=item.attachments;
    // Check the current connections before processing file-only messages or typed confirmations.
    const profiles=await reloadModelSettings(a);
    if(!live())return;
    const available=profiles.some(p=>p.id===profileId);
    if(!profiles.length){
      reply(missingModelReply,{navigation:{page:'settings',focus:'models'}});
      return;
    }
    if(!message)return;
    if(!available || !selectionSaved)throw new Error('模型配置已更新，请核对当前模型后重新发送。');
    if(prev?.operation&&!prev.operationState&&!prompt){
      const accept=/^(?:确认(?:执行|创建|保存|记录|写入|新增)?|执行|确定|是的?|好的?|可以|(?:好|是的?)[，, ]*(?:创建|新增)吧?|(?:创建|新增)(?:任务)?吧?)[。！!\s]*$/.test(message);
      const cancel=/^(?:取消(?:操作|执行)?|不要(?:了|执行|创建|新增)?|先不(?:要|执行|创建|保存|新增)?|算了|不确认|不用(?:了|新增|创建)?)[。！!\s]*$/.test(message);
      if(accept||cancel){
        await finishOperation(a,prev,cancel);
        return;
      }
    }
    if (/^(确认(写入|记录|保存|全部)?|保存(草稿)?|记入日报|写入日报)[。！!\s]*$/.test(message) && prev?.role==='assistant' && prev.drafts?.some(d=>!d.saved)){
      let saved=0,unassigned=0;
      for(const [i,d] of prev.drafts.entries()){
        if(!live())return;
        if(d.saved)continue;
        if(!d.plan_id){unassigned++;continue;}
        await saveDraft(a,prev,i);saved++;
      }
      const note=[saved?'已写入 '+saved+' 条进展。':'',unassigned?'另有 '+unassigned+' 条待选择任务，可从上方草稿卡片补全。':''].join('');
      reply(note);
      return;
    }
    if (/^确认(变更|修改|切换)?[。！!\s]*$/.test(message) && prev?.status_change && !prev.statusDone){
      await applyStatus(a,prev);
      reply('任务状态已更新为「'+statusName(prev.status_change.status)+'」。');
      return;
    }
    const result=await a.ctx.api('assistant.chat',{message,profile_id:profileId,day:opts.day||a.ctx.today,task_id:opts.taskId||'',entry_id:opts.entryId||'',view_day:opts.viewDay||'',history:old,attachments});
    if(!live())return;
    const body=result.reply||result.message||result.report?.text||'';
    const report=result.report?.text;
    const drafts=result.drafts||[];
    if(drafts.length===1&&attachments.length){
      const existing=drafts[0].attachments||[];
      drafts[0].attachments=[...new Map([...existing,...attachments].map(file=>[file.id,file])).values()];
    }
    reply(report&&!body.includes(report)?body+'\n\n'+report:body,{mode:result.mode,drafts,taskId:opts.taskId,
      references:Array.isArray(result.references)?result.references.slice(0,20):undefined,
      status_change:result.status_change,operation:result.operation,navigation:result.navigation,choices:result.choices,
      choiceAttachments:result.choices?.length?attachments:undefined});
    if(result.reply===missingModelReply)await reloadModelSettings(a).catch(()=>{});
    if(a.opts===opts){a.opts={};a.prompt='';}
  }catch(err){
    if(!live())return;
    item.sendError='这次请求未完成。'+(err.message||'请重试。');
    if(a.opts===opts){
      pendingFiles.unshift(...queuedFiles);
      if(!a.composer)a.composer=message;
      a.retrySend={item,opts,message,files:queuedFiles,selection};
    }
    persist();
    paint(a,true);
    if(profileId)await reloadModelSettings(a).catch(()=>{});
  }finally{
    running.delete(a.key);
    if(live()){delete item.sending;persist();}
    saveComposer(a);
    if(active?.key===a.key){
      paint(active,true);
      assistantNode()?.querySelector('.wa-composer textarea')?.focus({preventScroll:true});
    }
  }
}
async function finishOperation(a,msg,cancel){
  const token=msg?.operation?.token;
  if(!token||msg.operationState||pendingOperations.has(token))return;
  pendingOperations.add(token);
  paint(a);
  try{
    if(cancel){
      await a.ctx.api('assistant.cancel',{token});
      msg.operationState='cancelled';
    }else{
      const result=await a.ctx.api('assistant.execute',{token});
      msg.operationState='done';
      msg.operationReply=result.reply;
      const ids=result.result;
      if(['task.save','task.status'].includes(msg.operation.action) && ids?.id){
        msg.operationRefs='任务 ID '+ids.id;
      }else if(msg.operation.action==='plan.save' && ids?.task_id){
        msg.operationRefs=['任务 ID '+ids.task_id,ids.parent_id && '父任务 ID '+ids.parent_id,'计划 ID '+ids.id]
          .filter(Boolean).join('，');
      }
      if(result.navigation)msg.navigation=result.navigation;
    }
    persist();
    if(!cancel){
      paint(a);
      await a.ctx.refresh();
    }
  }finally{pendingOperations.delete(token);paint(a);}
}
async function applyStatus(a,msg){
  const sc=msg.status_change, task=(a.ctx.state.tasks||[]).find(t=>t.id===sc.task_id);
  if(!task)throw Error('找不到这项任务，请刷新后再试。');
  const token='status-'+msg.uid;
  if(pendingSaves.has(token))return;
  pendingSaves.add(token);updateClearButton(a);
  try{
    await a.ctx.api('task.status',{id:sc.task_id,status:sc.status,expected_updated_at:task.updated_at});
    msg.statusDone=true;persist();await a.ctx.refresh();paint(a);
  }finally{pendingSaves.delete(token);updateClearButton(a);}
}
function draftToken(msg,index){return 'chat-'+msg.uid+'-'+index;}
async function saveDraft(a,msg,idx){
  const d=msg?.drafts?.[Number(idx)];
  if(!d||d.saved)return;
  const token=draftToken(msg,idx);
  if(pendingSaves.has(token))throw Error('这条进展正在保存，请稍候。');
  if(!d.plan_id)throw Error('请先选择这条进展所属的任务。');
  pendingSaves.add(token);updateClearButton(a);
  try{
    const p={day:d.day,plan_id:d.plan_id,title:d.title,detail:d.detail||'',attachments:d.attachments||[],source:d.source||'assistant',client_token:token};
    if(typeof d.is_key==='boolean')p.is_key=d.is_key;
    if(d.id||d.entry_id){p.id=d.entry_id||d.id;if(d.expected_updated_at)p.expected_updated_at=d.expected_updated_at;}
    const result=await a.ctx.saveEntry(p);
    d.saved=true;d.savedEntryId=result.id;
  }finally{pendingSaves.delete(token);persist();updateClearButton(a);}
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
  initial._submit=async p=>{
    const saved=await a.ctx.saveEntry({...p,client_token:draftToken(msg,i)});
    draft.is_key=p.is_key;
    return saved;
  };
  initial._afterSave=(saved)=>{draft.saved=true;draft.savedEntryId=saved?.id;persist();paint(a);};
  a.ctx.openEntry(original,msg.taskId||null,initial);
}
function openCandidate(a,id){
  const candidate=(a.items||[]).find(d=>d.id===id);
  if(!candidate)return;
  const {day,plan_id,title,detail,source,attachments}=candidate;
  a.ctx.openEntry(null,null,{day,plan_id,title,detail,attachments:attachments||[],source:source||'codex',
    _submit:p=>a.ctx.api('collector.confirm',{...p,id}),
    _afterSave:async()=>{await loadInbox(a);await a.ctx.refresh();}});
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
function queueFiles(a,files) {
  for(const file of files){
    if(file.size>32*1024*1024){
      a.ctx.toast(file.name+' 超过 32 MiB');
      continue;
    }
    a.pendingFiles.push({file});
  }
  paint(a);
  assistantNode()?.querySelector('.wa-composer textarea')?.focus({preventScroll:true});
}
function bindPage(el,a) {
  el.addEventListener('click',async e=>{
    const b=e.target.closest('button');if(!b||active!==a)return;
    try{
      if(b.hasAttribute('data-clear-history')){clearHistory(a);return;}
      if(b.hasAttribute('data-model-trigger')){
        if(!a.modelChange&&!activeJob(a.key))setModelMenu(b.closest('.wa-model-control'),b.getAttribute('aria-expanded')!=='true');
        return;
      }
      if(b.hasAttribute('data-model-option')){await chooseProfile(a,b);return;}
      if(b.dataset.runOperation||b.dataset.cancelOperation){
        const id=b.dataset.runOperation||b.dataset.cancelOperation;
        await finishOperation(a,logFor(threadKey).find(m=>m.uid===id),!!b.dataset.cancelOperation);
        return;
      }
      if(b.hasAttribute('data-clear-context')){
        if(a.prompt&&a.composer.startsWith(a.prompt))a.composer=a.composer.slice(a.prompt.length);
        a.opts={};a.prompt='';saveComposer(a);paint(a);return;
      }
      if(b.hasAttribute('data-choose-attachment')){el.querySelector('.wa-composer input[type=file]')?.click();return;}
      if(b.dataset.drawer==='settings'){a.ctx.go('settings',{focus:'collector'});return;}
      if(b.hasAttribute('data-pick-files')){b.form.elements.files.click();return;}
      if(b.hasAttribute('data-remove-file')){
        a.pendingFiles.splice(Number(b.dataset.removeFile),1);
        queueFiles(a,[]);
        return;
      }
      if(b.dataset.tab){a.tab=b.dataset.tab;if(a.tab==='codex')await loadInbox(a);else paint(a,true);return;}
      if(b.dataset.template){
        if(activeJob(a.key))return;
        const field=el.querySelector('.wa-composer textarea');
        const previousPrefix=a.prompt&&field.value.startsWith(a.prompt)?a.prompt.length:0;
        a.prompt=b.dataset.template;
        field.setRangeText(a.prompt,0,previousPrefix);
        field.focus();
        field.setSelectionRange(field.value.length,field.value.length);
        field.dispatchEvent(new Event('input',{bubbles:true}));
        return;
      }
      if(b.dataset.example){
        const choice=logFor(threadKey).at(-1)?.choices?.find(item=>item.message===b.dataset.example);
        await submitMessage(a,b.dataset.example,a.pendingFiles,choice?.label);
        return;
      }
      if(b.hasAttribute('data-confirm-index')){
        const m=logFor(a.key).find(m=>m.uid===b.dataset.msg);b.disabled=true;
        try{await saveDraft(a,m,b.dataset.confirmIndex);paint(a);a.ctx.toast('进展已记录');}finally{b.disabled=false;}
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
  el.addEventListener('input',e=>{
    if(e.target.matches('.wa-composer textarea')){
      a.composer=e.target.value;
      e.target.form.querySelector('.wa-send').disabled=!canSend(a);
      fitComposer();
      saveComposer(a);
    }
  });
  el.addEventListener('change',async e=>{
    if(e.target.matches('.wa-composer input[type=file]')&&e.target.files.length&&!activeJob(a.key)){
      queueFiles(a,e.target.files);
    }
    if(e.target.matches('.wa-inbox-tool input[name=day]')&&inRange(e.target.value)){a.day=e.target.value;a.lastMessage='';await loadInbox(a);}
  });
  el.addEventListener('paste',e=>{
    if(!e.target.matches('.wa-composer textarea')||activeJob(a.key)||!e.clipboardData)return;
    const clipboard=e.clipboardData;
    const files=clipboard.files.length?[...clipboard.files]:[...clipboard.items]
      .filter(item=>item.kind==='file').map(item=>item.getAsFile()).filter(Boolean);
    if(!files.length)return;
    e.preventDefault();
    const text=clipboard.getData('text/plain');
    if(text){
      e.target.setRangeText(text,e.target.selectionStart,e.target.selectionEnd,'end');
      a.composer=e.target.value;
      saveComposer(a);
    }
    queueFiles(a,files);
  });
  el.addEventListener('focusout',e=>{
    const control=e.target.closest('.wa-model-control');
    if(control?.querySelector('.wa-model-menu:not([hidden])')&&!control.contains(e.relatedTarget))setModelMenu(control,false);
  });
  el.addEventListener('keydown',e=>{
    const control=e.target.closest('.wa-model-control');
    const trigger=control?.querySelector('[data-model-trigger]');
    if(trigger){
      if(trigger.getAttribute('aria-expanded')==='true'){
        if(e.key==='Escape'||e.key==='Tab'){
          if(e.key==='Escape')e.preventDefault();
          setModelMenu(control,false);
          trigger.focus();
          return;
        }
        const options=[...control.querySelectorAll('[data-model-option]')], index=options.indexOf(e.target);
        const positions={Home:0,End:options.length-1,ArrowUp:(index-1+options.length)%options.length,ArrowDown:(index+1)%options.length};
        if(Object.hasOwn(positions,e.key)){
          e.preventDefault();options[positions[e.key]].focus();return;
        }
      }else if((e.key==='ArrowDown'||e.key==='ArrowUp')&&!a.modelChange&&!activeJob(a.key)){
        e.preventDefault();setModelMenu(control,true);return;
      }
    }
    if(e.target.matches('.wa-composer textarea')&&e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&e.keyCode!==229){e.preventDefault();e.target.form.requestSubmit();}
  });
  el.addEventListener('submit',async e=>{
    e.preventDefault();
    if(e.target.matches('[data-candidate-edit]')){
      const f=e.target, b=e.submitter;if(b)b.disabled=true;
      try{await a.ctx.api('collector.update',{id:f.dataset.candidateEdit,title:f.elements.title.value,detail:f.elements.detail.value});a.ctx.toast('草稿修改已保存');await loadInbox(a);}
      catch(err){errorNote(a.ctx,err);}finally{if(b)b.disabled=false;}return;
    }
    if(e.target.matches('.wa-composer'))await submitMessage(a,e.target.elements.message.value,a.pendingFiles);
    if(e.target.matches('.wa-inbox-tool')){a.day=e.target.elements.day.value;await runCollector(a);}
  });
}
export function openAssistant(ctx,opts={}) {
  if(opts.reportText){
    record(threadKey,{kind:'snapshot',label:opts.reportTitle||'已发送到当前对话',content:String(opts.reportText)});
  }
  incoming={taskId:opts.taskId,entryId:opts.entryId,viewDay:opts.viewDay,day:opts.day,mode:opts.mode,intent:opts.intent};
  return ctx.go('assistant');
}
const composerKey='worklog.assistant.composer.v1';
function saveComposer(a){
  try{
    if(a.composer)sessionStorage.setItem(composerKey,JSON.stringify({opts:a.opts,prompt:a.prompt,composer:a.composer}));
    else sessionStorage.removeItem(composerKey);
  }catch{}
}
function prefill(state,opts){
  const task=state.tasks.find(t=>t.id===opts.taskId);
  if(!task)return '';
  if(opts.entryId){
    const entry=state.entries.find(e=>e.id===opts.entryId);
    if(!entry)return '';
    return '请修改任务「'+task.title+'」在 '+entry.day+' 的进展「'+entry.title+'」。\n原内容：'+(entry.detail||entry.title)+'\n修改为：';
  }
  return opts.intent==='edit-task'?'请更新任务「'+task.title+'」，具体修改为：':'请为任务「'+task.title+'」记录进展，具体内容为：';
}
export function renderAssistant(ctx) {
  if(!active){
    active={ctx,opts:{},key:threadKey,tab:'chat',day:ctx.day,prompt:'',composer:'',pendingFiles:[],items:[],inboxGeneration:0};
    try{
      const saved=JSON.parse(sessionStorage.getItem(composerKey));
      if(saved&&typeof saved.composer==='string'&&saved.opts&&typeof saved.opts==='object'){
        active.opts=saved.opts;active.prompt=saved.prompt||'';active.composer=saved.composer;
      }
    }catch{}
  }
  active.ctx=ctx;
  const legacy=ctx.assistant&&Object.values(ctx.assistant).some(Boolean);
  const opts=incoming||(legacy?ctx.assistant:null);
  incoming=null;
  if(opts){
    const nextPrompt=prefill(ctx.state,opts);
    if(nextPrompt){
      active.composer=nextPrompt;
      active.focusComposer=true;
    }else if(active.composer===active.prompt)active.composer='';
    active.opts=opts;active.prompt=nextPrompt;
    active.day=opts.day||ctx.day;
    active.tab=showCodexCollection&&opts.mode==='codex'?'codex':'chat';
    saveComposer(active);
  }
  if(legacy)history.replaceState(history.state,'','#assistant');
  return '<section id="wa-assistant" class="wa-assistant-page" aria-label="工作助手">'+
    chatHeader(active)+(active.tab==='chat'?chatHTML(active):inboxHTML(active))+'</section>';
}
export function bindAssistant() {
  bindPage(assistantNode(),active);
  if(active.tab==='codex'&&!active.inboxGeneration)void loadInbox(active);
  else if(active.tab==='chat'){fitComposer();scrollBottom();}
  if(active.focusComposer){
    const field=assistantNode().querySelector('.wa-composer textarea');
    field.focus({preventScroll:true});
    field.setSelectionRange(field.value.length,field.value.length);
    active.focusComposer=false;
  }
}
export function renderSettings(ctx) {
  const tabs=[['models','模型连接'],['preferences','助手提示词'],['office-bot','办公机器人']];
  if(showCodexCollection)tabs.push(['collector','Codex 取材']);
  const current=tabs.some(([id])=>id===ctx.focus)?ctx.focus:'models';
  const body=current==='office-bot'?'<div data-office-settings><p class="wa-note">正在读取机器人配置…</p></div>':
    ({models:modelsHTML,preferences:prefsHTML,collector:collectorHTML}[current])(ctx);
  return '<div class="wa-settings" id="wa-settings"><header class="wa-page-head"><h1>设置</h1>'+
    '<div class="wa-updates" data-update-controls hidden><div class="wa-update-summary"><p data-update-status role="status"></p>'+
    '<div class="wa-update-actions"><button type="button" class="btn" data-check-update>检查更新</button>'+
    '<a class="wa-link" href="https://github.com/Kingdo777/Journal/releases" target="_blank" rel="noopener noreferrer">版本记录</a></div></div></div></header>'+
    '<nav class="wa-tabs" aria-label="设置分类">'+
    tabs.map(([id,label])=>'<a href="'+escape(ctx.nav('settings',{focus:id}))+'"'+
      (current===id?' aria-current="page"':'')+'>'+label+'</a>').join('')+
    '</nav><div class="wa-settings-body">'+body+'</div></div>';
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
  bindUpdateControls(root.querySelector('[data-update-controls]'), ctx);
  const bot=root.querySelector('[data-office-settings]');
  if(bot)void bindOfficeBot(bot,ctx);
  root.addEventListener('click',async e=>{
    const b=e.target.closest('button');
    if(!b) return;
    if (b.dataset.profile) {settingsUI.profile=b.dataset.profile;rerenderSettings(ctx);return;}
    if(b.dataset.wa==='reset-prefs') {
      const field=b.form.elements.preferences; field.value=''; field.focus(); return;
    }
    if(b.dataset.wa==='remove-model'){
      const id=b.form.elements.id.value,profile=ctx.state.settings.profiles.find(p=>p.id===id);
      if(!profile||!window.confirm('删除模型连接「'+profile.name+'」及其已保存的密钥？'))return;
      b.disabled=true;
      try{await ctx.api('model.delete',{id});settingsUI.profile=null;await ctx.refresh();ctx.toast('已删除连接');}
      catch(err){errorNote(ctx,err);}finally{b.disabled=false;}
      return;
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
      if(action==='model'){
        const res=await ctx.api('model.save',modelPayload(form));settingsUI.profile=res.profile?.id||res.id||null;
      }else if(action==='preferences'){await ctx.api('model.prefs',{preferences:data.preferences});}
      else if(action==='collector'){await ctx.api('collector.save',{projects:data.projects.split(/\r?\n/).map(x=>x.trim()).filter(Boolean),enabled:form.elements.enabled.checked,time:data.time});}
      await ctx.refresh();ctx.toast('设置已保存');
    }catch(err){errorNote(ctx,err);}finally{if(submit)submit.disabled=false;}
  });
}

let lastUpdateStatus = null;
let manualUpdateCheck = null;

async function readUpdateStatus() {
  const response = await fetch('/api/update-status', {cache:'no-store'});
  if (!response.ok) throw new Error('暂时无法读取更新状态');
  return response.json();
}

function bindUpdateControls(panel, ctx) {
  const output = panel.querySelector('[data-update-status]');
  const button = panel.querySelector('[data-check-update]');
  let revision = 0, timer;

  function display(update) {
    panel.hidden = !update?.enabled;
    if (panel.hidden) return;
    const busy = Boolean(manualUpdateCheck) || update.status === 'busy';
    button.hidden = !update.can_check;
    button.disabled = busy;
    let note = '已启用自动更新';
    if (busy) note = '正在检查并下载可用更新…';
    else if (update.status === 'error') note = update.message || '暂时无法检查更新';
    else if (update.pending > update.running) {
      note = '版本 ' + update.pending + ' 已下载。' + (window.workJournalAutoRestart === true
        ? '完成编辑后，桌面应用会自动重启。如有网站模式启动终端，请先关闭。'
        : '关闭所有工作手记窗口和网站模式启动终端，再打开即可更新。');
    } else if (update.status === 'current' || update.status === 'ready') note = '已是最新版本';
    output.textContent = (update.running ? '版本 ' + update.running : '初始版本') + ' · ' + note;
  }

  async function refresh(manual = false) {
    if (!panel.isConnected) return;
    clearTimeout(timer);
    const request = ++revision;
    if (manual && !manualUpdateCheck) {
      manualUpdateCheck = ctx.api('update-check').finally(() => { manualUpdateCheck = null; });
    }
    display(lastUpdateStatus);
    let update;
    try {
      update = await (manualUpdateCheck || readUpdateStatus());
    } catch (error) {
      if (lastUpdateStatus?.enabled) {
        update = {...lastUpdateStatus, status:'error', message: error instanceof TypeError ? '无法连接工作手记，请稍后重试。' : error.message};
      }
    }
    if (request !== revision || !panel.isConnected) return;
    if (update) lastUpdateStatus = update;
    display(lastUpdateStatus);
    if (lastUpdateStatus?.enabled !== false) {
      timer = setTimeout(refresh, lastUpdateStatus?.status === 'busy' ? 1500 : 15000);
    }
  }
  button.addEventListener('click', () => refresh(true));
  refresh();
}
