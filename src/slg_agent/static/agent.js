(() => {
  let profiles=[],resolving=null,lastSession=null,busy=false,agentsRequest=null;
  let knowledgeGame='',knowledgeAgent='',knowledgeQuery='',knowledgeRequest=null,knowledgeKey='';
  let agentModel={},pluginCatalog=[],detectorStatus=null,detectorBusy=false,detectorPromise=null,chatAid='',chatLoading=false,chatMessages=[],chatStats=null,chatProfile=null,chatLatestRun=null,chatLatestDeviceRun=null,conversationVersion=0;
  const memoryCategories={device:'机型',troubleshooting:'故障排除',operation_guide:'操作指南',walkthrough:'攻略',captcha:'反作弊验证码'};
  const statuses={running:'运行中',paused:'已暂停',completed:'已完成',stopped:'已停止',failed:'失败',attention:'待核实',interrupted:'已中断',approved:'已入库'};
  const runStatus={running:'运行中',paused:'已暂停',completed:'已完成',stopped:'已停止',failed:'失败',attention:'待核实',interrupted:'已中断'};
  const outcomes={observation:'仅观察',screen_changed:'画面发生变化',no_visible_change:'画面未明显变化',stale_screen:'画面已变化，本步未执行',pending:'待确认',uncertain:'结果未确认',confirmed:'人工确认已执行',not_applied:'人工确认未执行',skill_result:'任务规划完成',skill_failed:'任务规划未完成',waiting_input:'等待你的输入',answered:'已回答',question_expired:'提问已超时',decision_error:'决策无效，已重新观察',waiting_timer:'定时等待中',timer_elapsed:'定时等待结束',timer_cancelled:'定时等待已取消',timer_superseded:'追加指令已中断等待',question_superseded:'问题已由后续指令替代',watchdog_intervention:'watchdog 已介入',harness_inspection:'停滞检查完成',text_entered:'输入内容已核实填写'};
  const risks={navigation:'界面导航',reward:'领取奖励',alliance_help:'联盟帮助',construction:'建造',training:'训练',gather:'采集',combat:'战斗'};
  const actions={tap:'TAP',swipe:'SWIPE',back:'BACK',home:'HOME',wait:'WAIT',skill:'SKILL',input_text:'INPUT'};
  const suggestions=['先观察当前主界面，记下可复用的入口与按钮','帮我领取今日奖励并检查建造队列'];
  const $=id=>document.getElementById(id);
  document.querySelectorAll('[data-agent-dialog]').forEach(button=>{
    button.onclick=()=>$(button.dataset.agentDialog).showModal();
  });
  document.querySelectorAll('[data-close-agent-dialog]').forEach(link=>{
    link.addEventListener('click',()=>link.closest('dialog').close());
  });
  ['agent-minutes','agent-actions','agent-calls'].forEach(id=>{
    $(id).addEventListener('invalid',event=>{
      event.preventDefault();
      if(!$('agent-budget-dialog').open)$('agent-budget-dialog').showModal();
      $(id).focus();
    });
  });
  const clock=t=>new Date(t*1000).toLocaleTimeString('zh-CN',{hour12:false});
  const dayClock=t=>new Date(t*1000).toLocaleString('zh-CN',{hour12:false,month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'});
  const shorten=(text,limit)=>{const value=String(text??'').trim();return value.length>limit?value.slice(0,limit)+'…':value};
  function outcomeText(outcome,note=''){
    if(outcome==='reward_verified')return '领奖已核实';
    if(note.startsWith('自动核实')){
      if(outcome==='confirmed')return '自动核实已执行';
      if(outcome==='not_applied')return '自动核实未执行';
    }
    return outcomes[outcome]||outcome||'';
  }
  function memoryFor(d){
    if(!d)return null;
    const platform=d.mode==='demo'?'demo':'android';
    const list=profiles.filter(p=>p.account===d.account&&(p.platform||'android')===platform);
    if(!list.length)return null;
    if(platform==='demo')return list.sort((a,b)=>(b.latest_run?.started||0)-(a.latest_run?.started||0))[0];
    const packageName=d.detected_game?.package;
    return list.find(p=>packageName&&p.package===packageName)||list.find(p=>p.session_id===d.id)||null;
  }
  function syncChatAgent(d,agent){
    const previous=memoryFor(d);
    const next=agent?.id||previous?.id||'';
    if(next===chatAid)return;
    chatAid=next;chatMessages=[];
    chatStats=previous?.stats||null;chatProfile=previous||null;chatLatestRun=previous?.latest_run||null;chatLatestDeviceRun=null;
    loadConversation(true);
  }
  function selectedPlugins(){
    return [...document.querySelectorAll('[name="agent-plugin"]:checked')].map(x=>x.value);
  }
  function renderPlugins(){
    const list=$('agent-plugin-list');if(!list)return;
    if(!pluginCatalog.length){list.innerHTML='<span class="tiny-label">插件目录加载中…</span>';return}
    const current=new Set([...list.querySelectorAll('[name="agent-plugin"]:checked')].map(x=>x.value));
    const initial=!list.dataset.built;
    const catalogKey=JSON.stringify(pluginCatalog);
    const rebuilt=initial||list.dataset.catalog!==catalogKey;
    if(rebuilt){
      list.innerHTML=pluginCatalog.map(p=>`<label class="plugin-chip"><span class="plugin-copy"><strong class="plugin-name" id="agent-plugin-name-${esc(p.id)}">${esc(p.name)}</strong><small class="plugin-description" id="agent-plugin-description-${esc(p.id)}">${esc(p.description||'')}</small></span><input type="checkbox" name="agent-plugin" value="${esc(p.id)}" aria-labelledby="agent-plugin-name-${esc(p.id)}" aria-describedby="agent-plugin-description-${esc(p.id)}" ${(initial?p.enabled:current.has(p.id))?'checked':''}></label>`).join('');
      list.dataset.built='1';list.dataset.catalog=catalogKey;
    }
    const disabled=Boolean(state.detail&&(state.detail.running||state.detail.planning||state.detail.installing));
    list.querySelectorAll('input').forEach(input=>{
      input.disabled=disabled||(input.value==='region_detect'&&detectorBusy);
      const chip=input.closest('.plugin-chip');if(chip)chip.classList.toggle('on',input.checked);
      if(!rebuilt)return;
      input.addEventListener('change',async()=>{
        if(input.value==='region_detect'&&input.checked){
          input.checked=false;if(chip)chip.classList.remove('on');
          if(!await ensureDetectorReady())return;
          const current=$('agent-plugin-list').querySelector('[value="region_detect"]');
          if(current){current.checked=true;current.closest('.plugin-chip')?.classList.add('on')}
        }else if(chip)chip.classList.toggle('on',input.checked);
      });
    });
  }
  async function loadPluginCatalog(){
    if(pluginCatalog.length)return;
    try{pluginCatalog=(await api('/api/agent-plugins')).plugins||[];renderPlugins()}catch{}
  }
  function renderAgent(){
    const d=state.detail;if(!d)return;
    renderPlugins();
    const demo=d.mode==='demo',supported=['demo','adb','android-emulator','lan'].includes(d.mode)&&!['off','starting','stopping'].includes(d.power_state),running=d.running&&d.execution_mode==='agent',a=d.agent;
    if(lastSession!==state.active){const switching=lastSession!==null;lastSession=state.active;if(switching){$('agent-goal').value='';clearScreenshotDraft()}loadAgents().catch(()=>{})}
    syncChatAgent(d,a);
    const mode=$('agent-mode');
    if(mode){
      if(running)mode.value=a?.settings?.mode||'task';
      mode.disabled=busy||d.running||d.planning||d.installing;
      $('agent-goal').required=running?!screenshotDraft():mode.value!=='explore';
    }
    window.PlayOpsAgentProgress?.setContext(chatAid,a,Boolean(agentModel.roles));
    $('agent-start').disabled=busy||d.planning||d.installing||!supported||(d.running&&!running);
    $('agent-start').textContent=running?'追加指令':'开始';
    const screenshotPicker=$('agent-screenshot-pick');
    screenshotPicker.disabled=busy||demo||!supported||d.planning||d.installing||(d.running&&!running)||!agentModel.user_screenshots_supported;
    screenshotPicker.title=demo?'演示模式无需模型':agentModel.user_screenshots_supported?'上传截图':'后端重新加载后可上传截图';
    $('agent-dryrun').disabled=busy||d.running||d.planning||d.installing||!supported;
    $('agent-resume').disabled=busy||d.running||d.planning||d.installing||!supported||!chatLatestDeviceRun||chatLatestDeviceRun.status==='completed';
    $('agent-clear-history').disabled=busy||d.running||d.planning||d.installing||!chatAid||!chatLatestRun;
    $('agent-pause').hidden=!running;
    $('agent-goal').disabled=false;
    $('agent-goal').placeholder=running?'可补充当前目标，消息将在当前步骤完成后按顺序处理':mode?.value==='explore'?'可填写探索方向，留空则持续探索当前游戏，直到你暂停':'例如：领取今日奖励，再检查建造队列';
    $('agent-identify').disabled=busy||demo||!supported||d.running||d.planning||d.installing;
    $('agent-skill-plan').disabled=busy||d.running||d.planning||d.installing||!supported;
    const identified=d.detected_game;
    const memoryProfile=chatProfile||memoryFor(d);
    $('agent-detected-game').textContent=demo?'目标游戏：IRONHAVEN 演示 · 演示模式无需模型'
      :identified?`目标游戏：${identified.game_name} · ${identified.package}${identified.reason?' · '+identified.reason:''}`
      :memoryProfile?.game_name?`目标游戏：${memoryProfile.game_name}（后续对话沿用此游戏）`
      :'目标游戏：启动时根据画面与已安装应用自动识别，无需填写包名。';
    const profile=memoryProfile;
    $('agent-identity').textContent=`${profile?.game_name||a?.game_name||(demo?'IRONHAVEN 演示':identified?.game_name||'待识别游戏')} · 账号 ${profile?.account||d.account}`;
    $('agent-model-state').textContent=demo?'演示模式':(agentModel?.name||state.model?.name)?`主模型 · ${agentModel?.name||state.model.name}`:'未配置主模型';
    $('agent-model-open').title='统一模型配置：'+$('agent-model-state').textContent;
    const stats=chatStats||profile?.stats||{};
    $('mem-steps').textContent=stats.steps??0;
    $('mem-docs').textContent=stats.documents??0;
    $('mem-runs').textContent=stats.runs??0;
    $('mem-note').textContent=chatAid?'按游戏与账号保存经验':'开始对话后记录经验';
    let notice;
    if(busy)notice='游戏助手正在准备…';
    else if(pendingQuestion())notice='等待你的回答 · 设备操作已暂停';
    else if(a){const pieces=[statuses[a.status]||a.status];if(a.phase&&a.phase!==pieces[0])pieces.push(a.phase);pieces.push(`${a.actions||0} 动作`,`${a.model_calls||0} 决策`);if(a.error)pieces.push(a.error);if(a.knowledge_warning)pieces.push(a.knowledge_warning);notice=pieces.join(' · ')}
    else if(['off','starting','stopping'].includes(d.power_state))notice='请先在“添加设备”的模拟器卡片底部开机';
    else if(!supported)notice='此设备类型尚未接入游戏助手';
    else if(chatLatestRun)notice=`${runStatus[chatLatestRun.status]||chatLatestRun.status}${chatLatestRun.reason?' · '+chatLatestRun.reason:''}`;
    else notice=demo?'演示环境可直接体验游戏助手；填写目标后开始':'尚未开始；告诉助手你想做什么';
    $('agent-status').textContent=notice;$('agent-status').title=notice;
    renderChat();
  }
  function emptyChat(){
    const intro=chatAid
      ?'这位助手已经记住这个游戏与账号的经验。告诉它新的目标，它会先参考之前的操作和已确认知识。'
      :'当前设备还没有助手经验。告诉助手你想做什么，第一次对话会按「游戏 + 账号」记录经验，并在之后持续复用。';
    const chips=suggestions.map(text=>`<button type="button" data-goal="${esc(text)}">${esc(text)}</button>`).join('')+'<button type="button" data-plan-tasks>规划今日任务</button>';
    return `<div class="chat-empty"><span class="chat-empty-icon">${icon('sparkles')}</span><strong>游戏助手，随时待命</strong><p>${esc(intro)}</p><div class="chat-suggestions">${chips}</div></div>`;
  }
  function userMessage(m){
    return `<div class="msg user"><div class="msg-body"><span class="msg-who">指挥官 · <time>${clock(m.at)}</time></span><p>${esc(m.goal)}</p>${userScreenshotMarkup(m,'run',m.run_id)}<span class="msg-sub">${m.parent_id?'接续上次运行':'新运行'} · ${m.steps?m.steps+' 条记录':'等待第一步'}</span></div></div>`;
  }
  function resumeMessage(m){
    return `<div class="msg-note"><span class="note-dot"></span>继续未完成目标，已恢复上次进度 · ${dayClock(m.at)}</div>`;
  }
  function followupMessage(m){
    return `<div class="msg user"><div class="msg-body"><span class="msg-who">追加指令 · <time>${clock(m.at)}</time></span>${m.content?`<p>${esc(m.content)}</p>`:''}${userScreenshotMarkup(m,'message',m.message_id)}<span class="msg-sub">${m.status==='pending'?'排队中，将在当前步骤后处理':'已交给当前目标处理'}</span></div></div>`;
  }
  function userScreenshotMarkup(message,kind,id){
    if(!message.has_screenshot||!chatAid||!id)return '';
    const url=`/api/agents/${encodeURIComponent(chatAid)}/user-screenshots/${kind}/${encodeURIComponent(id)}`;
    return `<button type="button" class="msg-evidence-thumb" data-chat-evidence="${esc(url)}" data-evidence-label="用户截图" aria-haspopup="dialog"><img loading="lazy" decoding="async" src="${esc(url)}" alt=""><span>用户截图</span></button>`;
  }
  function subtaskMessage(m){
    return `<div class="msg-note"><span class="note-dot"></span>子任务：${esc(shorten(m.goal,100))} · ${dayClock(m.at)}</div>`;
  }
  function questionField(m,field,answer,disabled){
    const id=`q-${m.step_id}-${field.id}`,required=field.required?' *':'';
    if(field.type==='text'){
      const value=answer===undefined||answer===null?'':String(answer);
      const sms=field.input_kind==='sms_code';
      const identity=['real_name','identity_number'].includes(field.input_kind);
      return `<label class="q-field" for="${id}"><span>${esc(field.label)}${required}</span><input id="${id}" type="${field.input_kind==='phone'?'tel':field.input_kind==='identity_number'&&!disabled?'password':'text'}" ${sms?'inputmode="numeric" autocomplete="one-time-code" pattern="[0-9]{4,8}"':''} ${identity?'autocomplete="off" autocorrect="off" autocapitalize="off" spellcheck="false"':''} name="${esc(field.id)}" maxlength="${field.max_length||120}" placeholder="${esc(field.placeholder||'')}" value="${disabled?esc(sms||identity?'已提供':value):''}" ${disabled?'disabled':''}></label>`;
    }
    if(field.type==='select'){
      return `<label class="q-field" for="${id}"><span>${esc(field.label)}${required}</span><select id="${id}" name="${esc(field.id)}" ${disabled?'disabled':''}><option value="">请选择</option>${(field.options||[]).map(option=>`<option value="${esc(option.value)}" ${String(answer)===option.value?'selected':''}>${esc(option.label)}</option>`).join('')}</select></label>`;
    }
    if(field.options&&field.options.length){
      const chosen=Array.isArray(answer)?answer:[];
      return `<fieldset class="q-options"><legend>${esc(field.label)}${required}</legend>${field.options.map(option=>`<label class="q-check"><input type="checkbox" name="${esc(field.id)}" value="${esc(option.value)}" ${chosen.includes(option.value)?'checked':''} ${disabled?'disabled':''}><span>${esc(option.label)}</span></label>`).join('')}</fieldset>`;
    }
    return `<label class="q-check">${''}<input type="checkbox" name="${esc(field.id)}" ${answer===true?'checked':''} ${disabled?'disabled':''}><span>${esc(field.label)}${required}</span></label>`;
  }
  function questionMessage(m,running){
    const a=m.action||{},fields=a.fields||[],answers=a.answer||{};
    const done=m.outcome==='answered',expired=m.outcome==='question_expired',superseded=m.outcome==='question_superseded';
    const inputs=fields.map(field=>questionField(m,field,answers[field.id],done)).join('');
    const form=m.outcome==='question_superseded'?'<p class="q-expired">该问题已由后续指令替代。</p>':done?`<div class="q-answers">${fields.map(field=>{
      const value=answers[field.id];
      let shown=value;
      if(field.type==='select')shown=(field.options||[]).find(option=>option.value===value)?.label||value;
      else if(field.type==='checkbox'&&field.options&&field.options.length)shown=(value||[]).map(item=>(field.options.find(option=>option.value===item)||{}).label||item).join('、');
      else if(field.type==='checkbox')shown=value?'是':'否';
      else if(['sms_code','real_name','identity_number'].includes(field.input_kind))shown='已提供';
      return `<div class="q-answer-row"><span>${esc(field.label)}</span><span>${esc(shown??'')}</span></div>`;
    }).join('')}${m.note?`<p class="q-summary">${esc(shorten(m.note,180))}</p>`:''}</div>`
      :`<form class="q-form" data-question="${m.step_id}"><div class="q-waiting"><span class="typing-dot"></span>${running?'助手会等待你的回答':'提问已保留，提交后会记录为经验'}</div>${inputs}<div class="q-actions"><button type="submit" class="button primary">提交回答</button></div>${expired?'<p class="q-expired">提问已超时，提交仍会记录到经验；助手下次开始时会使用它。</p>':''}</form>`;
    return `<div class="msg agent question-msg"><span class="msg-avatar">AI</span><div class="msg-body"><div class="msg-meta"><span class="msg-screen">需要你的输入</span><span class="msg-step">#${m.step_id}</span><span class="msg-time">${clock(m.at)}</span></div><div class="question-card"><div class="question-head"><span class="question-badge">${superseded?'已取消':done?'已回答':expired?'已超时':'需要你决定'}</span><strong>${esc(a.prompt||m.observation||'')}</strong></div>${form}</div>${stepCallDetails(a)}</div></div>`;
  }
  function chatEvidenceButton(step,kind,label,thumbnail=true){
    if(!chatAid||!Number.isSafeInteger(step)||step<1)return '';
    const url=`/api/agents/${encodeURIComponent(chatAid)}/evidence/${step}/${kind}`;
    return `<button type="button" class="${thumbnail?'msg-evidence-thumb':'text-link'}" data-chat-evidence="${esc(url)}" data-evidence-label="${esc(label)}" aria-haspopup="dialog">${thumbnail?`<img loading="lazy" decoding="async" src="${esc(url)}" alt="">`:''}<span>${esc(label)}</span></button>`;
  }
  function stepCallDetails(action){
    const name=action.skill||(action.type==='question'?(action.scope_risk?'授权表单':'ask_user'):action.type);
    if(!name)return '';
    const fields=['box','path','duration_ms','acceleration','risk','confidence','seconds','goal','source_step','field_id','scope_risk','prompt','fields',
      'operation','query','node_id','name','note','root'];
    const args=Object.fromEntries(fields.filter(key=>action[key]!==undefined).map(key=>[key,action[key]]));
    const method=['tap','swipe','back','home','input_text'].includes(name)?`device.${name}`:name;
    return `<details class="step-call" data-stream-detail="step-call"><summary>调用详情 <code>${esc(method)}</code></summary>${formatModelValue(args)}</details>`;
  }
  function stepMessage(m,running){
    const a=m.action||{},type=actions[a.type]||'OBSERVE',confidence=typeof a.confidence==='number'?Math.round(a.confidence*100)+'%':'';
    if(a.type==='question')return questionMessage(m,running&&(m.run_id===chatLatestRun?.id||(m.actor==='subagent'&&m.active)));
    if(a.skill==='menu_tree'){
      const operations={search:'查询节点与路径',add:'新增节点',update:'修改节点'};
      return `<div class="msg agent"><span class="msg-avatar">AI</span><div class="msg-body"><div class="msg-meta"><span class="msg-screen">游戏菜单树</span><span class="msg-time">${clock(m.at)}</span></div><p>${esc(m.note||operations[a.operation]||'菜单树调用')}</p>${stepCallDetails(a)}</div></div>`;
    }
    if(a.skill==='delegate_subtask'){
      const result=a.result||{},labels={completed:'已完成（验收通过）',failed:'失败',attention:'待核实',waiting_user:'等待用户处理',interrupted:'已中断并交回主 Agent',cancelled:'已取消'};
      const proof=(m.has_after_evidence??m.has_evidence)?chatEvidenceButton(m.step_id,'after','查看验收截图'):'';
      const sources=(result.evidence_ids||[]).slice(-3).map(id=>chatEvidenceButton(id,'after',`子任务证据 #${id}`,false)).join('');
      return `<div class="msg agent"><span class="msg-avatar">AI</span><div class="msg-body"><div class="msg-meta"><span class="msg-screen">子任务代理</span><span class="msg-step">#${m.step_id}</span></div><p>${esc(result.goal||m.observation)}</p><div class="msg-action"><span class="action-type">SUBAGENT</span><strong>${esc(labels[result.status]||result.status||'已返回')}</strong></div><p class="msg-reason">${esc(result.summary||m.note||'')}</p><small>${result.usage?.actions||0} 次设备动作 · ${result.usage?.model_calls||0} 次模型调用</small><div class="knowledge-meta">${proof}${sources}</div>${stepCallDetails(a)}</div></div>`;
    }
    if(a.type==='timer')return `<div class="msg agent"><span class="msg-avatar">AI</span><div class="msg-body"><div class="msg-meta"><span class="msg-screen">定时等待</span><span class="msg-time">${clock(m.at)}</span></div><p>${esc(a.label||m.observation)}</p><p class="msg-reason">等待 ${esc(a.seconds)} 秒 · ${esc(outcomes[m.outcome]||m.outcome)}</p>${stepCallDetails(a)}</div></div>`;
    if(m.outcome==='decision_error')return `<div class="msg agent warning-msg"><span class="msg-avatar">AI</span><div class="msg-body"><div class="msg-meta"><span class="msg-screen">${esc(m.screen||'重新观察')}</span><span class="msg-step">#${m.step_id}</span><span class="msg-time">${clock(m.at)}</span></div><div class="msg-warning"><span class="warning-badge">重试</span><p>${esc(m.note||m.observation||'模型动作无效，已重新观察。')}</p><small>这一步不会执行，助手已带着原因重新观察。</small></div></div></div>`;
    if(a.type==='skill'||m.outcome==='skill_failed'){
      const plan=Array.isArray(a.tasks)?a.tasks:[];
      const failed=m.outcome==='skill_failed';
      return `<div class="msg agent"><span class="msg-avatar">AI</span><div class="msg-body"><div class="msg-meta"><span class="msg-screen">任务规划</span><span class="msg-step">#${m.step_id}</span><span class="msg-time">${clock(m.at)}</span></div><p class="msg-observation">目标：${esc(shorten(a.goal||m.observation||'',140))}</p><div class="msg-action"><span class="action-type">SKILL</span><strong>${failed?'任务规划未完成':'任务规划'}</strong><span class="risk-tag">助手技能</span></div>${m.note?`<p class="msg-reason">${esc(shorten(m.note,200))}</p>`:''}<div class="msg-plan"><div class="msg-plan-head"><b>${plan.length} 项任务</b><span>只做选择，不发送设备操作</span></div>${plan.length?`<div class="msg-plan-list">${plan.map(task=>`<div class="msg-plan-item">${esc(task.id)}<span>${esc(shorten(task.description||'',42))}</span></div>`).join('')}</div>`:''}<div class="msg-plan-actions">${plan.length?`<button type="button" class="text-link" data-apply-plan="${esc(JSON.stringify(plan.map(task=>task.id)))}">应用到任务面板</button>`:''}<button type="button" class="text-link" data-plan-tasks>重新规划</button></div></div>${stepCallDetails(a)}</div></div>`;
    }
    const outcomeClass=['pending','uncertain'].includes(m.outcome)?'pending':['screen_changed','reward_verified'].includes(m.outcome)?'changed':['failed','stale_screen'].includes(m.outcome)?'failed':'';
    const retrieved=(m.retrieved||[]).length
      ?`<div class="msg-memory-line"><span class="mem-label">经验命中</span>${m.retrieved.slice(0,2).map(k=>`<span class="k-chip" title="${esc(k.title)}">${esc(shorten(k.title,26))}</span>`).join('')}</div>`:'';
    const proposals=(m.proposals||[]).length
      ?`<div class="msg-memory-line"><span class="mem-label">新知识</span>${m.proposals.slice(0,2).map(p=>`<span class="k-chip ${esc(p.status)}" title="${esc(p.title)}">${esc(shorten(p.title,24))} · ${esc(statuses[p.status]||p.status)}</span>`).join('')}</div>`:'';
    const before=m.has_before_evidence??m.has_evidence,after=m.has_after_evidence??m.has_evidence;
    const images=[
      (before&&(a.type||!after))?chatEvidenceButton(m.step_id,'before',a.type?'动作前':'观察截图'):'',
      m.has_action_evidence?chatEvidenceButton(m.step_id,'before-action','动作位置'):'',
      after?chatEvidenceButton(m.step_id,'after',a.type?'动作后':'观察截图'):''
    ].join('');
    const evidence=images?`<div class="msg-evidence">${images}</div>`:'';
    const actionLine=a.type
      ?`<div class="msg-action"><span class="action-type">${type}</span><strong>${esc(a.label||'操作')}</strong>${a.risk?`<span class="risk-tag">${esc(risks[a.risk]||a.risk)}</span>`:''}${confidence?`<span class="msg-confidence">${confidence}</span>`:''}</div>`
      :`<div class="msg-action"><span class="action-type">OBSERVE</span><strong>只观察，未发送操作</strong></div>`;
    const outcomeLabel=outcomeText(m.outcome,m.note||'');
    const resolution=m.outcome==='uncertain'&&a.risk==='reward'&&!running
      ?`<button type="button" class="text-link" data-resolve-chat-step="${esc(m.step_id)}">核实领奖结果</button>`:'';
    const call=a.type&&!['stale_screen','failed','observation','not_applied'].includes(m.outcome)?stepCallDetails(a):'';
    return `<div class="msg agent"><span class="msg-avatar">AI</span><div class="msg-body"><div class="msg-meta"><span class="msg-screen">${esc(m.screen||'未知界面')}</span><span class="msg-step">#${m.step_id}</span><span class="msg-time">${clock(m.at)}</span></div>${m.observation?`<p class="msg-observation">${esc(shorten(m.observation,280))}</p>`:''}${actionLine}${m.note?`<p class="msg-reason">${esc(shorten(m.note,200))}</p>`:''}<span class="msg-outcome ${outcomeClass}">${esc(outcomeLabel)}</span>${resolution}${retrieved}${proposals}${evidence}${call}</div></div>`;
  }
  function endMessage(m){
    if(m.kind==='subtask_end')return `<div class="msg-note"><span class="note-dot"></span>子任务执行已返回 · ${esc(shorten(m.reason||'',100))} · ${dayClock(m.at)}</div>`;
    const tone=m.status==='completed'?'completed':['attention','failed','interrupted'].includes(m.status)?'attention':'';
    const detail=[m.reason,m.error].filter(Boolean).join(' · ');
    return `<div class="msg-note ${tone}" title="${esc(detail)}"><span class="note-dot"></span>运行${esc(runStatus[m.status]||m.status)} · ${esc(shorten(detail,48))} · ${dayClock(m.at)}</div>`;
  }
  function liveMessage(running){
    if(!running)return '';
    const a=state.detail?.agent||{};
    const extra=[a.subtask&&['running','verifying'].includes(a.subtask.status)?`子任务 ${shorten(a.subtask.goal,40)} · ${a.subtask.actions||0} 动作`:'',a.screen?`界面 ${a.screen}`:'',a.action?.label?`动作 ${a.action.label}`:'',(a.retrieved_ids||[]).length?`检索 ${a.retrieved_ids.length} 条知识`:''].filter(Boolean).join(' · ');
    const detail=a.api_retry>0&&a.api_retry_error?a.api_retry_error:a.observation;
    return `<div class="chat-live"><span class="typing-dot"></span><div><strong>${esc(a.phase||'助手工作中')}</strong>${extra?`<small>${esc(extra)}</small>`:''}${detail?`<small>${esc(shorten(detail,180))}</small>`:''}</div></div>`;
  }
  function formatModelText(text){
    const inline=value=>String(value).split(/(`[^`]+`|\*\*[^*]+\*\*)/g).map(part=>part.startsWith('`')&&part.endsWith('`')?`<code>${esc(part.slice(1,-1))}</code>`:part.startsWith('**')&&part.endsWith('**')?`<strong>${esc(part.slice(2,-2))}</strong>`:esc(part)).join('');
    const lines=String(text).replaceAll('\r\n','\n').split('\n'),result=[];
    let paragraph=[],list=[],code=[],inCode=false;
    const flush=()=>{if(paragraph.length){result.push(`<p>${paragraph.map(inline).join('<br>')}</p>`);paragraph=[]}if(list.length){result.push(`<ul>${list.map(line=>`<li>${inline(line)}</li>`).join('')}</ul>`);list=[]}};
    for(const line of lines){
      if(line.trim().startsWith('```')){flush();if(inCode){result.push(`<pre><code>${esc(code.join('\n'))}</code></pre>`);code=[]}inCode=!inCode;continue}
      if(inCode){code.push(line);continue}
      if(!line.trim()){flush();continue}
      const item=line.match(/^\s*(?:[-*+] |\d+[.)] )(.*)$/);
      if(item){if(paragraph.length)flush();list.push(item[1]);continue}
      if(list.length)flush();
      if(/^#{1,6}\s/.test(line)){flush();result.push(`<p class="model-text-heading">${inline(line.replace(/^#{1,6}\s+/,''))}</p>`)}else paragraph.push(line);
    }
    flush();if(code.length)result.push(`<pre><code>${esc(code.join('\n'))}</code></pre>`);
    return result.join('');
  }
  function modelFieldLabel(key){
    const labels={screen:'界面',screen_context:'界面类型',observation:'观察',reason:'说明',summary:'摘要',action:'操作建议',type:'类型',label:'目标',risk:'风险',confidence:'置信度',box:'坐标',path:'路径',duration_ms:'时长（毫秒）',done:'完成判断',stop:'停止建议',knowledge:'知识候选',task:'任务',title:'标题',body:'内容',category:'分类',status:'状态',goal_progress:'目标进度',completed:'已完成事项',remaining:'待办事项',skill:'技能',goal:'目标',seconds:'秒数',success_criteria:'完成条件',checks:'核验项',criterion:'核验条件',passed:'核验判断',evidence:'依据',todos:'待办',progress:'进度',experiences:'经验候选',paths:'路径候选',source_step:'来源步骤'};
    return Object.hasOwn(labels,key)?labels[key]:key;
  }
  function hasModelValue(value){
    return value!==null&&value!==undefined&&value!==''&&(typeof value!=='object'||Object.keys(value).length>0);
  }
  function formatModelValue(value,depth=0){
    if(depth>6)return `<pre>${esc(JSON.stringify(value,null,2))}</pre>`;
    if(value===null)return '<span class="model-value-empty">无</span>';
    if(typeof value==='string')return formatModelText(value);
    if(typeof value==='boolean')return value?'是':'否';
    if(Array.isArray(value)){
      if(value.every(item=>item===null||typeof item!=='object'))return `<span class="model-value-inline">${esc(value.map(item=>item===null?'无':String(item)).join(', '))}</span>`;
      return `<ul class="model-value-list">${value.map(item=>`<li>${formatModelValue(item,depth+1)}</li>`).join('')}</ul>`;
    }
    if(typeof value==='object'){
      return `<dl class="model-fields">${Object.entries(value).filter(([,item])=>hasModelValue(item)).map(([key,item])=>`<div><dt>${esc(modelFieldLabel(key))}</dt><dd>${formatModelValue(item,depth+1)}</dd></div>`).join('')}</dl>`;
    }
    return esc(String(value));
  }
  function parseModelJsonPrefix(text){
    // Display-only parsing. Never pass inferred/partial objects to device actions.
    // An unfinished value string is visible; unfinished keys and literals are not.
    const source=String(text).trimStart();
    if(!source.startsWith('{')&&!source.startsWith('['))return null;
    let offset=0,invalid=false;
    const missing=Symbol('missing'),skip=()=>{while(/\s/.test(source[offset]||'')&&offset<source.length)offset++};
    const readString=()=>{
      offset++;let value='';
      while(offset<source.length){
        const char=source[offset++];
        if(char==='"')return {value,complete:true};
        if(char==='\\'){
          if(offset===source.length)break;
          const escape=source[offset++],codes={'"':'"','\\':'\\','/':'/',b:'\b',f:'\f',n:'\n',r:'\r',t:'\t'};
          if(escape==='u'){
            const hex=source.slice(offset,offset+4);
            if(!/^[\da-f]*$/i.test(hex)){invalid=true;break}
            if(hex.length<4)break;
            value+=String.fromCharCode(parseInt(hex,16));offset+=4;
          }else if(Object.hasOwn(codes,escape))value+=codes[escape];else{invalid=true;break}
        }else if(char.charCodeAt(0)<32){invalid=true;break}else value+=char;
      }
      return {value:value.replace(/[\uD800-\uDBFF]$/,''),complete:false};
    };
    const readValue=depth=>{
      skip();if(depth>40){invalid=true;return {value:missing,complete:false}}
      const char=source[offset];
      if(char==='"')return readString();
      if(char==='{'||char==='['){
        const array=char==='[',end=array?']':'}',value=array?[]:Object.create(null);offset++;skip();
        if(source[offset]===end){offset++;return {value,complete:true}}
        while(offset<source.length){
          let key;
          if(!array){
            if(source[offset]!=='"'){invalid=true;break}
            const token=readString();if(!token.complete)break;key=token.value;skip();
            if(offset===source.length)break;
            if(source[offset++]!==':'){invalid=true;break}
          }
          const token=readValue(depth+1);
          if(token.value!==missing){if(array)value.push(token.value);else value[key]=token.value}
          if(!token.complete)break;
          skip();if(offset===source.length)break;
          if(source[offset]===end){offset++;return {value,complete:true}}
          if(source[offset++]!==','){invalid=true;break}
          skip();if(source[offset]===end){invalid=true;break}
        }
        return {value,complete:false};
      }
      const start=offset;
      while(offset<source.length&&!/[\s,}\]]/.test(source[offset]))offset++;
      const token=source.slice(start,offset);
      if(['true','false','null'].includes(token))return {value:token==='null'?null:token==='true',complete:true};
      if(/^-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?$/.test(token)&&Number.isFinite(Number(token)))return {value:Number(token),complete:true};
      if(offset<source.length||!(['true','false','null'].some(word=>word.startsWith(token))||/^-?[\d.eE+-]*$/.test(token)))invalid=true;
      return {value:missing,complete:false};
    };
    const result=readValue(0);skip();
    if(invalid||offset<source.length&&result.complete)return null;
    return result.value===missing?null:{value:result.value,complete:result.complete};
  }
  function modelTextExcerpt(text,key,label=''){
    const value=String(text),long=value.length>110||value.split('\n').length>3;
    const content=long?`<details class="model-text-more" data-stream-detail="text:${esc(key)}"><summary><span class="model-excerpt-preview">${esc(value)}</span><span class="model-expand-label"><span class="when-closed">展开</span><span class="when-open">收起</span></span></summary><div class="model-excerpt-full">${formatModelText(value)}</div></details>`:formatModelText(value);
    return `<div class="model-summary-section">${label?`<span class="model-summary-label">${esc(label)}</span>`:''}<div class="model-summary-text">${content}</div></div>`;
  }
  function compactModelAnswer(value){
    const lines=[],parameters=Object.create(null),narrative=new Set(['observation','summary','reason','body','answer','message','response','content','title','goal']);
    const groups=new Set(['knowledge','experiences','paths','todos','checks','completed','remaining','goal_progress','task','success_criteria']);
    const group=(key,items)=>{
      const count=Array.isArray(items)?items.length:Object.keys(items).length;
      const titles=(Array.isArray(items)?items:[items]).map(item=>typeof item==='string'?item:item?.title||item?.summary||item?.criterion||'').filter(Boolean).slice(0,2).join(' · ');
      return `<details class="model-data-group" data-stream-detail="group:${esc(key)}"><summary><span>${esc(modelFieldLabel(key))}${Array.isArray(items)?` · ${count} 项`:''}</span>${titles?`<span class="model-group-preview">${esc(titles)}</span>`:''}</summary><div class="model-detail-body">${formatModelValue(items)}</div></details>`;
    };
    if(Array.isArray(value))return {body:group('返回条目',value),parameters:''};
    for(const [key,item] of Object.entries(value)){
      if(!hasModelValue(item)||(['done','stop'].includes(key)&&item===false))continue;
      if(narrative.has(key)&&typeof item==='string')lines.push(modelTextExcerpt(item,key,modelFieldLabel(key)));
      else if(key==='action'&&typeof item==='object'&&!Array.isArray(item)){
        const types={tap:'点击',swipe:'滑动',back:'返回',home:'返回桌面',wait:'等待',timer:'等待',launch:'启动',input_text:'输入',skill:'调用技能'};
        const label=typeof item.label==='string'?item.label:'';
        lines.push(`<div class="model-action-line"><span class="model-action-type">建议${esc(types[item.type]||item.type||'操作')}</span>${label?`<span>${esc(label)}</span>`:''}</div>`);
        const rest=Object.fromEntries(Object.entries(item).filter(([field,v])=>field!=='label'&&field!=='type'&&hasModelValue(v)));
        if(Object.keys(rest).length)parameters.action=rest;
      }else if(key==='skill'&&typeof item==='string'){
        lines.push(`<div class="model-action-line"><span class="model-action-type">请求调用</span><code>${esc(item)}</code></div>`);
      }else if(key==='screen'&&typeof item==='string')lines.push(`<div class="model-screen-line">${esc(item)}</div>`);
      else if(groups.has(key)&&typeof item==='object')lines.push(group(key,item));
      else parameters[key]=item;
    }
    return {body:lines.join(''),parameters:Object.keys(parameters).length?formatModelValue(parameters):''};
  }
  function formatPartialModelJson(text){
    let out='',depth=0,quoted=false,escaped=false;
    const line=()=>{out=out.trimEnd()+'\n'+'  '.repeat(Math.min(depth,12))};
    for(const char of text){
      if(quoted){out+=char;if(escaped)escaped=false;else if(char==='\\')escaped=true;else if(char==='"')quoted=false;continue}
      if(char==='"'){quoted=true;out+=char}
      else if(char==='{'||char==='['){out+=char;depth++;line()}
      else if(char==='}'||char===']'){depth=Math.max(0,depth-1);line();out+=char}
      else if(char===','){out+=char;line()}
      else if(char===':')out+=': ';
      else if(!/\s/.test(char))out+=char;
    }
    return out;
  }
  function modelStreamMarkup(role,stream){
    const labels={main:'主模型',subagent:'子任务模型',loop_watchdog:'停滞检查',progress_watchdog:'进度总结'};
    const statuses={waiting:'等待首段输出',thinking:'思考中',responding:'接收正文',completed:'响应完成',failed:'请求失败，输出未执行',cancelled:'已取消，输出未执行'};
    const reasoning=stream.reasoning||'',content=stream.content||'';
    let answer='',parameters='',raw='';
    if(content){
      const parsed=parseModelJsonPrefix(content);
      if(parsed){const formatted=compactModelAnswer(parsed.value);answer=formatted.body;parameters=formatted.parameters;raw=parsed.complete?JSON.stringify(parsed.value,null,2):formatPartialModelJson(content)}
      else{answer=modelTextExcerpt(content,'unstructured');raw=content}
    }
    const time=stream.started_at?new Date(stream.started_at*1000).toLocaleTimeString('zh-CN',{hour12:false}):'';
    const input=stream.has_input?`<button type="button" class="text-link" data-model-input="${esc(stream.id)}" aria-haspopup="dialog">查看模型输入</button>`:'';
    return `<section class="model-stream" data-model-request="${esc(stream.id)}"><div class="model-stream-heading"><strong>${labels[role]||'模型'}</strong><span>${esc(statuses[stream.status]||stream.status)}</span>${input}${time?`<time>${esc(time)}</time>`:''}</div>${answer?`<div class="model-stream-answer" data-model-text="content">${answer}</div>`:''}<div class="model-output-details"><details class="model-thinking" data-stream-detail="thinking" data-model-thinking="${esc(stream.id)}"><summary>Thinking${stream.reasoning_chars?` · ${Number(stream.reasoning_chars)} 字`:''}</summary>${stream.reasoning_truncated?'<small>预览末尾 16000 字符</small>':''}<div class="model-formatted model-detail-body" data-model-text="reasoning">${formatModelText(reasoning||'尚未收到思考内容')}</div></details>${parameters?`<details class="model-parameters" data-stream-detail="parameters"><summary>参数</summary><div class="model-detail-body">${parameters}</div></details>`:''}${raw?`<details class="model-raw" data-stream-detail="raw"><summary>原始 JSON</summary><pre>${esc(raw)}</pre></details>`:''}</div>${stream.content_truncated?'<small>正文预览前 16000 字符</small>':''}${stream.persisted&&(stream.content_truncated||stream.reasoning_truncated)?`<button type="button" class="text-link model-full-output" data-load-model-output="${esc(stream.id)}">查看完整响应</button>`:''}${stream.history_error?`<small class="model-history-error">${esc(stream.history_error)}</small>`:''}</section>`;
  }
  function mergeModelStreams(host,streams){
    const records=host.modelRecords||(host.modelRecords=new Map()),cutoff=chatProfile?.history_cleared_at||0;
    const sources=[...chatMessages.filter(m=>m.kind==='model_output'),...Object.entries(streams||{}).map(([role,s])=>({...s,role:s.role||role}))];
    for(const s of sources){
      if(!s.id||(s.started_at||0)<=cutoff&&cutoff)continue;
      const old=records.get(s.id),terminal=value=>['completed','failed','cancelled'].includes(value?.status);
      if(old&&(old.full_loaded||terminal(old)&&!terminal(s)||(old.revision||0)>(s.revision||0)))continue;
      records.set(s.id,{...old,...s,persisted:Boolean(old?.persisted||s.persisted)});
    }
    for(const [id,s] of records)if(cutoff&&(s.started_at||0)<=cutoff)records.delete(id);
    return records;
  }
  function modelTimelineMarkup(stream){
    const request=parseModelJsonPrefix(stream.content||'')?.value;
    const call=request?.skill||request?.action?.type;
    const roles={main:'主模型',subagent:'子任务模型',loop_watchdog:'停滞检查',progress_watchdog:'进度总结'};
    const statuses={waiting:'等待响应',thinking:'思考中',responding:'接收响应',completed:'响应完成',failed:'请求失败',cancelled:'已取消'};
    const time=stream.started_at?clock(stream.started_at):'';
    const url=`/api/agents/${encodeURIComponent(chatAid)}/model-outputs/${encodeURIComponent(stream.id)}/input/image`;
    const image=stream.has_input_image?`<button type="button" class="text-link model-request-image" data-chat-evidence="${esc(url)}" data-evidence-label="发送给模型的截图" aria-haspopup="dialog">输入截图</button>`:'';
    return `<div class="model-timeline"><details class="model-request-details" data-stream-detail="request"><summary><span>${esc(roles[stream.role]||'模型')}</span>${typeof call==='string'&&call?`<code>${esc(call)}</code>`:''}<span>${esc(statuses[stream.status]||stream.status)}</span><time>${esc(time)}</time></summary>${modelStreamMarkup(stream.role,stream)}</details>${image}</div>`;
  }
  function pendingQuestion(){
    const d=state.detail,a=d?.agent;
    if(!d?.running||d.execution_mode!=='agent'||!a||(a.id&&a.id!==chatAid))return null;
    const live=a.question,step=Number(a.waiting||live?.step_id);
    if(step){
      const saved=chatMessages.find(m=>m.kind==='step'&&m.step_id===step);
      if(saved)return saved.outcome==='waiting_input'&&saved.action?.type==='question'?saved:null;
      // Session updates arrive before conversation polling; use the validated form
      // emitted by the backend, never the model's unfinished streaming JSON.
      if(live?.step_id===step&&live.fields?.length)return {kind:'step',step_id:step,run_id:a.run_id,
        at:d.started_at||Date.now()/1000,outcome:'waiting_input',active:true,
        action:{type:'question',prompt:live.prompt,fields:live.fields}};
      return null;
    }
    if(Object.hasOwn(a,'waiting')||Object.hasOwn(a,'question'))return null;
    return chatMessages.findLast(m=>m.kind==='step'&&m.action?.type==='question'&&m.outcome==='waiting_input'
      &&(m.run_id===(a.run_id||chatLatestRun?.id)||(m.actor==='subagent'&&m.active)))||null;
  }
  function renderPendingQuestion(){
    const dialog=$('agent-question-dialog'),body=$('agent-question-body'),notice=$('agent-question-notice');
    if(!dialog||!body||!notice)return null;
    const pending=pendingQuestion();
    notice.hidden=!pending;
    if(!pending){
      if(dialog.open)dialog.close();
      body.replaceChildren();delete dialog.dataset.questionKey;delete dialog.dataset.shown;
      dialog.questionMessage=null;
      return null;
    }
    const key=`${state.active}:${chatAid}:${pending.step_id}`;
    $('agent-question-prompt').textContent=pending.action.prompt||pending.observation||'';
    if(dialog.dataset.questionKey!==key){
      if(dialog.open)dialog.close();
      body.innerHTML=questionMessage(pending,true);
      dialog.dataset.questionKey=key;delete dialog.dataset.shown;
    }
    dialog.questionMessage=pending;
    // Keep the same form node across status/stream/history polls to preserve
    // typed values, selections, focus and an in-flight submission.
    if(!dialog.dataset.shown&&!document.querySelector('dialog[open]')){
      dialog.showModal();dialog.dataset.shown='1';
    }
    return pending;
  }
  function renderChat(){
    const log=$('agent-chat-log');if(!log)return;
    const d=state.detail,running=Boolean(d?.running&&d?.execution_mode==='agent'),a=d?.agent;
    const pending=renderPendingQuestion();
    const ownerChanged=log.dataset.owner!==chatAid;
    if(ownerChanged){
      log.replaceChildren();
      log.modelRecords=new Map();
      log.dataset.owner=chatAid;
    }
    const stick=ownerChanged||log.scrollTop+log.clientHeight>=log.scrollHeight-48,previous=log.scrollTop;
    const streams=mergeModelStreams(log,(!a?.id||a.id===chatAid)?a?.model_streams:null);
    const messages=chatMessages.filter(m=>m.kind!=='model_output'&&!(pending&&m.kind==='step'&&m.step_id===pending.step_id));
    const waiting=Boolean(pending)||running&&chatMessages.some(m=>m.kind==='step'&&m.outcome==='waiting_input'&&(m.run_id===chatLatestRun?.id||(m.actor==='subagent'&&m.active)));
    const timeline=messages.map(message=>{
      const {kind,step_id,message_id,run_id,at}=message;
      const content=kind==='run'?userMessage(message):kind==='resume'?resumeMessage(message):kind==='subtask'?subtaskMessage(message):kind==='user_message'?followupMessage(message):['run_end','subtask_end'].includes(kind)?endMessage(message):stepMessage(message,running);
      return {key:`${kind}:${step_id??message_id??run_id}`,at,content};
    });
    for(const stream of streams.values()){
      const signature=JSON.stringify([stream.revision,stream.status,stream.persisted,stream.full_loaded,
        stream.has_input,stream.has_input_image,stream.history_error,stream.content?.length,stream.reasoning?.length]);
      timeline.push({key:`model:${stream.id}`,at:stream.started_at||stream.at||0,signature,stream});
    }
    timeline.sort((left,right)=>left.at-right.at);
    if(!timeline.length)timeline.push({key:'empty',content:emptyChat()});
    if(!waiting&&running)timeline.push({key:'live',content:liveMessage(true)});
    const nodes=new Map([...log.children].map(node=>[node.dataset.chatKey,node]));
    timeline.forEach(({key,content,signature,stream},index)=>{
      let node=nodes.get(key);
      nodes.delete(key);
      const version=signature??content;
      if(node?.chatVersion!==version){
        const open=new Set(node?[...node.querySelectorAll('details[open]')].map(el=>el.dataset.streamDetail):[]);
        const positions=new Map(node?[...node.querySelectorAll('[data-model-text]')].map(el=>[el.dataset.modelText,{top:el.scrollTop,stick:el.scrollTop+el.clientHeight>=el.scrollHeight-24}]):[]);
        const wrapper=document.createElement('div');wrapper.innerHTML=stream?modelTimelineMarkup(stream):content;
        const next=wrapper.firstElementChild;
        if(!next)return;
        next.dataset.chatKey=key;
        next.chatVersion=version;
        next.querySelectorAll('details').forEach(el=>{el.open=open.has(el.dataset.streamDetail)});
        if(node)node.replaceWith(next);
        node=next;
        if(log.children[index]!==node)log.insertBefore(node,log.children[index]||null);
        node.querySelectorAll('[data-model-text]').forEach(el=>{
          const old=positions.get(el.dataset.modelText);
          el.scrollTop=!old||old.stick?el.scrollHeight:old.top;
        });
      }else if(log.children[index]!==node)log.insertBefore(node,log.children[index]||null);
    });
    for(const node of nodes.values())node.remove();
    if(stick)log.scrollTop=log.scrollHeight;else log.scrollTop=previous;
  }
  async function loadConversation(force=false){
    const aid=chatAid;
    if(!aid){conversationVersion++;chatLoading=false;chatMessages=[];chatStats=null;chatProfile=null;chatLatestRun=null;chatLatestDeviceRun=null;renderChat();return}
    if(chatLoading&&!force)return;
    const version=++conversationVersion;
    chatLoading=true;
    try{
      const data=await api(`/api/agents/${encodeURIComponent(aid)}/conversation?limit=28`,{signal:AbortSignal.timeout(15000)});
      if(aid!==chatAid||version!==conversationVersion)return;
      // Polls return a recent window. Retain earlier messages by durable identity;
      // only newer server records may update the same step or run.
      const messages=new Map();
      const key=m=>`${m.kind}:${m.kind==='step'?m.step_id:m.kind==='user_message'?m.message_id:m.kind==='model_output'?m.id:m.run_id}`;
      const clearedAt=data.profile?.history_cleared_at||0;
      for(const message of data.latest_run?chatMessages:[])if(message.at>clearedAt)messages.set(key(message),message);
      for(const message of data.messages||[])messages.set(key(message),message);
      chatMessages=[...messages.values()].sort((a,b)=>a.at-b.at);
      chatStats=data.stats||null;chatProfile=data.profile||null;chatLatestRun=data.latest_run||null;chatLatestDeviceRun=data.resumable_run||null;
      renderAgent();
    }catch(error){/* a transient memory read must not break the command dashboard */}finally{if(version===conversationVersion)chatLoading=false}
  }
  $('agent-clear-history').onclick=async()=>{
    const aid=chatAid;if(busy||!aid)return;
    if(!confirm('清空当前游戏与账号的对话历史及上下文？已保存的分类经验和对应来源证据会保留。'))return;
    busy=true;conversationVersion++;chatLoading=false;renderAgent();
    try{
      const result=await api(`/api/agents/${encodeURIComponent(aid)}/conversation`,{method:'DELETE'});
      conversationVersion++;
      if(aid===chatAid){chatMessages=[];chatLatestRun=null;chatLatestDeviceRun=null;$('agent-goal').value=''}
      await loadAgents();await poll(true);await loadConversation(true);
      toast(result.cleanup_warning||'历史记录已清空，分类经验已保留',Boolean(result.cleanup_warning));
    }catch(error){toast(error.message,true)}finally{busy=false;renderAgent()}
  };
  async function sendFollowup(){
    if(busy)return;
    const content=$('agent-goal').value.trim(),screenshot=screenshotDraft();
    if(!content&&!screenshot)return;
    if(screenshot&&!agentModel.user_screenshots_supported){toast('后端重新加载后可发送截图',true);return}
    const session=state.active;
    busy=true;renderAgent();
    try{
      const data={message:content,message_id:crypto.randomUUID()};
      if(screenshot)data.screenshot=await readScreenshot(screenshot);
      await api(`/api/sessions/${encodeURIComponent(session)}/agent/messages`,{method:'POST',body:JSON.stringify(data)});
      if(session!==state.active)return;
      if($('agent-goal').value.trim()===content)$('agent-goal').value='';
      if(screenshot&&screenshotDraft()===screenshot)clearScreenshotDraft();
      await loadConversation(true);
      toast('追加指令已排队，将在当前步骤完成后处理');
    }catch(error){toast(error.message,true);await poll(true).catch(()=>{})}finally{busy=false;renderAgent()}
  }
  async function start(resume=false,dryRun=false,override={}){
    if(busy)return;
    if(!resume&&!dryRun&&state.detail?.running&&state.detail?.execution_mode==='agent')return sendFollowup();
    const screenshot=resume?null:screenshotDraft(),session=state.active;
    if(screenshot&&!agentModel.user_screenshots_supported){toast('后端重新加载后可发送截图',true);return}
    const minutes=Number($('agent-minutes').value),maxActions=Number($('agent-actions').value),maxCalls=Number($('agent-calls').value);
    if(!Number.isFinite(minutes)||minutes<.1||minutes>60||!Number.isInteger(maxActions)||maxActions<1||maxActions>200||!Number.isInteger(maxCalls)||maxCalls<1||maxCalls>250){
      toast('请检查单段预算：分钟 0.1 至 60，动作 1 至 200，决策 1 至 250',true);
      $('agent-budget-dialog').showModal();return;
    }
    const data={resume,dry_run:dryRun,goal_mode:!dryRun,inherit_context:true,
      minutes,max_actions:maxActions,max_model_calls:maxCalls,
      allowed_risks:[...document.querySelectorAll('[name="agent-risk"]:checked')].map(x=>x.value),
      plugins:selectedPlugins()};
    data.mode=$('agent-mode')?.value==='explore'?'explore':'task';
    if(resume)data.mode=state.detail?.agent?.settings?.mode||chatLatestDeviceRun?.settings?.mode||data.mode;
    if(data.mode==='explore'&&!agentModel.roles){toast('当前服务尚未加载自由探索功能，请手动重启服务后继续',true);return}
    if(!resume)data.goal=$('agent-goal').value.trim()||(data.mode==='explore'?'持续探索当前游戏，寻找可执行事项，核实界面信息并积累可复用经验':'');
    if(!resume&&data.goal&&data.goal===state.dailyDiscoveryGoal){
      data.allowed_risks=['navigation'];
      data.inherit_context=false;
    }
    if(override.package){data.package=override.package;data.game_name=override.gameName||override.package;data.launch_required=true}
    if(!resume&&!data.goal){toast('请告诉游戏助手你想做什么',true);return}
    if(data.plugins.includes('region_detect')&&!await ensureDetectorReady())return;
    $('agent-game-picker').hidden=true;
    busy=true;renderAgent();
    try{
      if(screenshot)data.screenshot=await readScreenshot(screenshot);
      const r=await api(`/api/sessions/${encodeURIComponent(session)}/agent/start`,{method:'POST',signal:AbortSignal.timeout(120000),body:JSON.stringify(data)});
      if(session!==state.active)return;
      if(!resume&&$('agent-goal').value.trim()===data.goal)$('agent-goal').value='';
      if(screenshot&&screenshotDraft()===screenshot)clearScreenshotDraft();
      chatAid=r.agent.id;chatMessages=[];chatStats=null;chatLatestRun=null;chatLatestDeviceRun=null;
      await loadAgents().catch(()=>{});
      await poll(true);await loadConversation(true);
      toast(dryRun?'已开始观察测试':'游戏助手已开始工作，操作会写入右侧对话');
    }catch(e){
      toast(e.message,true);
      if(/存在未确认的设备操作|记忆页面|核实后继续/.test(e.message)){
        $('agent-detected-game').innerHTML=`${esc(e.message)} <button type="button" class="text-link" id="agent-resolve-now">核实未确认操作</button>`;
        const btn=$('agent-resolve-now');if(btn)btn.onclick=openUnresolvedForChat;
      }else if(/没有找到目标游戏|尚未确认目标游戏|找不到/.test(e.message)){
        showGamePicker('没有找到目标游戏，从已安装应用中选择：');
      }
    }finally{busy=false;renderAgent()}
  }
  function screenshotDraft(){return $('agent-screenshot-file')?.files?.[0]}
  function clearScreenshotDraft(){
    $('agent-screenshot-file').value='';
    renderScreenshotDraft();
  }
  function renderScreenshotDraft(){
    const preview=$('agent-screenshot-preview'),file=screenshotDraft();
    const oldUrl=preview.getAttribute('src');
    if(oldUrl)URL.revokeObjectURL(oldUrl);
    if(file)preview.src=URL.createObjectURL(file);
    else preview.removeAttribute('src');
    $('agent-screenshot-name').textContent=file?.name||'';
    $('agent-screenshot-draft').hidden=!file;
  }
  function readScreenshot(file){
    return new Promise((resolve,reject)=>{
      const reader=new FileReader();
      reader.onload=()=>resolve(String(reader.result).split(',',2)[1]);
      reader.onerror=()=>reject(new Error('无法读取截图'));
      reader.readAsDataURL(file);
    });
  }
  $('agent-screenshot-pick').onclick=()=>$('agent-screenshot-file').click();
  $('agent-screenshot-file').onchange=()=>{
    const file=screenshotDraft();
    if(file&&(!['image/png','image/jpeg','image/webp'].includes(file.type)||file.size>8*1024*1024)){
      clearScreenshotDraft();
      toast('请选择 8 MiB 以内的 PNG、JPEG 或 WebP 截图',true);
    }else renderScreenshotDraft();
    renderAgent();
  };
  $('agent-screenshot-remove').onclick=()=>{clearScreenshotDraft();renderAgent()};
  $('agent-form').onsubmit=e=>{e.preventDefault();start()};
  $('agent-mode')?.addEventListener('change',renderAgent);
  $('agent-dryrun').onclick=()=>start(false,true);
  $('agent-resume').onclick=()=>start(true,false);
  $('agent-pause').onclick=async()=>{try{await api(`/api/sessions/${encodeURIComponent(state.active)}/stop`,{method:'POST',body:'{}'});toast('已请求暂停，当前模型或设备请求返回后停止');await poll(true)}catch(e){toast(e.message,true)}};
  async function showGamePicker(message){
    try{
      const data=await api(`/api/sessions/${encodeURIComponent(state.active)}/apps`);
      const packages=(data&&data.packages)||[];
      const select=$('agent-game-select');
      select.innerHTML=packages.map(p=>`<option value="${esc(p)}">${esc(p)}</option>`).join('');
      $('agent-game-picker-note').textContent=message||'没有找到目标游戏，从已安装应用中选择：';
      $('agent-game-picker').hidden=!packages.length;
      if(!packages.length)$('agent-detected-game').textContent='没有读取到已安装应用。请确认设备已连接。';
    }catch(error){
      $('agent-detected-game').textContent=error.message;
    }
  }
  $('agent-game-use').onclick=()=>{
    const select=$('agent-game-select');
    const package=select.value;
    if(!package){toast('请选择目标游戏',true);return}
    $('agent-game-picker').hidden=true;
    $('agent-detected-game').textContent=`目标游戏：${package} · 由你指定`;
    start(false,false,{package,gameName:package});
  };
  $('agent-identify').onclick=async()=>{
    if(busy)return;busy=true;renderAgent();$('agent-detected-game').textContent='AI 正在识别游戏…';
    try{const game=await api(`/api/sessions/${encodeURIComponent(state.active)}/agent/identify`,{method:'POST',signal:AbortSignal.timeout(120000),body:JSON.stringify({goal:$('agent-goal').value.trim()||'识别当前正在显示的游戏'})});await poll(true);toast('已识别：'+game.game_name)}
    catch(error){toast(error.message,true);$('agent-detected-game').textContent=error.message;if(/没有找到|未确认|找不到/.test(error.message))showGamePicker('没有找到目标游戏，从已安装应用中选择：')}finally{busy=false;renderAgent()}
  };
  async function planTasks(goal){
    if(busy)return;
    const d=state.detail;
    if(!d?.tasks.length){toast('当前设备没有任务目录，请先生成并启用游戏适配器',true);return}
    const planner=agentModel?.roles?.task_planner;
    if(!(planner?.inherit===false?planner.name:(agentModel?.name||state.model?.name))){
      toast('请配置任务脚本规划模型',true);await openAgentModel();return;
    }
    const ask=(goal||$('agent-goal').value.trim()||'规划今天要执行的任务').slice(0,2000);
    $('agent-goal').value=ask;
    busy=true;renderAgent();
    try{
      const result=await api(`/api/sessions/${encodeURIComponent(state.active)}/agent/skill`,{method:'POST',signal:AbortSignal.timeout(120000),body:JSON.stringify({skill:'plan_tasks',goal:ask})});
      if(result.agent)chatAid=result.agent;
      chatMessages=[];chatStats=null;chatLatestRun=null;chatLatestDeviceRun=null;
      await loadAgents().catch(()=>{});
      await poll(true);await loadConversation(true);
      chatLatestDeviceRun=null;
      const ids=(result.tasks||[]).map(task=>task.id);
      if(ids.length&&window.playopsApplyPlan)window.playopsApplyPlan(ids);
      toast(result.summary||'任务规划完成');
    }catch(error){toast(error.message,true)}finally{busy=false;renderAgent()}
  }
  $('agent-skill-plan').onclick=()=>planTasks();
  async function submitQuestion(form){
    const step=Number(form.dataset.question);
    const active=pendingQuestion(),aid=chatAid;
    const message=chatMessages.find(item=>item.kind==='step'&&item.step_id===step)||(active?.step_id===step?active:null);
    if(!message||!chatAid)return;
    if(form.dataset.submitting)return;
    const fields=message.action?.fields||[],data=new FormData(form),answers={};
    for(const field of fields){
      if(field.type==='checkbox'&&field.options&&field.options.length)answers[field.id]=data.getAll(field.id);
      else if(field.type==='checkbox')answers[field.id]=data.get(field.id)!==null;
      else answers[field.id]=String(data.get(field.id)||'');
      const value=answers[field.id];
      if(field.required&&((field.type==='checkbox')?(!field.options?.length?!value:!value.length):!value)){
        toast(`请填写“${field.label}”`,true);return;
      }
    }
    const button=form.querySelector('button[type=submit]');if(button)button.disabled=true;
    form.dataset.submitting='1';
    try{
      const result=await api(`/api/agents/${encodeURIComponent(aid)}/questions/${step}/answer`,{method:'POST',body:JSON.stringify({answers})});
      if(aid!==chatAid)return;
      message.outcome='answered';message.action={...message.action,answer:result.answers};
      if(!chatMessages.includes(message))chatMessages.push(message);
      renderPendingQuestion();
      await loadConversation(true);await poll(true);
      toast(result.active?'回答已提交，游戏助手继续':'回答已记录；助手下次开始时可以使用它');
    }catch(error){toast(error.message,true);if(button)button.disabled=false}
    finally{delete form.dataset.submitting}
  }
  $('agent-chat-log').addEventListener('submit',event=>{const form=event.target.closest('form[data-question]');if(!form)return;event.preventDefault();submitQuestion(form).catch(error=>toast(error.message,true))});
  $('agent-question-dialog')?.addEventListener('submit',event=>{const form=event.target.closest('form[data-question]');if(!form)return;event.preventDefault();submitQuestion(form).catch(error=>toast(error.message,true))});
  $('agent-question-open')?.addEventListener('click',()=>{if(renderPendingQuestion()){
    const dialog=$('agent-question-dialog');if(!dialog.open)dialog.showModal();dialog.dataset.shown='1';
  }});
  const imageViewer=$('agent-evidence-dialog');
  const viewerImage=$('agent-evidence-image');
  const viewerStatus=$('agent-evidence-status');
  const viewerInput=$('agent-model-input-text');
  let viewerRevision=0;
  viewerImage.addEventListener('load',()=>{
    if(!imageViewer.open)return;
    viewerImage.hidden=false;
    viewerStatus.textContent='';
  });
  viewerImage.addEventListener('error',()=>{
    if(imageViewer.open)viewerStatus.textContent='截图暂时无法读取';
  });
  imageViewer.addEventListener('close',()=>{
    viewerRevision++;
    viewerImage.removeAttribute('src');
    viewerInput.hidden=true;
    viewerInput.textContent='';
  });
  $('agent-chat-log').addEventListener('click',event=>{
    const resolution=event.target.closest('[data-resolve-chat-step]');
    if(resolution&&chatAid){openResolve(chatAid,Number(resolution.dataset.resolveChatStep));return}
    const input=event.target.closest('[data-model-input]');
    if(input&&chatAid){
      const aid=chatAid,revision=++viewerRevision;
      const url=`/api/agents/${encodeURIComponent(aid)}/model-outputs/${encodeURIComponent(input.dataset.modelInput)}/input`;
      $('agent-evidence-title').textContent='模型输入';
      viewerImage.hidden=true;
      viewerInput.hidden=true;
      viewerStatus.textContent='正在读取模型输入';
      imageViewer.showModal();
      api(url).then(({prompt,has_image})=>{
        if(!imageViewer.open||revision!==viewerRevision||aid!==chatAid)return;
        try{viewerInput.textContent=JSON.stringify(JSON.parse(prompt),null,2)}catch{viewerInput.textContent=prompt}
        viewerInput.hidden=false;
        viewerStatus.textContent=has_image?'正在加载截图':'本次请求未附截图';
        if(has_image){viewerImage.alt='发送给模型的截图';viewerImage.src=`${url}/image`}
      }).catch(error=>{
        if(imageViewer.open&&revision===viewerRevision&&aid===chatAid)viewerStatus.textContent=error.message;
      });
      return;
    }
    const screenshot=event.target.closest('[data-chat-evidence]');
    if(screenshot){
      const label=screenshot.dataset.evidenceLabel;
      const step=screenshot.dataset.chatEvidence.match(/\/evidence\/(\d+)\//)?.[1];
      $('agent-evidence-title').textContent=step?`#${step} · ${label}`:label;
      viewerImage.alt=label;
      viewerImage.hidden=true;
      viewerInput.hidden=true;
      viewerStatus.textContent='正在加载截图';
      imageViewer.showModal();
      viewerImage.src=screenshot.dataset.chatEvidence;
      return;
    }
    const full=event.target.closest('[data-load-model-output]');
    if(full){
      const aid=chatAid,id=full.dataset.loadModelOutput;full.disabled=true;
      api(`/api/agents/${encodeURIComponent(aid)}/model-outputs/${encodeURIComponent(id)}`).then(output=>{
        if(aid!==chatAid)return;
        const host=$('agent-chat-log');
        if(!host?.modelRecords?.has(id))return;
        host.modelRecords.set(id,{...host.modelRecords.get(id),...output,full_loaded:true});
        renderChat();
      }).catch(error=>{toast(error.message,true);full.disabled=false});
      return;
    }
    const goal=event.target.closest('[data-goal]');
    if(goal){$('agent-goal').value=goal.dataset.goal;$('agent-goal').focus();return}
    const plan=event.target.closest('[data-plan-tasks]');
    if(plan){planTasks().catch(error=>toast(error.message,true));return}
    const apply=event.target.closest('[data-apply-plan]');
    if(apply){try{window.playopsApplyPlan?.(JSON.parse(apply.dataset.applyPlan))}catch(error){toast('无法解析任务建议',true)}return}
  });
  function openResolve(aid,step){
    resolving={aid,step};
    $('agent-resolve-form').reset();
    $('resolve-error').textContent='';
    $('resolve-evidence').innerHTML=evidence(aid,step);
    $('agent-resolve-dialog').showModal();
  }
  async function openUnresolvedForChat(){
    try{
      const aid=chatAid;
      if(!aid){toast('请先在右侧选择游戏助手',true);return}
      const data=await api(`/api/agents/${encodeURIComponent(aid)}`);
      const step=(data.steps||[]).find(s=>['pending','uncertain'].includes(s.outcome));
      if(!step){toast('当前没有待核实的设备操作',true);return}
      openResolve(aid,step.id);
    }catch(error){toast(error.message,true)}
  }
  function evidence(aid,step){return `<a href="/api/agents/${aid}/evidence/${step}/before" target="_blank" rel="noopener"><img src="/api/agents/${aid}/evidence/${step}/before" alt="动作前截图"><small>动作前</small></a><a href="/api/agents/${aid}/evidence/${step}/after" target="_blank" rel="noopener"><img src="/api/agents/${aid}/evidence/${step}/after" alt="动作后截图"><small>动作后</small></a>`}
  function loadAgents(){
    if(!agentsRequest)agentsRequest=api('/api/agents').then(data=>{
      profiles=data.agents;
      agentModel=data.model||agentModel;
      const select=$('navigation-agent'),previous=select.value;
      const html='<option value="">选择游戏助手</option>'+profiles.map(p=>`<option value="${esc(p.id)}">${esc(p.name)} · ${esc(p.game_name||p.package)} · ${esc(p.account)}</option>`).join('');
      if(select.innerHTML!==html)select.innerHTML=html;
      const fallback=profiles.find(p=>p.id===chatAid)?.id||profiles[0]?.id||'';
      select.value=profiles.some(p=>p.id===previous)?previous:fallback;
      return data;
    }).finally(()=>{agentsRequest=null});
    return agentsRequest;
  }
  function groupKnowledgeGames(agents){
    const groups=new Map();
    for(const profile of agents){
      const platform=profile.platform||'android';
      const key=JSON.stringify([platform,profile.package||profile.id]);
      if(!groups.has(key))groups.set(key,{key,platform,package:profile.package,name:'',profiles:[]});
      const game=groups.get(key);
      if(!game.name&&profile.game_name&&profile.game_name!==profile.package)game.name=profile.game_name;
      game.profiles.push(profile);
    }
    for(const game of groups.values())game.name=game.name||game.package||game.profiles[0].name||'未命名游戏';
    return [...groups.values()];
  }
  function replaceKnowledgeMarkup(id,html){
    const host=$(id);
    if(host.renderedMarkup!==html){
      const open=id==='knowledge-candidates'
        ?new Set([...host.querySelectorAll('details[open]')].map(item=>item.dataset.knowledgeRecord))
        :null;
      host.innerHTML=html;
      host.renderedMarkup=html;
      if(open?.size)host.querySelectorAll('details').forEach(item=>{item.open=open.has(item.dataset.knowledgeRecord)});
    }
  }
  function renderKnowledgeCatalog(){
    const games=groupKnowledgeGames(profiles);
    $('knowledge-game-count').textContent=games.length?String(games.length):'';
    const platformNames={android:'Android',ios:'iOS',demo:'演示'};
    replaceKnowledgeMarkup('knowledge-games',games.map(game=>`<button type="button" class="knowledge-game-option" data-knowledge-game="${esc(game.key)}" aria-pressed="false" aria-controls="knowledge-game-content">
      <span class="knowledge-game-icon">${icon('layers')}</span>
      <span class="knowledge-game-label"><strong>${esc(game.name)}</strong><small>${esc(game.package||platformNames[game.platform]||game.platform)}</small><span>${game.profiles.length} 个账号</span></span>
    </button>`).join(''));
    const game=games.find(item=>item.key===knowledgeGame)
      ||games.find(item=>item.profiles.some(p=>p.id===chatAid))||games[0];
    $('knowledge-game-content').hidden=!game;
    if(!game){
      knowledgeGame=knowledgeAgent=knowledgeKey='';
      $('knowledge-status').textContent='暂无游戏档案。开始游戏助手对话后，相关记录会显示在这里。';
      return;
    }
    knowledgeGame=game.key;
    const profile=game.profiles.find(p=>p.id===knowledgeAgent)
      ||game.profiles.find(p=>p.id===chatAid)||game.profiles[0];
    knowledgeAgent=profile.id;
    $('knowledge-games').querySelectorAll('[data-knowledge-game]').forEach(button=>{
      button.setAttribute('aria-pressed',String(button.dataset.knowledgeGame===knowledgeGame));
    });
    $('knowledge-game-title').textContent=game.name;
    $('knowledge-package').textContent=[platformNames[game.platform]||game.platform,game.package].filter(Boolean).join(' · ');
    replaceKnowledgeMarkup('knowledge-agent',game.profiles.map(p=>`<option value="${esc(p.id)}">${esc(p.account||p.name||'默认账号')}</option>`).join(''));
    $('knowledge-agent').value=profile.id;
    return profile;
  }
  function knowledgeCounts(stats){
    $('knowledge-stats').textContent=`${stats.runs||0} 次执行`;
    $('knowledge-document-count').textContent=stats.documents||0;
    $('knowledge-step-count').textContent=stats.steps||0;
  }
  function prepareKnowledgeRecords(profile,key){
    if(knowledgeKey===key)return;
    knowledgeKey=key;
    knowledgeCounts(profile.stats||{});
    $('knowledge-status').textContent='正在读取当前账号的记录';
    $('knowledge-results').textContent='';
    $('knowledge-steps-summary').textContent='';
    replaceKnowledgeMarkup('knowledge-candidates','');
    replaceKnowledgeMarkup('agent-memory-steps','');
  }
  async function refreshKnowledge(force=false){
    if((knowledgeRequest&&!force)||$('agent-resolve-dialog').open)return;
    const request={};
    knowledgeRequest=request;
    try{
      if(profiles.length){
        const cached=renderKnowledgeCatalog();
        prepareKnowledgeRecords(cached,JSON.stringify([cached.id,knowledgeQuery]));
      }
      await loadAgents();
      if(knowledgeRequest!==request)return;
      const profile=renderKnowledgeCatalog();
      if(!profile)return;
      const id=profile.id,query=knowledgeQuery,key=JSON.stringify([id,query]);
      prepareKnowledgeRecords(profile,key);
      const detail=await api(`/api/agents/${encodeURIComponent(id)}?query=${encodeURIComponent(query)}`);
      if(knowledgeRequest!==request)return;
      $('knowledge-status').textContent='';
      renderKnowledgeRecords(detail,id,query);
    }catch(error){
      if(knowledgeRequest===request)$('knowledge-status').textContent=`读取记录失败。 ${error.message}`;
    }finally{
      if(knowledgeRequest===request)knowledgeRequest=null;
    }
  }
  function renderKnowledgeRecords(detail,id,query){
    const {stats,candidates,knowledge,steps}=detail;
    knowledgeCounts(stats);
    const candidatesById=new Map(candidates.map(record=>[record.id,record]));
    const shown=query?knowledge.map(record=>candidatesById.get(record.id)||record):candidates;
    $('knowledge-results').textContent=query?(shown.length?`检索到 ${shown.length} 条相关经验`:'未找到相关经验')
      :(shown.length?`最近 ${shown.length} 条经验`:'暂无分类经验');
    $('knowledge-steps-summary').textContent=steps.length?`最近 ${steps.length} 条操作记录`:'暂无操作记录';
    replaceKnowledgeMarkup('knowledge-candidates',groupExperiences(shown,record=>knowledgeMarkup(record,id)));
    replaceKnowledgeMarkup('agent-memory-steps',steps.slice().reverse().map(step=>knowledgeStepMarkup(step,id)).join(''));
  }
  function knowledgeStepMarkup(step,aid){
    const base=`/api/agents/${encodeURIComponent(aid)}/evidence/${encodeURIComponent(step.id)}`;
    const links=[
      ['before',step.before_path,'动作前截图'],['before-action',step.has_action_evidence,'动作位置'],['after',step.after_path,'动作后截图']
    ].filter(([,available])=>available).map(([kind,,label])=>`<a class="text-link" href="${base}/${kind}" target="_blank" rel="noopener">${label}</a>`).join('');
    const pending=['pending','uncertain'].includes(step.outcome);
    return `<article class="knowledge-item knowledge-step">
      <header><span class="knowledge-step-id">#${esc(step.id)}</span><h3>${esc(step.screen||'未标注页面')}</h3>
        <time>${dayClock(step.ts)}</time></header>
      <p>${esc(step.observation)}</p>
      <div class="knowledge-step-result"><strong>${esc(step.action?.label||'观察')}</strong><span class="tag muted${pending?' knowledge-pending':''}">${esc(outcomeText(step.outcome,step.note||''))}</span></div>
      <div class="knowledge-meta">${links}<span>引用知识 ${(step.retrieved_ids||[]).length} 条</span>${pending?`<button type="button" class="text-link" data-resolve-step="${esc(step.id)}">核实未确认操作</button>`:''}</div>
    </article>`;
  }
  function knowledgeMarkup(record,aid){
    const imported=record.run_id==='memory-import';
    const sources=imported?[]:record.source_step_ids||[record.source_step].filter(Boolean);
    const evidenceLinks=sources.map(step=>`<a class="text-link" href="/api/agents/${encodeURIComponent(aid)}/evidence/${encodeURIComponent(step)}/after" target="_blank" rel="noopener">来源 #${esc(step)}</a>`).join('');
    return `<details class="knowledge-item knowledge-entry" data-knowledge-record="${esc(record.id)}">
      <summary>${esc(record.title)}</summary><p>${esc(record.body)}</p>
      <div class="knowledge-meta">${imported?'<span>导入记录</span>':evidenceLinks}<button type="button" class="text-link" data-delete-knowledge="${esc(record.id)}">删除记忆</button></div>
    </details>`;
  }
  function groupExperiences(items,renderItem){
    const groups=new Map(Object.keys(memoryCategories).map(category=>[category,[]]));
    groups.set('other',[]);
    for(const item of items)(groups.get(item.category)||groups.get('other')).push(item);
    return [...groups].filter(([,records])=>records.length).map(([category,records])=>`
      <section class="experience-group" data-memory-category="${category}">
        <h3>${memoryCategories[category]||'其他经验'}<span>${records.length} 条</span></h3>
        ${records.map(renderItem).join('')}
      </section>`).join('');
  }
  $('agent-resolve-form').onsubmit=async e=>{e.preventDefault();try{await api(`/api/agents/${resolving.aid}/steps/${resolving.step}/resolve`,{method:'POST',body:JSON.stringify({outcome:$('resolve-outcome').value,reviewer:$('resolve-reviewer').value,reason:$('resolve-reason').value})});$('agent-resolve-dialog').close();if(state.view==='knowledge')await refreshKnowledge(true);toast('设备操作核实结果已记录')}catch(error){$('resolve-error').textContent=error.message}};
  $('knowledge-games').onclick=event=>{
    const button=event.target.closest('[data-knowledge-game]');
    if(!button||button.dataset.knowledgeGame===knowledgeGame)return;
    knowledgeGame=button.dataset.knowledgeGame;
    knowledgeAgent='';
    refreshKnowledge(true);
  };
  $('knowledge-agent').onchange=event=>{knowledgeAgent=event.target.value;refreshKnowledge(true)};
  $('knowledge-refresh').onclick=()=>refreshKnowledge(true);
  $('knowledge-export').onclick=async event=>{
    const button=event.currentTarget,id=knowledgeAgent;
    if(!id||button.disabled)return;
    button.disabled=true;
    try{
      const bundle=await api(`/api/agents/${encodeURIComponent(id)}/memory-export`);
      const url=URL.createObjectURL(new Blob([JSON.stringify(bundle)],{type:'application/json'}));
      const link=document.createElement('a');
      link.href=url;link.download=`${bundle.game.package}-memory.json`;link.click();
      setTimeout(()=>URL.revokeObjectURL(url),1000);
    }catch(error){toast(error.message,true)}finally{button.disabled=false}
  };
  $('knowledge-import').onclick=()=>$('knowledge-import-file').click();
  $('knowledge-import-file').onchange=async event=>{
    const input=event.currentTarget,file=input.files[0],button=$('knowledge-import');
    if(!file||button.disabled)return;
    button.disabled=true;
    try{
      if(file.size>16*1024**2)throw new Error('游戏记忆包超过 16 MiB');
      const result=await api('/api/agents/memory-import',{method:'POST',body:file});
      knowledgeGame=JSON.stringify([result.game.platform,result.game.package]);knowledgeAgent=result.agent;knowledgeQuery='';
      $('knowledge-query').value='';$('knowledge-clear-search').hidden=true;
      await refreshKnowledge(true);
      toast(`已导入 ${result.experiences} 条经验、${result.navigation} 条页面操作记忆，跳过 ${result.skipped} 条已有或已删除记录`);
    }catch(error){toast(error.message,true)}finally{input.value='';button.disabled=false}
  };
  function setKnowledgeView(view){
    for(const name of ['experiences','operations']){
      const active=view===name;
      $(`knowledge-${name}-tab`).setAttribute('aria-pressed',String(active));
      $(`knowledge-${name}`).hidden=!active;
    }
  }
  $('knowledge-experiences-tab').onclick=()=>setKnowledgeView('experiences');
  $('knowledge-operations-tab').onclick=()=>setKnowledgeView('operations');
  $('knowledge-search-form').onsubmit=event=>{
    event.preventDefault();
    knowledgeQuery=$('knowledge-query').value.trim();
    $('knowledge-clear-search').hidden=!knowledgeQuery;
    refreshKnowledge(true);
  };
  $('knowledge-clear-search').onclick=()=>{
    $('knowledge-query').value='';
    $('knowledge-query').focus();
    $('knowledge-search-form').requestSubmit();
  };
  $('knowledge-candidates').onclick=async event=>{
    const button=event.target.closest('[data-delete-knowledge]');
    if(!button||button.disabled||!confirm('删除这条记忆？'))return;
    const id=knowledgeAgent;
    button.disabled=true;
    try{
      await api(`/api/agents/${encodeURIComponent(id)}/knowledge/${encodeURIComponent(button.dataset.deleteKnowledge)}`,{method:'DELETE'});
      if(id===knowledgeAgent)await refreshKnowledge(true);
      toast('记忆已删除');
    }catch(error){toast(error.message,true)}finally{button.disabled=false}
  };
  $('agent-memory-steps').onclick=event=>{
    const button=event.target.closest('[data-resolve-step]');
    if(button)openResolve(knowledgeAgent,Number(button.dataset.resolveStep));
  };
  function renderNavigationMemories(items,aid){
    $('navigation-count').textContent=`${items.length} 条`;
    $('navigation-records').innerHTML=items.map(item=>{
      const evidence=[['before','来源页面'],['after','目标页面']].filter(([kind])=>item[`${kind}_path`]).map(([kind,label])=>{
        const url=`/api/agents/${encodeURIComponent(aid)}/evidence/${item.step_id}/${kind}`;
        return `<a href="${url}" target="_blank" rel="noopener"><img loading="lazy" src="${url}" alt="${label}截图"><small>${label}</small></a>`;
      }).join('');
      return `<article class="navigation-record"><div class="navigation-record-heading"><strong>${esc(item.source_screen)} → ${esc(item.target_screen||'页面变化待标注')}</strong><span>${new Date(item.created*1000).toLocaleString('zh-CN',{hour12:false})}</span></div><p>${esc(item.action.label||item.action.type)} · 落点 ${(item.point_x*100).toFixed(1)}%, ${(item.point_y*100).toFixed(1)}%</p>${evidence?`<div class="navigation-evidence">${evidence}</div>`:''}<div class="knowledge-meta"><span>${evidence?'来源相似度：dHash 距离 '+(item.hash_distance??'按记录匹配'):'无截图证据'}</span><button type="button" class="text-link" data-delete-navigation="${item.id}">删除记忆</button></div></article>`;
    }).join('')||'暂无页面操作记忆。启用插件后，成功进入新页面或打开窗口的操作会记录在这里。';
    $('navigation-records').querySelectorAll('[data-delete-navigation]').forEach(button=>button.onclick=async()=>{if(!confirm('删除这条页面操作记忆？原操作截图仍保留在对话证据中。'))return;button.disabled=true;try{await api(`/api/agents/${encodeURIComponent(aid)}/navigation/${button.dataset.deleteNavigation}`,{method:'DELETE'});await refreshNavigation();toast('页面操作记忆已删除')}catch(error){toast(error.message,true)}finally{button.disabled=false}});
  }
  async function refreshNavigation(){
    const id=$('navigation-agent').value;if(!id){$('navigation-records').textContent='请选择游戏助手';$('navigation-count').textContent='0 条';return}
    try{const data=await api(`/api/agents/${encodeURIComponent(id)}`);renderNavigationMemories(data.navigation_memories||[],id)}catch(error){$('navigation-records').textContent=error.message}
  }
  $('navigation-agent').onchange=refreshNavigation;$('navigation-refresh').onclick=refreshNavigation;
  async function loadManagedPlugins(){
    try{
      pluginCatalog=(await api('/api/agent-plugins')).plugins||[];
      await loadDetectorStatus();
      renderPlugins();renderPluginManager();
    }catch(error){$('plugins-summary').textContent=error.message}
  }
  async function loadDetectorStatus(){
    try{detectorStatus=await api('/api/plugins/detector')}catch{detectorStatus=null}
  }
  function detectorSize(bytes){return `${(Number(bytes||0)/1000000).toFixed(1)} MB`}
  function detectorSummary(){
    if(!detectorStatus)return '正在读取本地检测环境…';
    if(!detectorStatus.available_model)return '请重启工作台服务，以加载 YOLO 模型安装功能';
    if(detectorStatus.status==='installing')return `${detectorStatus.phase||'正在安装'} · ${detectorSize(detectorStatus.downloaded_bytes)} / ${detectorSize(detectorStatus.total_bytes)}`;
    if(detectorStatus.error)return `模型不可用：${detectorStatus.error}`;
    if(detectorStatus.ready)return `${detectorStatus.model.name} · 已安装并通过推理验证`;
    const deps=detectorStatus.deps||{};
    const model=detectorStatus.available_model;
    return `${model?.name||'YOLO 图标检测模型'} · 未安装 · 下载约 ${detectorSize(model?.bytes)}${deps.ok?'':'，同时安装推理依赖'}`;
  }
  function refreshDetectorControls(){
    const installing=detectorBusy||detectorStatus?.status==='installing';
    const label=$('detector-state');if(label)label.textContent=detectorSummary();
    const button=$('detector-install');
    if(button){button.disabled=installing||Boolean(detectorStatus?.ready);button.textContent=installing?'正在安装…':detectorStatus?.ready?'模型已就绪':detectorStatus?.status==='failed'?'重试下载模型':'下载并安装 YOLO 模型'}
    document.querySelectorAll('[data-managed-plugin="region_detect"], [name="agent-plugin"][value="region_detect"]').forEach(input=>{
      input.disabled=installing||(input.name==='agent-plugin'&&Boolean(state.detail&&(state.detail.running||state.detail.planning||state.detail.installing)));
    });
  }
  async function ensureDetectorReady(){
    if(detectorPromise)return detectorPromise;
    detectorPromise=(async()=>{
      try{
        detectorStatus=await api('/api/plugins/detector');
        if(!detectorStatus.available_model)throw new Error('请重启工作台服务，以加载 YOLO 模型安装功能');
        if(detectorStatus.ready)return true;
        if(detectorStatus.status!=='installing'){
          const model=detectorStatus.available_model||{};
          if(!confirm(`启用 YOLO 视觉候选框前必须安装模型。\n\n模型：${model.name||'OmniParser YOLOv8 图标检测模型'}\n下载大小：约 ${detectorSize(model.bytes)}\n来源：Hugging Face onnx-community\n缺少推理依赖时会一并安装。\n\n确认后开始下载，校验成功后才可开启插件。`))return false;
          detectorBusy=true;refreshDetectorControls();
          detectorStatus=await api('/api/plugins/detector/install',{method:'POST',body:JSON.stringify({accepted:true})});
        }
        detectorBusy=true;refreshDetectorControls();
        while(detectorStatus.status==='installing'){
          await new Promise(resolve=>setTimeout(resolve,700));
          detectorStatus=await api('/api/plugins/detector');refreshDetectorControls();
        }
        if(!detectorStatus.ready)throw new Error(detectorStatus.error||'YOLO 模型安装未完成，请重试');
        toast('YOLO 模型已安装并通过验证');return true;
      }catch(error){toast(error.message,true);return false}
      finally{detectorBusy=false;refreshDetectorControls()}
    })();
    try{return await detectorPromise}finally{detectorPromise=null}
  }
  function renderPluginManager(){
    const root=$('plugins-catalog');if(!root)return;
    root.innerHTML=pluginCatalog.map(item=>`<article class="plugin-manager-row"><div class="plugin-manager-main"><div><h3>${esc(item.name)}</h3><p>${esc(item.description)}</p><span class="plugin-capabilities">${item.capabilities.map(esc).join(' · ')||'无额外能力'}</span>${item.id==='region_detect'?`<div class="plugin-detector"><span class="plugin-detector-state" id="detector-state">${esc(detectorSummary())}</span><button type="button" class="button secondary" id="detector-install">下载并安装 YOLO 模型</button></div>`:''}</div><label class="plugin-switch"><span>${item.enabled?'已启用':'已停用'}</span><input type="checkbox" data-managed-plugin="${esc(item.id)}" ${item.enabled?'checked':''} aria-label="${esc(item.name)}"></label></div><details><summary>查看注入规则</summary><pre>${esc(item.instructions||'')}</pre></details></article>`).join('');
    $('plugins-summary').textContent=`${pluginCatalog.filter(item=>item.enabled).length} / ${pluginCatalog.length} 个插件已启用`;
    root.querySelectorAll('[data-managed-plugin]').forEach(input=>input.onchange=async()=>{
      let current=input;
      if(input.dataset.managedPlugin==='region_detect'&&input.checked){
        input.checked=false;if(!await ensureDetectorReady())return;
        current=root.querySelector('[data-managed-plugin="region_detect"]');
        if(!current)return;current.checked=true;
      }
      current.closest('.plugin-manager-row').querySelector('.plugin-switch span').textContent=current.checked?'启用待保存':'停用待保存';$('plugins-summary').textContent='有未保存的更改';
    });
    const install=$('detector-install');
    if(install)install.onclick=async()=>{
      if(!await ensureDetectorReady())return;
      const input=root.querySelector('[data-managed-plugin="region_detect"]');
      if(input){input.checked=true;input.closest('.plugin-manager-row').querySelector('.plugin-switch span').textContent='启用待保存'}
      $('plugins-summary').textContent='模型已就绪，请保存插件配置';
    };
    refreshDetectorControls();
  }
  $('plugins-refresh').onclick=loadManagedPlugins;
  $('plugins-save').onclick=async()=>{
    const button=$('plugins-save');button.disabled=true;
    try{
      const plugins=[...$('plugins-catalog').querySelectorAll('[data-managed-plugin]:checked')].map(input=>input.dataset.managedPlugin);
      if(plugins.includes('region_detect')&&!await ensureDetectorReady())return;
      pluginCatalog=(await api('/api/agent-plugins',{method:'PUT',body:JSON.stringify({plugins})})).plugins;
      renderPlugins();renderPluginManager();document.querySelectorAll('#agent-plugin-list input').forEach(input=>{input.checked=plugins.includes(input.value);input.closest('.plugin-chip')?.classList.toggle('on',input.checked)});
      toast('插件启用配置已保存');
    }catch(error){toast(error.message,true)}finally{button.disabled=false}
  };
  function loadModelRole(){
    const role=$('agent-model-role').value,main=role==='main',config=main?(agentModel.name?agentModel:{...agentModel,...state.model}):(agentModel.roles?.[role]||{inherit:true});
    $('agent-model-dialog-title').textContent=modelRoleNames[role];
    $('agent-model-inherit-label').hidden=main;$('agent-model-inherit').checked=config.inherit!==false;
    $('agent-model-base').value=config.base_url||'';$('agent-model-name').value=config.name||'';$('agent-model-key').value='';
    $('agent-model-key').placeholder=config.has_key?'留空保留此角色的 Key':'填写此角色的 Key';
    $('agent-model-reasoning-effort').value=(!main&&config.inherit!==false?agentModel:config).reasoning_effort||'default';
    const contextSelect=$('agent-model-context-window'),configured=Number(agentModel.context_window||32768);
    const contextWindow=Number.isInteger(configured)&&configured>=1024&&configured<=1000000?configured:32768;
    for(const option of [...contextSelect.options])if(option.dataset.currentContextWindow)option.remove();
    if(![...contextSelect.options].some(option=>Number(option.value)===contextWindow)){
      const option=new Option(`当前配置（${contextWindow.toLocaleString('en-US')} tokens）`,String(contextWindow));
      option.dataset.currentContextWindow='true';
      contextSelect.add(option,[...contextSelect.options].find(item=>Number(item.value)>contextWindow)||null);
    }
    contextSelect.value=String(contextWindow);
    $('agent-model-error').textContent=modelRoleUnavailable(role)?'请手动重启服务以加载此模型配置。':'';syncModelRole();
  }
  function syncModelRole(){
    const main=$('agent-model-role').value==='main',inherited=!main&&$('agent-model-inherit').checked;
    const reasoningSupported=agentModel.reasoning_effort_supported===true;
    $('agent-model-reasoning-effort').disabled=inherited||!reasoningSupported;
    const override=agentModel.roles?.[$('agent-model-role').value];
    const mainConfig=agentModel.name?agentModel:{...agentModel,...state.model};
    $('agent-model-reasoning-effort').value=(main||inherited?mainConfig:override)?.reasoning_effort||'default';
    $('agent-model-reasoning-help').textContent=!reasoningSupported?'当前服务需手动重启后才能调整思考等级。'
      :inherited?'思考等级继承主模型；取消继承后可单独选择。':'模型默认不发送等级参数；可用档位由模型服务决定。保存后用于下次运行。';
    for(const id of ['agent-model-base','agent-model-name','agent-model-key']){$(id).disabled=inherited;if(id!=='agent-model-key')$(id).required=!inherited}
    if(!main){
      $('agent-model-base').value=(inherited?mainConfig.base_url:override?.base_url||mainConfig.base_url)||'';
      $('agent-model-name').value=(inherited?mainConfig.name:override?.name||mainConfig.name)||'';
      $('agent-model-key').value='';
      $('agent-model-key').placeholder=inherited?'继承主模型':override?.has_key?'留空保留此角色的 Key':'填写此角色的 Key';
    }
    $('agent-model-context-window').disabled=!main;$('agent-model-context-window').closest('label').hidden=!main;
  }
  const modelRoleNames={main:'主模型',loop_watchdog:'停滞 watchdog',progress_watchdog:'进度 watchdog',task_planner:'任务脚本规划模型'};
  function modelRoleUnavailable(role){
    return role==='main'?!agentModel.unified:role==='task_planner'&&!agentModel.roles?.task_planner;
  }
  function renderModelOverview(){
    const main=agentModel.name?agentModel:{...agentModel,...state.model};
    for(const role of Object.keys(modelRoleNames)){
      const config=agentModel.roles?.[role],inherited=role!=='main'&&config?.inherit!==false;
      $('model-name-'+role).textContent=(role==='main'||inherited?main:config)?.name||'未配置';
      $('model-status-'+role).textContent=role==='main'?(main.name?'已配置':'待配置'):
        modelRoleUnavailable(role)?'服务待更新':inherited?'继承主模型':'独立配置';
    }
  }
  $('agent-model-inherit').onchange=syncModelRole;
  for(const role of Object.keys(modelRoleNames)){
    $('model-banner-'+role).onclick=()=>{
      $('agent-model-role').value=role;
      loadModelRole();
      $('agent-model-dialog').showModal();
    };
  }
  async function openAgentModel(){
    try{
      const data=await api('/api/agents');agentModel=data.model||agentModel;
      if(agentModel.unified)state.model={base_url:agentModel.base_url,name:agentModel.name,has_key:agentModel.has_key};
      renderModelOverview();
      if(!$('agent-model-overview').open)$('agent-model-overview').showModal();
    }catch(error){toast(error.message,true)}
  }
  $('agent-model-open').onclick=openAgentModel;
  $('agent-model-form').onsubmit=async e=>{
    e.preventDefault();const role=$('agent-model-role').value;
    if(modelRoleUnavailable(role)){$('agent-model-error').textContent='请手动重启服务后保存此模型配置';return}
    const body={base_url:$('agent-model-base').value,name:$('agent-model-name').value,api_key:$('agent-model-key').value};
    if(agentModel.reasoning_effort_supported===true&&(role==='main'||!$('agent-model-inherit').checked))body.reasoning_effort=$('agent-model-reasoning-effort').value;
    if(role==='main')Object.assign(body,{context_window:Number($('agent-model-context-window').value),detector_model:agentModel.detector_model||'',detector_labels:agentModel.detector_labels||''});
    else{
      body.inherit=$('agent-model-inherit').checked;
      if(body.inherit)Object.assign(body,{base_url:agentModel.roles?.[role]?.base_url||'',name:agentModel.roles?.[role]?.name||'',api_key:''});
    }
    const button=e.currentTarget.querySelector('[type="submit"]');button.disabled=true;
    try{
      agentModel=await api(role==='main'?'/api/agent-model':`/api/agent-model/${role}`,{method:'PUT',body:JSON.stringify(body)});
      if(agentModel.unified)state.model={base_url:agentModel.base_url,name:agentModel.name,has_key:agentModel.has_key};
      loadModelRole();renderModelOverview();renderAgent();
      const dialog=$('agent-model-dialog');
      if(dialog.open)dialog.close();
      toast(modelRoleNames[role]+'配置已保存');
    }
    catch(error){$('agent-model-error').textContent=error.message}finally{button.disabled=false}
  };
  document.querySelectorAll('.risk-chip input').forEach(input=>{
    const sync=()=>input.closest('.risk-chip').classList.toggle('on',input.checked);
    input.addEventListener('change',sync);sync();
  });
  window.addEventListener('playops:state',renderAgent);
  window.addEventListener('playops:view',()=>{if(state.view==='knowledge')refreshKnowledge();if(state.view==='plugins'){loadManagedPlugins();loadAgents().then(refreshNavigation).catch(error=>{$('navigation-records').textContent=error.message})}if(state.view==='dashboard')loadConversation()});
  setInterval(()=>{if(state.token&&state.view==='knowledge'&&!document.hidden)refreshKnowledge()},4000);
  setInterval(()=>{if(state.token&&state.view==='dashboard'&&!document.hidden)loadConversation()},2400);
  window.addEventListener('playops:ready',async()=>{try{await loadPluginCatalog();await loadAgents();if(state.view==='plugins'){await loadManagedPlugins();await refreshNavigation()}}catch{}lastSession=null;renderAgent()});
  if(state.token){loadPluginCatalog();loadAgents().then(()=>{lastSession=null;renderAgent()}).catch(()=>{});if(state.view==='knowledge')refreshKnowledge()}
})();
