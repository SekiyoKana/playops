const paths={dashboard:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',layers:'m12 3 10 6-10 6L2 9 12 3Z M2 13l10 6 10-6 M2 17l10 6 10-6',device:'M7 2h10a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2Z M10 18h4 M10 5h4',puzzle:'M4 4h6c-1-5 5-5 4 0h6v6c5-1 5 5 0 4v6h-6c1-5-5-5-4 0H4v-6c5 1 5-5 0-4V4Z',history:'M3 11a9 9 0 1 1 2 7 M3 4v7h7 M12 7v5l3 2',activity:'M2 12h4l3-8 6 16 3-8h4',plus:'M12 5v14 M5 12h14',settings:'m9 3 1-1h4l1 3 3 1 3 1v4l-2 2 1 3-3 3-3-1-2 2H8l-1-3-3-1-2-1v-4l2-2-1-3 3-3 3 1Z M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z','chevron-right':'m9 5 7 7-7 7','arrow-right':'M4 12h16 m-6-6 6 6-6 6','arrow-up-right':'M6 18 18 6 M6 6h12v12',monitor:'M3 4h18v13H3z M12 17v4 M8 21h8',camera:'M3 6h4l2-3h6l2 3h4v14H3V6Z M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0Z',expand:'M8 3H3v5 M16 3h5v5 M21 16v5h-5 M8 21H3v-5',wifi:'M2 8a16 16 0 0 1 20 0 M5 12a11 11 0 0 1 14 0 M8 16a6 6 0 0 1 8 0 M12 20h.01',shield:'m12 2 9 4v6c0 5-9 10-9 10S3 17 3 12V6l9-4Z m-4 10 3 3 5-6',terminal:'m4 6 6 6-6 6 M13 18h7',crosshair:'M12 2v4 M12 18v4 M2 12h4 M18 12h4 M19 12a7 7 0 1 1-14 0 7 7 0 0 1 14 0Z M12 11v2',repeat:'m17 2 4 4-4 4 M3 11V8a2 2 0 0 1 2-2h16 M7 22l-4-4 4-4 M21 13v3a2 2 0 0 1-2 2H3',play:'m8 4 12 8-12 8V4Z',pause:'M8 4v16 M16 4v16',sparkles:'m12 2 3 7 7 3-7 3-3 7-3-7-7-3 7-3 3-7Z M20 2v4 M18 4h4',info:'M12 8h.01 M12 11v6 M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z',refresh:'M21 4v6h-6 M3 20v-6h6 M5 7a8 8 0 0 1 13-2l3 5 M3 14l3 5a8 8 0 0 0 13-2',upload:'M12 16V3 m-5 5 5-5 5 5 M4 16v5h16v-5',download:'M12 3v13 m-5-5 5 5 5-5 M4 16v5h16v-5',x:'m6 6 12 12 M6 18 18 6',link:'m10 13 4-4 M8 16l-1 1a4 4 0 0 1-6-6l4-4a4 4 0 0 1 6 0 M16 8l1-1a4 4 0 0 1 6 6l-4 4a4 4 0 0 1-6 0',check:'m5 12 4 4L19 6',gift:'M3 8h18v4H3z M5 12v9h14v-9 M12 8v13 M12 8C4 9 4 1 8 3l4 5Z M12 8c8 1 8-7 4-5l-4 5Z',users:'M16 21v-3a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v3 M13 6a4 4 0 1 1-8 0 4 4 0 0 1 8 0Z M17 3a4 4 0 0 1 0 8 M22 21v-3a4 4 0 0 0-3-4',castle:'M3 21V9h4v4h3V5h4v8h3V9h4v12H3Z M10 21v-5h4v5 M2 21h20',compass:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z m-6-4-3 5-5 3 3-5 5-3Z',clock:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z M12 6v6l4 2'};
Object.assign(paths,{trash:'M3 6h18 M9 6V3h6v3 M5 6l1 15h12l1-15 M10 10v7 M14 10v7',book:'M4 3h7c1 0 1 1 1 1s0-1 1-1h7v17h-7c-1 0-1 1-1 1s0-1-1-1H4V3Z M12 4v17',power:'M12 2v10 M5 5a9 9 0 1 0 14 0',eye:'M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z'});
paths.image='M3 4h18v16H3z M3 16l5-5 4 4 4-5 5 6 M8 8h.01';
function icon(name){return `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${paths[name]||paths.layers}"/></svg>`}
function hydrateIcons(root=document){root.querySelectorAll('[data-icon]').forEach(el=>el.innerHTML=icon(el.dataset.icon))}
hydrateIcons();
const $=id=>document.getElementById(id),esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const state={token:'',sessions:[],adapters:[],model:{},active:'demo',detail:null,selected:new Set(),view:'dashboard',polling:false,errors:0,streamKey:null,recovery:null,pendingAction:false};
const taskInfo={daily_rewards:{name:'日常奖励',icon:'gift',sub:'领取已完成任务奖励'},alliance_help:{name:'联盟帮助',icon:'users',sub:'免费帮助联盟成员'},city_queues:{name:'建造与训练',icon:'castle',sub:'检查并提交空闲队列'},resource_gather:{name:'资源采集',icon:'compass',sub:'派出空闲采集队伍'}};
const statusNames={pending:'待执行',running:'执行中',complete:'已完成',already_complete:'已完成',failed:'执行失败',attention:'待处理',cancelled:'已停止',dependency_pending:'等待依赖'};
const pageInfo={knowledge:['经验与知识','KNOWLEDGE & EXPERIENCE.','查看和管理游戏助手的记忆。'],plugins:['插件管理','AGENT PLUGINS.','集中管理游戏助手注入的插件和页面操作记忆。'],dashboard:['指挥工作台','YOUR GAMES. UNDER CONTROL.','让日常自动完成，把时间留给策略。'],tasks:['任务编排','PLAN YOUR NEXT MOVE.','管理当前游戏适配器中的自动化任务、执行周期与操作条件。'],adapters:['游戏适配器','BUILT FOR YOUR GAME.','每款游戏维护一份独立适配器，聚合该游戏的全部自动化任务。']};
const nameOf=id=>taskInfo[id]?.name||id;
const dateTime=t=>new Date(t*1000).toLocaleString('zh-CN',{hour12:false});
const timeOf=t=>new Date(t*1000).toLocaleTimeString('zh-CN',{hour12:false});
function badge(status){return `<span class="status-badge ${esc(status)}">${status==='complete'?icon('check'):''}${esc(statusNames[status]||status)}</span>`}
function toast(message,error=false){const el=$('toast');el.textContent=message;el.className='toast visible'+(error?' error':'');clearTimeout(toast.timer);toast.timer=setTimeout(()=>el.classList.remove('visible'),4500)}
async function api(path,options={}){
  const mutation=options.method&&options.method!=='GET';
  for(let attempt=0;attempt<2;attempt++){
    const headers={'Content-Type':'application/json',...(options.headers||{})};
    if(mutation)headers['X-Playops-Token']=state.token;
    const response=await fetch(path,{...options,headers,signal:options.signal||AbortSignal.timeout(45000)});
    const data=await response.json();
    if(response.status===403&&data.code==='token_expired'&&mutation&&attempt===0){
      const fresh=await fetch('/api/bootstrap',{cache:'no-store',signal:AbortSignal.timeout(15000)});
      if(!fresh.ok)throw new Error('工作台连接更新失败，请刷新页面');
      state.token=(await fresh.json()).token;
      continue;
    }
    if(!response.ok)throw new Error(data.error||data.detail?.[0]?.msg||'请求失败，请重试');
    return data;
  }
}

function setView(view){if(!pageInfo[view])view='dashboard';state.view=view;document.body.dataset.view=view;window.scrollTo({top:0,behavior:'instant'});document.querySelectorAll('[data-view]').forEach(x=>x.classList.toggle('active',x.dataset.view===view));document.querySelectorAll('[data-nav]').forEach(x=>x.classList.toggle('active',x.dataset.nav===view));const [title,eyebrow,sub]=pageInfo[view];$('breadcrumb-title').textContent=title;$('page-title').innerHTML=esc(title)+'<span class="heading-square"></span>';$('page-eyebrow').textContent=eyebrow;$('page-subtitle').textContent=sub;if(state.detail)renderDetail();if(view==='adapters')renderAdapters();if(view==='dashboard'&&state.streamKey!==state.active)connectStream();window.dispatchEvent(new Event('playops:view'))}
window.addEventListener('hashchange',()=>setView(location.hash.slice(1)));
function connectionMode(s){return ({demo:'演示环境',adb:'Android · ADB','android-emulator':'Android 模拟器','ios-simulator':'iOS Simulator',lan:'App 连接'}[s.mode]||s.mode)}
function connectionLabel(s){
  if(s.mode==='lan')return 'App';
  if(s.mode==='demo')return '演示';
  if(s.mode==='android-emulator')return 'Android 模拟器';
  if(s.mode==='ios-simulator')return 'iOS 模拟器';
  return /^(?:\[[^\]]+\]|[0-9.]+):[0-9]+$/.test(String(s.serial||''))?'Wi-Fi (ADB)':'USB (ADB)';
}
function lastConnections(){try{return JSON.parse(localStorage.getItem('playops.lastConnections')||'{}')}catch{return {}}}
function saveLastConnection(group,id){try{const saved=lastConnections();saved[group]=id;localStorage.setItem('playops.lastConnections',JSON.stringify(saved))}catch{}}
function activeDeviceGroup(){
  const active=state.sessions.find(s=>s.id===state.active);
  if(!active)return null;
  const key=active.mode==='demo'?'demo':(active.name||active.id);
  return {key,active,sessions:state.sessions.filter(s=>active.mode==='demo'?s.mode==='demo':((s.name||s.id)===key))};
}
function renderConnectionSwitch(){
  const select=$('connection-select');if(!select)return;
  const group=activeDeviceGroup();
  if(!group){select.innerHTML='';select.disabled=true;$('channel-switch').hidden=true;return}
  const options=group.sessions.map(s=>`<option value="${esc(s.id)}">${esc(connectionLabel(s))}</option>`).join('');
  if(select.innerHTML!==options)select.innerHTML=options;
  select.value=state.active;
  const multiple=group.sessions.length>1;
  select.disabled=!multiple;
  $('channel-switch').hidden=!multiple;
  select.title=multiple?'同一台设备的另一条连接通道':'当前设备只有一种连接通道';
}
const deviceStates={off:['已关机','offline'],starting:['开机中','warning'],stopping:['关机中','warning'],ready:['空闲',''],running:['任务运行中','warning'],agent:['助手工作','warning'],planning:['规划中','warning'],installing:['安装中','warning']};
function sessionState(s){return s?.state||(s?.installing?'installing':s?.planning?'planning':s?.running?(s.execution_mode==='agent'?'agent':'running'):'ready')}
function sessionStateLabel(s){return (deviceStates[sessionState(s)]||deviceStates.ready)[0]}
function activeSession(){return state.sessions.find(s=>s.id===state.active)||null}
const simulatorPowerTransitions=new Set();
function simulatorPowerButtons(s){
  if(!s?.power_managed)return '';
  const changing=simulatorPowerTransitions.has(s.id)||['starting','stopping'].includes(s.power_state);
  const blocked=changing||s.running||s.planning||s.installing;
  return `<div class="vm-power-buttons" role="group" aria-label="${esc(s.name)}电源控制"><button type="button" class="text-link device-inline" data-vm-power="on" data-vm-id="${esc(s.id)}" title="开机 ${esc(s.name)}" aria-label="开机 ${esc(s.name)}" ${blocked||s.power_state!=='off'?'disabled':''}>${icon('play')}<span>${changing&&s.power_state!=='stopping'&&s.power_state!=='on'?'开机中':'开机'}</span></button><button type="button" class="text-link device-inline" data-vm-power="off" data-vm-id="${esc(s.id)}" title="关机 ${esc(s.name)}" aria-label="关机 ${esc(s.name)}" ${blocked||s.power_state!=='on'?'disabled':''}>${icon('power')}<span>${changing&&(s.power_state==='stopping'||s.power_state==='on')?'关机中':'关机'}</span></button></div>`;
}
function groupKeyOf(s){return !s?'':(s.mode==='demo'?'demo':(s.name||s.id))}
function installBlockReason(s){
  if(!s)return '尚未选择设备';
  if(['off','starting','stopping'].includes(s.power_state))return '请先将模拟器开机';
  if(s.installing)return '正在安装另一个应用，完成后再拖入';
  if(s.planning)return '正在规划任务，结束后再拖入';
  if(s.running)return '当前设备正在执行任务，停止后即可安装';
  if(s.mode==='lan')return 'App 连接不支持从工作台安装，请在手机上安装';
  if(!['adb','android-emulator'].includes(s.mode))return '演示环境和 iOS 环境不能安装 Android 安装包';
  return '';
}
function runBlockReason(s){
  if(!s)return '尚未选择设备';
  if(['off','starting','stopping'].includes(s.power_state))return '请先将模拟器开机';
  if(s.installing)return '正在安装应用，完成后再启动任务';
  if(s.planning)return '正在规划任务';
  return '';
}
function renderDevicePill(){
  const session=activeSession();
  const dot=$('device-pill-dot');
  if(!session){$('device-pill-name').textContent='未选择设备';$('device-pill-state').textContent='请添加设备';$('device-switch-open').title='切换当前设备';dot.className='status-dot offline';return}
  const st=sessionState(session);
  $('device-pill-name').textContent=session.mode==='demo'?'演示环境':(session.name||session.id);
  $('device-pill-state').textContent=connectionLabel(session)+' · '+sessionStateLabel(session);
  $('device-switch-open').title=$('device-pill-name').textContent+' · '+$('device-pill-state').textContent+' · 点击切换设备';
  dot.className='status-dot'+(st==='ready'?'':' '+((deviceStates[st]||deviceStates.ready)[1]||'warning'));
  const busy=state.sessions.filter(s=>s.id!==state.active&&s.running);
  const banner=$('others-running');
  if(banner){banner.hidden=!busy.length;banner.textContent=`+${busy.length}`;banner.setAttribute('aria-label',`另有 ${busy.length} 台设备在运行，查看设备`);banner.title=busy.map(s=>`${s.name||s.id} · ${sessionStateLabel(s)}`).join('\n')}
}
function renderDeviceSwitch(){
  const list=$('device-switch-list');if(!list)return;
  const groups=deviceGroups();
  const html=groups.map(group=>{
    const shown=group.sessions.find(s=>s.id===state.active)||group.current;
    const st=sessionState(shown);
    const active=group.active;
    return `<div class="device-switch-row ${active?'active':''}"><button type="button" class="device-switch-main" data-switch="${esc(shown.id)}"><span class="status-dot ${st==='ready'?'':'warning'}"></span><span class="device-switch-text"><b>${esc(group.name)}</b><small title="${esc(shown.serial||'内置模拟器')}">${esc(connectionLabel(shown))} · ${esc(sessionStateLabel(shown))}${active?' · 当前设备':''}</small></span>${active?'':`<i data-icon="arrow-right"></i>`}</button>${group.sessions.length>1?`<div class="device-switch-paths">${group.sessions.map(s=>`<button type="button" class="device-mode-chip ${s.id===shown.id?'current':''}" data-switch="${esc(s.id)}">${esc(connectionLabel(s))} · ${esc(sessionStateLabel(s))}</button>`).join('')}</div>`:''}</div>`;
  }).join('');
  list.innerHTML=html||'<div class="inline-notice">还没有设备。点击下方“添加设备或通道”连接一台 Android 手机、模拟器，或使用演示环境。</div>';
  list.querySelectorAll('[data-switch]').forEach(b=>b.onclick=()=>switchToDevice(b.dataset.switch));
  hydrateIcons(list);
}
function switchToDevice(id){
  const dialog=$('device-switch-dialog');if(dialog?.open)dialog.close();
  if(id!==state.active)return switchSession(id);
  location.hash='dashboard';
}
function openDeviceSwitch(){renderDeviceSwitch();$('device-switch-dialog').showModal()}
$('others-running').onclick=openDeviceSwitch;
// Region overlay: draw exactly what the agent was shown, for humans only.
function regionRect(box,content){
  const c=Array.isArray(content)&&content.length===4?content:[0,0,1,1];
  const cw=(c[2]-c[0])||1,ch=(c[3]-c[1])||1;
  const clamp=v=>Math.max(0,Math.min(1,v));
  const left=clamp((box[0]-c[0])/cw),top=clamp((box[1]-c[1])/ch);
  const right=clamp((box[2]-c[0])/cw),bottom=clamp((box[3]-c[1])/ch);
  return {left:left*100,top:top*100,width:Math.max(0,right-left)*100,height:Math.max(0,bottom-top)*100,visible:right-left>.001&&bottom-top>.001};
}
function regionToggleHint(agent){
  const counts=agent?.region_counts||{};
  const error=String(agent?.detector_error||'');
  const has=Array.isArray(agent?.candidate_regions)&&agent.candidate_regions.length;
  const nodes=counts.accessibility||0, yolo=counts.yolo||0, panel=counts.panel||0;
  const second=error?'⚠':(yolo||(panel?panel+'P':0));
  const text=has?`识别框 ${nodes}+${second}`:'识别框';
  const source=agent?.detector_source||'';
  const title=error?`本地检测器不可用：${error}`
    :`绿色实线=无障碍节点，蓝色虚线=本地 YOLO，橙色点线=面板/文本块候选${source?`；本机检测器：${source==='yolo'?'YOLO 权重':'面板启发式'}`:''}。决策期间显示操作前截图，决策结束后恢复实时画面。只用于人工检查，不参与决策。`;
  return {text,title,has:Boolean(has),error,source,nodes,yolo,panel};
}
let showRegions=true;
try{showRegions=localStorage.getItem('playops.showRegions')!=='0'}catch{}
function clearRegionPreview(){
  const layer=$('region-overlay'),preview=$('region-frame');
  if(layer){layer.hidden=true;layer.innerHTML=''}
  if(!preview)return;
  const visible=!preview.hidden;
  preview.hidden=true;preview.onload=null;preview.onerror=null;preview.dataset.frame='';
  preview.removeAttribute('src');
  preview.parentElement.classList.remove('region-preview-active');
  if(visible&&state.detail?.stream?.width)applyDeviceDisplay(state.detail.stream.width,state.detail.stream.height);
}
function renderRegions(detail){
  const layer=$('region-overlay'),toggle=$('region-toggle'),preview=$('region-frame');
  if(!layer||!toggle||!preview)return;
  toggle.setAttribute('aria-pressed',String(showRegions));
  const agent=detail?.agent||{};
  const regions=Array.isArray(agent.candidate_regions)?agent.candidate_regions:[];
  const frame=agent.region_frame;
  const hint=regionToggleHint(agent);
  toggle.textContent=hint.text;
  toggle.title=hint.title;
  if(!showRegions||!detail?.running||!regions.length||!agent.id||!frame?.id){clearRegionPreview();return}
  const url=`/api/agents/${encodeURIComponent(agent.id)}/region-previews/${encodeURIComponent(frame.id)}.jpg`;
  if(preview.dataset.frame!==url){
    clearRegionPreview();
    preview.dataset.frame=url;
    preview.onload=()=>{
      if(preview.dataset.frame!==url||!showRegions)return;
      preview.hidden=false;
      preview.parentElement.classList.add('region-preview-active');
      applyDeviceDisplay(frame.width,frame.height);
      layer.hidden=!layer.innerHTML;
    };
    preview.onerror=()=>{if(preview.dataset.frame===url)clearRegionPreview()};
    preview.src=url;
  }
  const content=[0,0,1,1];
  const snapped=agent.snapped||'';
  const html=regions.map(region=>{
    const rect=regionRect(region.box,content);
    if(!rect.visible)return '';
    const kind=region.source==='yolo'?'yolo':region.source==='panel'?'panel':'accessibility';
    const hit=region.id&&region.id===snapped?' snapped':'';
    return `<span class="region-box ${kind}${hit}" style="left:${rect.left.toFixed(2)}%;top:${rect.top.toFixed(2)}%;width:${rect.width.toFixed(2)}%;height:${rect.height.toFixed(2)}%" title="${esc(region.label||region.id||'')}"><b>${esc(region.id||'')}</b></span>`;
  }).join('');
  layer.innerHTML=html;
  layer.hidden=preview.hidden||!html;
}
$('region-toggle').onclick=()=>{showRegions=!showRegions;try{localStorage.setItem('playops.showRegions',showRegions?'1':'0')}catch{}renderRegions(state.detail)};
window.playops={sessionState,sessionStateLabel,activeSession,installBlockReason,runBlockReason,switchToDevice,regionRect,regionToggleHint,renderRegions,regionsVisible:()=>showRegions};
function renderSidebar(){renderConnectionSwitch();renderDevicePill();renderDeviceSwitch()}
function openDeviceCenter(){renderDevices();$('device-center-dialog').showModal();window.dispatchEvent(new Event('playops:devices'))}
window.openDeviceCenter=openDeviceCenter;
$('connection-select').onchange=async e=>{
  const id=e.target.value;
  const target=state.sessions.find(s=>s.id===id);
  if(!target)return;
  const groupKey=target.mode==='demo'?'demo':(target.name||target.id);
  saveLastConnection(groupKey,id);
  if(id!==state.active)await switchSession(id);
  renderConnectionSwitch();
};
$('device-center-open').onclick=openDeviceCenter;
$('device-switch-open').onclick=openDeviceSwitch;
$('device-switch-add').onclick=()=>{const d=$('device-switch-dialog');if(d?.open)d.close();openDeviceCenter()};
$('device-switch-manage').onclick=()=>{const d=$('device-switch-dialog');if(d?.open)d.close();openDeviceCenter()};
async function switchSession(id){if(!state.sessions.some(s=>s.id===id))id=state.sessions[0]?.id||null;if(id===state.active&&state.detail)return;const target=state.sessions.find(s=>s.id===id);state.active=id;clearRegionPreview();state.selected.clear();state.detail=null;state.streamKey=null;renderOperationTrace(null);try{localStorage.setItem('playops.active',id);if(target){const groupKey=target.mode==='demo'?'demo':(target.name||target.id);saveLastConnection(groupKey,id);saveLastMode(groupKey,target.mode)}}catch{}renderSidebar();try{await poll(true);connectStream();location.hash='dashboard'}catch(e){toast(e.message,true)}}
function connectStream(){if(!state.active||['off','starting','stopping'].includes(state.detail?.power_state)){clearTimeout(connectStream.retry);$('live-frame').onerror=null;$('live-frame').removeAttribute('src');state.streamKey=state.active;return}state.streamKey=state.active;const image=$('live-frame');const key=state.active;image.onerror=()=>{$('stream-overlay').hidden=false;$('stream-overlay').querySelector('strong').textContent='画面连接中断';clearTimeout(connectStream.retry);connectStream.retry=setTimeout(()=>{if(state.active===key&&state.view==='dashboard')connectStream()},2500)};image.src=`/api/sessions/${encodeURIComponent(state.active)}/stream?t=${Date.now()}`}
function period(task){return task.schedule==='daily'?'每日重置':task.interval_seconds>=3600?`每 ${+(task.interval_seconds/3600).toFixed(1)} 小时`:`每 ${Math.round(task.interval_seconds/60)} 分钟`}
function renderTasks(){const d=state.detail;const selected=state.selected;const complete=d.tasks.filter(t=>t.status==='complete').length;const percentage=Math.round(complete/Math.max(d.tasks.length,1)*100);$('mission-done').textContent=String(complete).padStart(2,'0');$('mission-total').textContent=String(d.tasks.length).padStart(2,'0');$('progress-percent').textContent=percentage+'%';$('progress-ring').style.setProperty('--progress',percentage+'%');$('mission-progress-fill').style.width=percentage+'%';$('overview-complete').textContent=`${complete} / ${d.tasks.length}`;
const html=d.tasks.length?d.tasks.map(t=>{const info=taskInfo[t.id]||{name:t.description||t.id,icon:'layers',sub:t.description};return `<label class="task-item" title="${esc(t.description)}"><input type="checkbox" data-task="${esc(t.id)}" ${selected.has(t.id)?'checked':''} ${d.running||!t.enabled?'disabled':''}><span class="task-check">${icon('check')}</span><span class="task-icon">${icon(info.icon)}</span><span class="task-text"><span class="task-title">${esc(info.name)}</span><span class="task-meta">${esc(period(t))} · ${t.steps} 步</span></span><span class="task-state ${esc(t.status)}">${t.status==='complete'?icon('check'):''}${esc(t.enabled?(statusNames[t.status]||t.status):'未启用')}</span></label>`}).join(''):'<div class="hud-empty">当前设备没有已启用的任务。可从游戏助手生成游戏适配器。</div>';
if($('task-list').innerHTML!==html){$('task-list').innerHTML=html;$('task-list').querySelectorAll('[data-task]').forEach(input=>input.onchange=()=>{if(input.checked)selected.add(input.dataset.task);else selected.delete(input.dataset.task);renderTasks()})}
$('select-all').disabled=d.running;$('run-button').hidden=d.running;$('stop-button').hidden=!d.running;const agentRunning=d.running&&d.execution_mode==='agent';$('stop-button').querySelector('span').textContent=agentRunning?'停止助手':'停止执行';$('run-button').disabled=state.pendingAction||selected.size===0||Boolean(runBlockReason(d));$('schedule-toggle').disabled=d.running;$('mission-note').textContent=d.running?(agentRunning?'游戏助手工作中 · 可在右侧暂停':d.scheduled?'持续托管中':'任务执行中'):`等待指令 · ${selected.size} 项任务已选择`;
$('tasks-table').innerHTML=d.tasks.length?d.tasks.map(t=>{const label=taskInfo[t.id]?.name||t.description||t.id;return `<tr><td><strong>${esc(label)}</strong></td><td>${esc(period(t))}</td><td>${t.steps}</td><td>${t.risks.map(r=>`<span class="task-pill">${esc(r)}</span>`).join('')}</td><td>${badge(t.status)}</td><td><button type="button" class="text-link" data-select-task="${esc(t.id)}" ${d.running||!t.enabled?'disabled':''}>选择任务</button> <button type="button" class="text-link" data-config-delete="task" data-adapter-id="${esc(d.adapter_id)}" data-task-id="${esc(t.id)}" data-task-name="${esc(label)}" title="${esc(t.delete_reason||'删除此任务')}" ${t.deletable?'':'disabled'}>删除</button></td></tr>`}).join(''):'<tr><td class="table-empty" colspan="6">当前设备未配置自动化任务，可点击右上角“新增自动化任务”自动采集并生成。</td></tr>';
$('tasks-table').querySelectorAll('[data-select-task]').forEach(button=>button.onclick=()=>{
  state.selected=new Set([button.dataset.selectTask]);
  location.hash='dashboard';
  openTaskHud();
});
}
function eventMessage(event){const x=event.detail,t=nameOf(event.task),step=x.step||'';const labels={decision_branch:`匹配分支 · ${x.state}`,task_started:`开始执行「${t}」`,step_satisfied:`状态验证通过 · ${step}`,action_pending:`执行操作 · ${step}`,action_verified:`操作结果已验证 · ${step}`,task_complete:`「${t}」执行完成`,task_failed:`「${t}」执行失败`,task_attention:`「${t}」需要人工处理`,task_cancelled:`「${t}」已停止`,step_skipped:`跳过可选步骤 · ${step}`,worker_failed:'任务执行异常',demo_reset:'演示环境已重置',operator_resolution:`「${t}」已人工处理`};return labels[event.kind]||event.kind}
function eventRows(events){if(!events.length)return `<div class="empty-activity"><span class="terminal-prompt">›</span><span>引擎已就绪，选择任务后即可开始执行。<small>每次操作与验证结果将在这里实时显示</small></span></div>`;return events.map(e=>`<div class="activity-row"><span class="activity-time">${esc(timeOf(e.time))}</span><span class="event-dot ${e.kind.includes('complete')||e.kind.includes('verified')?'complete':e.kind.includes('failed')?'failed':e.kind.includes('attention')?'attention':''}"></span><span class="activity-message">${esc(eventMessage(e))}${e.detail.error?`<small>${esc(e.detail.error)}</small>`:''}</span>${e.detail.screenshot?`<a class="text-link" href="/api/evidence/${e.id}" target="_blank" rel="noopener">截图${icon('arrow-up-right')}</a>`:''}</div>`).join('')}
function renderDetail(){const d=state.detail;if(!d)return;renderTasks();$('overview-actions').textContent=d.verified_actions;$('overview-status').textContent=d.error?'执行异常':d.running?(d.execution_mode==='agent'?(d.agent?.phase==='等待你的输入'?'等待你的回答':'助手工作中'):d.scheduled?'持续托管中':'执行中'):(d.tasks.some(t=>t.status==='attention')||d.result.some(r=>r.status==='attention'))?'等待处理':'准备就绪';$('stream-fps').textContent=d.stream.fps.toFixed(1);$('stream-latency').textContent=d.stream.capture_ms;$('stream-age').textContent=d.stream.connected?'画面已同步':d.stream.error?'连接异常':'等待画面';$('stage-dimensions').textContent=d.stream.width?`${d.stream.width} × ${d.stream.height}`:'等待采集';renderRegions(d);$('capture-state').textContent=d.stream.connected?'画面实时回传':d.stream.error?'画面采集失败':'画面采集中';const overlay=$('stream-overlay');overlay.hidden=d.stream.connected;if(!d.stream.connected){overlay.querySelector('strong').textContent=d.stream.error?'画面连接异常':'正在连接画面';overlay.querySelector('span').textContent=d.stream.error||'等待设备返回截图'}
const phone=$('live-frame').parentElement;const videoSurface=$('live-video');if(videoSurface&&!videoSurface.hidden)applyDeviceDisplay(videoSurface.width,videoSurface.height);else if(d.stream.width&&d.stream.height)applyDeviceDisplay(d.stream.width,d.stream.height);renderOperationTrace(d);const match=d.latest_match,box=$('recognition-box');box.hidden=!(match&&Date.now()/1000-match.at<2&&d.running);if(!box.hidden){const b=match.box,c=d.stream.content_box||[0,0,1,1],cw=(c[2]-c[0])||1,ch=(c[3]-c[1])||1;box.style.left=((b[0]-c[0])/cw)*100+'%';box.style.top=((b[1]-c[1])/ch)*100+'%';box.style.width=((b[2]-b[0])/cw)*100+'%';box.style.height=((b[3]-b[1])/ch)*100+'%'}
const feed=eventRows(d.events.slice(0,15));if($('activity-feed').innerHTML!==feed)$('activity-feed').innerHTML=feed;$('event-count').textContent=d.events.length;
$('history-table').innerHTML=d.runs.length?d.runs.map((r,index)=>`<tr><td><strong>${esc(nameOf(r.task))}</strong>${r.error?`<small>${esc(r.error)}</small>`:''}</td><td class="mono">${esc(r.window)}</td><td>${badge(r.status)}</td><td>${r.attempts}</td><td>${esc(dateTime(r.updated))}</td><td>${['attention','failed','cancelled'].includes(r.status)?`<button class="text-link" data-recover="${index}">处理任务${icon('arrow-up-right')}</button>`:'<span class="tiny-label">已记录</span>'}</td></tr>`).join(''):'<tr><td class="table-empty" colspan="6">暂无执行记录，启动任务后将在此显示。</td></tr>';$('history-table').querySelectorAll('[data-recover]').forEach(b=>b.onclick=()=>openRecover(d.runs[+b.dataset.recover]));
if(['off','starting','stopping'].includes(d.power_state)){$('overview-status').textContent=sessionStateLabel(d);$('stream-overlay').hidden=false;$('stream-overlay').querySelector('strong').textContent=sessionStateLabel(d);$('stream-overlay').querySelector('span').textContent='在“添加设备”的模拟器卡片底部点击“开机”';$('capture-state').textContent=sessionStateLabel(d);$('stream-age').textContent=sessionStateLabel(d);$('live-frame').removeAttribute('src')}const issue=d.error||d.result.find(r=>['attention','failed'].includes(r.status))?.error;$('execution-alert').hidden=!issue;$('execution-alert-text').textContent=issue||'';$('hud-toggle').classList.toggle('alert',Boolean(issue));if($('device-center-dialog')?.open)renderDevices();window.dispatchEvent(new Event('playops:state'))}
function lastModes(){try{return JSON.parse(localStorage.getItem('playops.lastModes')||'{}')}catch{return {}}}
function saveLastMode(group,mode){try{const modes=lastModes();modes[group]=mode;localStorage.setItem('playops.lastModes',JSON.stringify(modes));localStorage.setItem('playops.connectionMode',mode)}catch{}}
function deviceGroups(){
  const map=new Map(),groups=[];
  for(const s of state.sessions){
    const key=s.mode==='demo'?'demo':(s.name||s.id);
    if(!map.has(key)){const group={key,name:s.mode==='demo'?'演示环境':(s.name||s.id),sessions:[]};map.set(key,group);groups.push(group)}
    map.get(key).sessions.push(s);
  }
  const modes=lastModes();
  for(const group of groups){
    group.modes=[...new Set(group.sessions.map(s=>s.mode))];
    const connections=lastConnections();
    group.current=group.sessions.find(s=>s.id===state.active)||group.sessions.find(s=>s.id===connections[group.key])||group.sessions.find(s=>s.mode===modes[group.key])||group.sessions[0];
    group.active=group.sessions.some(s=>s.id===state.active);
  }
  return groups;
}
function renderDevices(){
  const groups=deviceGroups();
  const html=groups.map(group=>{
    const current=group.current;
    const reset=group.key==='demo'?`<button class="text-link device-inline" id="reset-demo">${icon('refresh')}重置演示环境</button>`:'';
    const remove=`<button type="button" class="icon-button device-delete" data-delete-group="${esc(group.key)}" title="删除设备 ${esc(group.name)}" aria-label="删除设备 ${esc(group.name)}">${icon('trash')}</button>`;
    const addLinks=group.key==='demo'?'<div class="device-add-links" aria-hidden="true"></div>':`<div class="device-add-links"><span>添加连接</span><button type="button" class="text-link device-inline" data-add-adb="${esc(group.key)}">${icon('device')}ADB</button><button type="button" class="text-link device-inline" data-add-wifi="${esc(group.key)}">${icon('wifi')}Wi-Fi</button><button type="button" class="text-link device-inline" data-add-app="${esc(group.key)}">${icon('link')}App</button></div>`;
    const update=group.key==='demo'?'':`<button class="text-link device-inline" data-update-app="${esc(group.key)}">${icon('download')}更新 App</button>`;
    const power=group.sessions.filter(s=>s.power_managed).map(simulatorPowerButtons).join('');
    const cardState=sessionState(group.sessions.find(s=>s.running)||current);
    const stateBadge=`<span class="status-badge ${cardState==='ready'?'':cardState==='installing'?'attention':'running'}">${esc(sessionStateLabel({state:cardState}))}</span>`;
    return `<article class="device-card ${group.active?'active':''}"><div class="device-card-icon">${icon('device')}</div><span class="tag muted">${group.active?'当前使用':'已保存'}</span><h3>${esc(group.name)}</h3><p>${esc(current.serial||'内置 SLG 模拟器')} · ${stateBadge}</p><div class="device-mode-chips">${group.sessions.map(s=>`<span class="device-mode-chip ${s.id===current.id?'current':''}">${esc(connectionLabel(s))}</span>`).join('')}</div><div class="device-card-info"><span>连接方式 · ${group.sessions.map(connectionLabel).join(' / ')}</span><span>上次 · ${esc(connectionLabel(current))}</span></div>${addLinks}<div class="device-card-actions"><button type="button" class="text-link device-inline" data-device="${esc(current.id)}">${icon('arrow-up-right')}${group.active?'查看画面':'切换设备'}</button>${update}</div><div class="device-card-footer">${power}${reset}${remove}</div></article>`;
  }).join('');
  if($('devices-grid').innerHTML!==html)$('devices-grid').innerHTML=html;
  $('devices-grid').querySelectorAll('[data-device]').forEach(b=>b.onclick=async()=>{
    const session=state.sessions.find(s=>s.id===b.dataset.device);
    if(!session)return;
    const groupKey=session.mode==='demo'?'demo':(session.name||session.id);saveLastConnection(groupKey,session.id);saveLastMode(groupKey,session.mode);
    const dialog=$('device-center-dialog');if(dialog&&dialog.open)dialog.close();
    if(b.dataset.device===state.active){location.hash='dashboard';return}
    await switchSession(b.dataset.device);
  });
  $('devices-grid').querySelectorAll('[data-client]').forEach(b=>b.onclick=async()=>{
    const id=b.dataset.client;
    const session=state.sessions.find(item=>item.id===id);
    if(!session||b.disabled)return;
    const original=b.innerHTML;
    b.disabled=true;b.textContent='安装中…';
    try{
      const updated=await api(`/api/sessions/${encodeURIComponent(id)}/client`,{method:'POST'});
      const index=state.sessions.findIndex(item=>item.id===id);
      if(index>=0)state.sessions[index]=updated;
      const result=updated.client_install||{};
      toast(result.status==='installed'?'PLAYOPS Link 已安装':(result.message||'客户端安装失败'),result.status!=='installed');
      await poll(true);
    }catch(e){toast(e.message,true)}finally{b.disabled=false;if(b.isConnected)b.innerHTML=original}
    renderDevices();
  });
  $('devices-grid').querySelectorAll('[data-delete-group]').forEach(b=>b.onclick=async()=>{
    const group=deviceGroups().find(item=>item.key===b.dataset.deleteGroup);
    if(!group)return;
    if(group.sessions.some(item=>item.running||item.planning||item.installing)){toast('请先停止任务或等待安装结束，再删除设备',true);return}
    if(!confirm(`从工作台删除设备“${group.name}”及其全部连接方式？这不会卸载手机里的 App。`))return;
    b.disabled=true;
    try{
      for(const session of group.sessions){
        await api(`/api/sessions/${encodeURIComponent(session.id)}`,{method:'DELETE'});
        state.sessions=state.sessions.filter(item=>item.id!==session.id);
      }
      toast('设备已删除');
      if(group.active)await switchSession(state.sessions[0]?.id||null);
      else{await poll(true);renderDevices()}
    }catch(e){toast(e.message,true)}finally{b.disabled=false}
  });
  $('devices-grid').querySelectorAll('[data-add-adb]').forEach(b=>b.onclick=()=>{
    const group=deviceGroups().find(item=>item.key===b.dataset.addAdb);if(!group)return;
    openConnect('',{name:group.current.name,account:group.current.account});
  });
  $('devices-grid').querySelectorAll('[data-add-wifi]').forEach(b=>b.onclick=()=>{
    const group=deviceGroups().find(item=>item.key===b.dataset.addWifi);if(!group)return;
    if(window.openWireless)window.openWireless({name:group.current.name,account:group.current.account});
  });
  $('devices-grid').querySelectorAll('[data-add-app]').forEach(b=>b.onclick=()=>{
    const group=deviceGroups().find(item=>item.key===b.dataset.addApp);if(!group)return;
    if(window.openDeviceLink)window.openDeviceLink({name:group.current.name,account:group.current.account});
  });
  $('devices-grid').querySelectorAll('[data-update-app]').forEach(b=>b.onclick=async()=>{
    const group=deviceGroups().find(item=>item.key===b.dataset.updateApp);
    if(!group)return;
    const adbSession=group.sessions.find(s=>['adb','android-emulator'].includes(s.mode));
    const adbSerial=adbSession?.mode==='adb'?(adbSession.serial||''):'';
    const adbSessionId=adbSession?.id||'';
    const lanSession=group.sessions.find(s=>s.mode==='lan');
    try{
      const snapshot=await api('/api/device-link');
      const linked=lanSession?((snapshot.devices||[]).find(d=>d.id===lanSession.serial)||null):null;
      const device=linked?{...linked,adbSerial,adbSessionId}:{id:lanSession?lanSession.serial:('session:'+group.key),name:group.name,model:'',versionName:'',capabilities:[],needsUpdate:true,adbSerial,adbSessionId,serial:adbSerial};
      if(window.openAppUpdate)window.openAppUpdate(device,snapshot);
    }catch(e){toast(e.message,true)}
  });
  const reset=$('reset-demo');
  if(reset){reset.disabled=state.sessions.find(s=>s.id==='demo')?.running;reset.onclick=async()=>{try{await api('/api/demo/reset',{method:'POST',body:'{}'});toast('演示环境已重置');await poll(true)}catch(e){toast(e.message,true)}}}
}
function renderAdapters(){
  $('adapter-grid').innerHTML=state.adapters.map(a=>`<article class="adapter-card"><div class="adapter-card-icon">${icon('puzzle')}</div><span class="tag muted">${a.demo?'可运行演示':a.ready?`YOLO · v${esc(a.revision)}`:'手动模式'}</span><h3>${esc(a.id)}</h3><p>${esc(a.package)}</p><div class="adapter-stats"><span>${a.tasks} 项任务</span><span>${a.selectors} 个识别条件</span></div><div class="device-card-info"><span>${esc(a.timezone)}</span><span>${String(a.reset_hour).padStart(2,'0')}:00 重置</span></div><div class="adapter-card-actions"><button class="button secondary" data-adapter="${esc(a.id)}">查看配置${icon('arrow-up-right')}</button><button type="button" class="icon-button" data-config-delete="adapter" data-adapter-id="${esc(a.id)}" title="${esc(a.delete_reason||'删除配置')}" aria-label="删除适配器 ${esc(a.id)}" ${a.deletable?'':'disabled'}>${icon('trash')}</button></div></article>`).join('');
  $('adapter-grid').querySelectorAll('[data-adapter]').forEach(b=>b.onclick=async()=>{
    try{
      const r=await fetch(`/api/adapters/${encodeURIComponent(b.dataset.adapter)}/source`);
      if(!r.ok)throw new Error('无法读取适配器');
      $('adapter-source').textContent=await r.text();$('adapter-dialog-title').textContent=b.dataset.adapter;
      const adapter=state.adapters.find(a=>a.id===b.dataset.adapter),remove=$('adapter-source-delete');
      remove.dataset.adapterId=adapter.id;remove.disabled=!adapter.deletable;remove.title=adapter.delete_reason||'删除配置';
      $('adapter-dialog').showModal();
    }catch(e){toast(e.message,true)}
  });
}
async function poll(force=false){if(!state.active){renderEmptyDevice();return}if(state.polling&&!force)return;state.polling=true;const key=state.active;try{const detail=await api(`/api/sessions/${encodeURIComponent(key)}`);if(key!==state.active)return;const first=!state.detail;state.detail=detail;renderEmptyDevice();if(first){state.selected=new Set(detail.tasks.filter(t=>t.enabled).map(t=>t.id))}const i=state.sessions.findIndex(s=>s.id===key);if(i>=0)state.sessions[i]=detail;state.errors=0;$('engine-status').textContent='引擎在线 · API 已连接';renderSidebar();renderDetail()}catch(e){state.errors++;$('engine-status').textContent='连接中断 · 正在重试';if(state.errors>2){$('stream-overlay').hidden=false;$('stream-overlay').querySelector('strong').textContent='工作台连接中断';$('stream-overlay').querySelector('span').textContent='正在尝试重新连接本地服务'}if(force)toast(e.message,true)}finally{state.polling=false}}
async function bootstrap(){const data=await api('/api/bootstrap');state.token=data.token;state.sessions=data.sessions;state.adapters=data.adapters;state.model=data.model;renderADBRuntime(data.adb_runtime);let savedActive=null,savedMode=null;try{savedActive=localStorage.getItem('playops.active');savedMode=localStorage.getItem('playops.connectionMode')}catch{}const preferred=state.sessions.find(s=>s.id===savedActive)||state.sessions.find(s=>s.mode===savedMode)||state.sessions.find(s=>s.mode==='demo')||state.sessions[0];state.active=preferred?.id||null;renderEmptyDevice();renderSidebar();setView(location.hash.slice(1)||'dashboard');await poll(true);connectStream();window.dispatchEvent(new Event('playops:ready'))}
function openSettings(){$('settings-dialog').showModal()}
$('settings-open').onclick=openSettings;
document.querySelectorAll('.close-dialog').forEach(b=>b.onclick=()=>b.closest('dialog').close());
async function scanDevices(target='device-scan-results'){const el=$(target);const panel=el.closest('.scan-panel');if(panel)panel.hidden=false;el.textContent='正在准备内置 ADB 并扫描设备…';try{const data=await api('/api/devices');if(target==='connect-scan'){el.textContent=data.error||(data.devices.length?`发现 ${data.devices.length} 台设备。请确认设备状态为 device。`:'暂未发现设备，可通过 Wi-Fi 配对连接、USB 连接或启动模拟器。');$('adb-serials').innerHTML=data.devices.filter(d=>d.state==='device').map(d=>`<option value="${esc(d.serial)}">${esc(d.model)}</option>`).join('');if(data.devices.filter(d=>d.state==='device').length===1)$('connect-form').elements.serial.value=data.devices.find(d=>d.state==='device').serial;return}if(data.error){el.textContent=data.error;return}el.innerHTML=data.devices.length?data.devices.map(d=>`<div class="scan-row"><div><strong>${esc(d.model)}</strong><small>${esc(d.serial)} · ${esc(d.state)}</small></div><div class="scan-row-actions"><button class="text-link device-inline" data-connect="${esc(d.serial)}" ${d.state!=='device'?'disabled':''}>${icon('plus')}添加到工作台</button>${/^(?:\[[^\]]+\]|[0-9.]+):[0-9]+$/.test(d.serial)?`<button class="text-link device-inline" data-wireless-disconnect="${esc(d.serial)}">${icon('x')}断开 Wi-Fi</button>`:''}</div></div>`).join(''):'暂未发现设备。可点击“Wi-Fi 连接”，或连接已开启 USB 调试的手机、启动模拟器。';el.querySelectorAll('[data-connect]').forEach(b=>b.onclick=()=>openConnect(b.dataset.connect))}catch(e){el.textContent=e.message}}
function openConnect(serial='',preset={}){$('connect-error').textContent='';$('connect-adapter').innerHTML='<option value="android_manual">手动操作与 APK 安装</option>'+state.adapters.filter(a=>a.ready&&a.id!=='android_manual'&&(a.platform||'android')==='android').map(a=>`<option value="${esc(a.id)}">${esc(a.id)} · ${esc(a.package)}</option>`).join('');if(!state.adapters.some(a=>a.ready))$('connect-adapter').innerHTML='<option value="">请先在“游戏适配器”导入真实游戏配置</option>';$('connect-dialog').showModal();if(preset.name)$('connect-form').elements.name.value=preset.name;if(preset.account)$('connect-form').elements.account.value=preset.account;scanDevices('connect-scan').then(()=>{if(serial)$('connect-form').elements.serial.value=serial})}
document.querySelectorAll('.connect-trigger').forEach(b=>b.onclick=()=>openConnect());$('refresh-devices').onclick=()=>scanDevices();
$('connect-form').onsubmit=async e=>{e.preventDefault();const f=e.currentTarget,b=f.querySelector('[type=submit]');b.disabled=true;$('connect-error').textContent='';try{const result=await api('/api/sessions',{method:'POST',body:JSON.stringify(Object.fromEntries(new FormData(f)))});state.sessions.push(result);$('connect-dialog').close();await switchSession(result.id);const install=result.client_install;if(install&&install.status==='installed')toast('设备已连接，PLAYOPS Link 客户端已安装');else if(install&&install.status==='error')toast('设备已连接；客户端安装失败：'+String(install.message||'').slice(0,180),true);else toast('设备已连接')}catch(error){$('connect-error').textContent=error.message}finally{b.disabled=false}};
$('refresh-simulators').onclick=scanSimulators;
async function scanSimulators(){const out=$('simulator-results');const panel=out.closest('.scan-panel');if(panel)panel.hidden=false;out.textContent='正在扫描本机模拟器…';try{const data=await api('/api/simulators'),rows=[];if(data.ios.available&&!data.ios_input)rows.push({message:'iOS 触摸控制尚未就绪，需要安装 fb-idb 和 idb_companion。'});if(data.android.available){if(data.android.avds.length)data.android.avds.forEach(avd=>rows.push({platform:'android',identifier:avd,name:avd,state:'Android AVD'}));else rows.push({message:'Android Emulator 已安装，尚未创建 AVD。请在 Android Studio Device Manager 创建虚拟设备。'})}else rows.push({message:data.android.error});if(data.ios.available)data.ios.devices.forEach(d=>rows.push({platform:'ios',identifier:d.udid,name:d.name,state:`${d.runtime||'iOS'} · ${d.state}`}));else rows.push({message:data.ios.error});out.innerHTML=rows.map(d=>d.platform?`<div class="scan-row"><div><strong>${esc(d.name)}</strong><small>${esc(d.platform==='ios'?'iOS Simulator':'Android AVD')} · ${esc(d.state)}</small></div><button class="text-link device-inline" data-simulator="${esc(d.identifier)}" data-platform="${d.platform}">${icon('play')}启动并连接</button></div>`:`<div class="inline-notice">${esc(d.message)}</div>`).join('')||'<div class="inline-notice">未发现可用模拟器。</div>';out.querySelectorAll('[data-simulator]').forEach(b=>b.onclick=()=>openSimulator(b.dataset.platform,b.dataset.simulator,b.closest('.scan-row').querySelector('strong').textContent))}catch(e){out.textContent=e.message}}
function openSimulator(platform,identifier,name){const form=$('simulator-form');form.reset();form.elements.read_only.closest('label').hidden=platform!=='android';form.elements.platform.value=platform;form.elements.identifier.value=identifier;form.elements.name.value=name;$('simulator-error').textContent='';$('simulator-adapter').dataset.platform=platform;$('simulator-adapter').innerHTML=(platform==='android'?'<option value="android_manual">手动操作与 APK 安装</option>':'<option value="">选择已配置的游戏适配器</option>')+state.adapters.filter(a=>a.ready&&a.id!=='android_manual'&&(a.platform||'android')===platform).map(a=>`<option value="${esc(a.id)}">${esc(a.id)} · ${esc(a.package)}</option>`).join('');$('simulator-dialog').showModal()}
$('simulator-form').onsubmit=async e=>{e.preventDefault();const form=e.currentTarget,b=form.querySelector('[type=submit]');b.disabled=true;$('simulator-error').textContent='';try{const result=await api('/api/simulators',{method:'POST',signal:AbortSignal.timeout(180000),body:JSON.stringify({...Object.fromEntries(new FormData(form)),read_only:form.elements.read_only.checked})});state.sessions.push(result);$('simulator-dialog').close();await switchSession(result.id);const install=result.client_install;if(install&&install.status==='installed')toast('模拟器已启动并连接，PLAYOPS Link 客户端已安装');else if(install&&install.status==='error')toast('模拟器已启动；客户端安装失败：'+String(install.message||'').slice(0,180),true);else toast('模拟器已启动并连接')}catch(error){$('simulator-error').textContent=error.message}finally{b.disabled=false}};
const simulatorScreen=$('live-frame').parentElement;let screenStart=null;function screenPoint(event){
  const video=$('live-video'),isVideo=video&&!video.hidden,surface=isVideo?video:$('live-frame');
  const width=surface.naturalWidth||surface.width,height=surface.naturalHeight||surface.height;
  const dw=isVideo?Number(video.dataset.nativeWidth):state.detail?.stream.width||width;
  const dh=isVideo?Number(video.dataset.nativeHeight):state.detail?.stream.height||height;
  return deviceDisplayPoint(event,surface.getBoundingClientRect(),width,height,dw,dh);
}
$('live-frame').addEventListener('load',()=>{if($('live-video').hidden)applyDeviceDisplay($('live-frame').naturalWidth,$('live-frame').naturalHeight)});
new ResizeObserver(()=>{const p=$('live-frame').parentElement;applyDeviceDisplay(Number(p.dataset.displayWidth),Number(p.dataset.displayHeight))}).observe($('monitor-stage'));

simulatorScreen.addEventListener('pointerdown',e=>{if(!['adb','android-emulator','ios-simulator'].includes(state.detail?.mode)||e.button!==0)return;if(state.detail.running||state.detail.planning)return;screenStart=screenPoint(e);if(screenStart)screenStart.displaySize=`${$('live-frame').parentElement.dataset.displayWidth}/${$('live-frame').parentElement.dataset.displayHeight}`;simulatorScreen.setPointerCapture(e.pointerId)});simulatorScreen.addEventListener('pointerup',async e=>{if(!screenStart)return;const a=screenStart,b=screenPoint(e);screenStart=null;if(!b||a.displaySize!==`${$('live-frame').parentElement.dataset.displayWidth}/${$('live-frame').parentElement.dataset.displayHeight}`)return;const swipe=Math.hypot(b.x-a.x,b.y-a.y)>18;try{await api(`/api/sessions/${encodeURIComponent(state.active)}/input`,{method:'POST',body:JSON.stringify({action:swipe?'swipe':'tap',x:a.x,y:a.y,...(swipe?{x2:b.x,y2:b.y}:{})})})}catch(error){toast(error.message,true)}});
simulatorScreen.addEventListener('pointercancel',()=>screenStart=null);
simulatorScreen.addEventListener('dragstart',e=>e.preventDefault());
window.addEventListener('playops:state',()=>{
  const d=state.detail,managed=['android-emulator','ios-simulator'].includes(d?.mode);
  $('simulator-controls').hidden=!managed;
  $('stream-transport').textContent=d?.mode==='android-emulator'?'Emulator gRPC · JPEG':d?.mode==='ios-simulator'?'Simulator · JPEG':'JPEG 实时回传';
  if(managed){$('simulator-back').hidden=d.mode==='ios-simulator';$('simulator-controls').querySelectorAll('button,input').forEach(el=>el.disabled=d.running||d.planning||d.installing||['off','starting','stopping'].includes(d.power_state))}
});
async function simulatorAction(action,path){await api(`/api/sessions/${encodeURIComponent(state.active)}/simulator-action`,{method:'POST',signal:AbortSignal.timeout(150000),body:JSON.stringify({action,path})})}
$('simulator-launch').onclick=async()=>{try{await simulatorAction('launch');toast('游戏启动请求已提交')}catch(e){toast(e.message,true)}};
$('simulator-back').onclick=async()=>{try{await simulatorAction('back')}catch(e){toast(e.message,true)}};
$('simulator-install').onsubmit=async e=>{e.preventDefault();const b=e.currentTarget.querySelector('button');b.disabled=true;try{await simulatorAction('install',$('simulator-package-path').value);toast('应用安装完成')}catch(error){toast(error.message,true)}finally{b.disabled=false}};
$('simulator-close').onclick=async()=>{const key=state.active;try{await api(`/api/simulators/${encodeURIComponent(key)}`,{method:'DELETE'});state.sessions=state.sessions.filter(s=>s.id!==key);await switchSession(state.sessions[0]?.id||null);toast('模拟器会话已关闭')}catch(e){toast(e.message,true)}};
function renderADBRuntime(runtime){if(!runtime)return;const host={darwin:'macOS',windows:'Windows',linux:'Linux'}[runtime.host]||'当前系统';$('adb-runtime-status').textContent=runtime.status==='ready'?`内置 ADB ${runtime.version} · ${host} / ${runtime.architecture} · 已就绪`:runtime.status==='error'?(runtime.error||'内置组件初始化失败'):runtime.status==='preparing'?'正在校验并解压内置 ADB，完成后即可扫描设备。':'内置 ADB 将自动初始化';}
$('adb-runtime-retry').onclick=async()=>{const b=$('adb-runtime-retry');b.disabled=true;try{renderADBRuntime(await api('/api/adb-runtime/prepare',{method:'POST',body:'{}'}));toast('已重新检查内置组件')}catch(e){toast(e.message,true)}finally{b.disabled=false}};
setInterval(async()=>{if(state.token&&$('settings-dialog').open){try{renderADBRuntime(await api('/api/adb-runtime'))}catch{}}},1500);
$('select-all').onclick=()=>{if(!state.detail)return;const tasks=state.detail.tasks.filter(t=>t.enabled);state.selected=state.selected.size===tasks.length?new Set():new Set(tasks.map(t=>t.id));renderTasks()};
$('run-button').onclick=async()=>{state.pendingAction=true;renderTasks();try{await api(`/api/sessions/${state.active}/run`,{method:'POST',body:JSON.stringify({tasks:[...state.selected],scheduled:$('schedule-toggle').checked})});toast('任务已启动，正在执行');await poll(true)}catch(e){toast(e.message,true)}finally{state.pendingAction=false;renderTasks()}};
$('stop-button').onclick=async()=>{const b=$('stop-button');b.disabled=true;try{await api(`/api/sessions/${state.active}/stop`,{method:'POST',body:'{}'});toast('已请求停止，正在结束当前操作验证');await poll(true)}catch(e){toast(e.message,true)}finally{b.disabled=false}};
function renderAdapterControls(){
 const d=state.detail;if(!d)return;
 const busy=d.running||d.planning||d.installing;
 $('planner-adapter-controls').hidden=d.mode==='demo';
 const platform=d.mode==='ios-simulator'?'ios':'android';
 const options=state.adapters.filter(a=>a.ready&&(a.platform||'android')===platform).map(a=>`<option value="${esc(a.id)}">${esc(a.id)} · ${a.tasks} 项任务</option>`).join('');
 const select=$('planner-adapter');
 if(select.dataset.session!==state.active||select.dataset.adapter!==d.adapter_id||select.innerHTML!==options){select.innerHTML=options;select.value=d.adapter_id;select.dataset.session=state.active;select.dataset.adapter=d.adapter_id}
 select.disabled=busy;$('planner-adapter-apply').disabled=busy;
}
window.addEventListener('playops:state',renderAdapterControls);
$('planner-adapter-apply').onclick=async()=>{
 const key=state.active,id=$('planner-adapter').value;if(!id)return;
 $('planner-adapter-apply').disabled=true;
 try{await api(`/api/sessions/${encodeURIComponent(key)}/adapter`,{method:'PUT',body:JSON.stringify({adapter_id:id})});state.selected.clear();state.detail=null;await poll(true);toast('当前设备游戏适配器已更新')}
 catch(error){toast(error.message,true)}finally{renderAdapterControls()}
};
const hudState={open:false,tab:'tasks'};
function showHudTab(tab){
 if(!['tasks','events','history'].includes(tab))tab='tasks';
 hudState.tab=tab;
 document.querySelectorAll('[data-hud-tab]').forEach(b=>{const active=b.dataset.hudTab===tab;b.classList.toggle('active',active);b.setAttribute('aria-selected',String(active))});
 document.querySelectorAll('[data-hud-pane]').forEach(pane=>{pane.hidden=pane.dataset.hudPane!==tab});
}
function setHud(open,tab){
 hudState.open=Boolean(open);
 const hud=$('task-hud');hud.dataset.open=String(hudState.open);
 $('hud-toggle').setAttribute('aria-expanded',String(hudState.open));
 $('hud-body').hidden=!hudState.open;
 try{localStorage.setItem('playops.hud',hudState.open?'open':'closed')}catch{}
 if(tab)showHudTab(tab);
}
function openTaskHud(tab='tasks'){setHud(true,tab)}
$('hud-toggle').onclick=()=>setHud(!hudState.open);
document.querySelectorAll('[data-hud-tab]').forEach(b=>b.onclick=()=>showHudTab(b.dataset.hudTab));
document.querySelectorAll('[data-hud-link]').forEach(b=>b.onclick=()=>{setHud(true);showHudTab(b.dataset.hudLink)});
$('execution-alert').onclick=()=>{setHud(true);showHudTab('history')};
window.playopsApplyPlan=ids=>{
 if(!Array.isArray(ids)||!state.detail)return;
 const known=new Set(state.detail.tasks.map(t=>t.id));
 const next=ids.filter(id=>known.has(id));
 state.selected=new Set(next);renderTasks();openTaskHud('tasks');
 toast(`已应用助手建议：${next.length} 项任务`);
};
try{hudState.open=localStorage.getItem('playops.hud')==='open'}catch{}
setHud(hudState.open);
$('fullscreen-button').onclick=async()=>{try{if(document.fullscreenElement)await document.exitFullscreen();else await $('monitor-stage').requestFullscreen()}catch(e){toast('当前浏览器不支持全屏查看',true)}};
$('screenshot-button').onclick=async()=>{try{const r=await fetch(`/api/sessions/${state.active}/frame.jpg`);if(!r.ok)throw new Error('当前没有可用画面');const a=document.createElement('a');a.href=URL.createObjectURL(await r.blob());a.download=`playops-${state.active}-${Date.now()}.jpg`;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000);toast('画面截图已保存')}catch(e){toast(e.message,true)}};
$('export-history').onclick=()=>{const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify({session:state.active,runs:state.detail?.runs||[],events:state.detail?.events||[]},null,2)],{type:'application/json'}));a.download='playops-history.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000)};
function openRecover(run){state.recovery=run;$('recover-description').textContent=`${nameOf(run.task)} · ${run.window}。请在设备中检查原操作结果，再选择处理方式。`;$('recover-error').textContent='';$('recover-form').reset();if(run.status!=='attention')$('recover-form').elements.outcome.value='complete';$('recover-dialog').showModal()}
$('recover-form').onsubmit=async e=>{e.preventDefault();const data=Object.fromEntries(new FormData(e.currentTarget));if(data.outcome!=='retry'&&!data.note.trim()){$('recover-error').textContent='请填写人工检查结果';return}const b=e.currentTarget.querySelector('[type=submit]');b.disabled=true;try{await api(`/api/sessions/${state.active}/recover`,{method:'POST',body:JSON.stringify({...data,task:state.recovery.task,window:state.recovery.window})});$('recover-dialog').close();toast('处理结果已保存');await poll(true)}catch(error){$('recover-error').textContent=error.message}finally{b.disabled=false}};
function clockTick(){$('wall-clock').textContent=new Date().toLocaleTimeString('zh-CN',{hour12:false})}clockTick();setInterval(clockTick,1000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&state.token){poll();if(state.view==='dashboard')connectStream()}});
bootstrap().catch(e=>{toast('工作台连接失败：'+e.message,true);$('engine-status').textContent='连接失败，请刷新页面'});setInterval(()=>{if(state.token&&!document.hidden)poll()},1100);

document.addEventListener('keydown',e=>{if((e.metaKey||e.ctrlKey)&&/^[1-5]$/.test(e.key)){e.preventDefault();location.hash=['dashboard','tasks','adapters','plugins','knowledge'][+e.key-1]}});

function renderEmptyDevice(){const empty=!state.active;document.body.classList.toggle('no-device',empty);$('empty-device-state').hidden=!empty;if(empty){state.detail=null;state.selected.clear();state.streamKey=null;clearTimeout(connectStream.retry);$('live-frame').onerror=null;$('live-frame').removeAttribute('src');$('tasks-table').innerHTML='';renderSidebar();renderDevices();window.dispatchEvent(new Event('playops:state'))}}
$('empty-device-add').onclick=openDeviceCenter;
