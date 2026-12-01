const fs=require('node:fs');
const vm=require('node:vm');
const assert=require('node:assert/strict');
const path=require('node:path');
const source=fs.readFileSync('src/slg_agent/static/agent.js','utf8');
const renderers=source.slice(source.indexOf('  function userMessage('),source.indexOf('  async function loadConversation('));
const esc=value=>String(value??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const context=vm.createContext({esc});
vm.runInContext(renderers,context);
const stream={id:'test-1',status:'thinking',revision:1,reasoning:'检查当前截图中的按钮。',reasoning_chars:12,content:''};
const initial=context.modelStreamMarkup('main',stream);
assert.match(initial,/<details[^>]*data-model-thinking="test-1"[^>]*>/);
assert.ok(!initial.includes(' open'));
assert.match(initial,/思考中/);
assert.ok(!initial.includes('model-stream-answer'));
assert.match(context.modelStreamMarkup('main',{...stream,has_input:true}),/data-model-input="test-1"[^>]*>查看模型输入/);
assert.doesNotMatch(initial,/data-model-input=/);
const unsafe=context.modelStreamMarkup('main',{...stream,id:'" onclick="bad()',reasoning:'<img src=x onerror=bad()>',content:'<script>bad()</script>',status:'responding'});
assert.ok(!unsafe.includes('<script>'));
assert.ok(!unsafe.includes('<img'));
assert.match(unsafe,/&quot; onclick=&quot;bad\(\)/);
assert.match(unsafe,/接收正文/);
assert.match(context.modelStreamMarkup('main',{...stream,status:'failed'}),/输出未执行/);
const formatted=context.modelStreamMarkup('main',{...stream,status:'completed',content:JSON.stringify({screen:'主界面',observation:'**入口**可见\n\n- 任务\n- 奖励',action:{type:'tap',label:'打开任务'}})});
assert.match(formatted,/<div class="model-screen-line">主界面<\/div>/);
assert.match(formatted,/建议点击/);
assert.match(formatted,/<strong>入口<\/strong>/);
assert.match(formatted,/<li>奖励<\/li>/);
assert.match(formatted,/原始 JSON/);
assert.match(context.modelStreamMarkup('main',{...stream,content:'{"action":{"type":"timer","seconds":5}}'}),/建议等待/);
assert.equal(context.formatPartialModelJson('{"text":"a,b:[]","action":{'),'{\n  "text": "a,b:[]",\n  "action": {\n    ');
const prefix=context.parseModelJsonPrefix('{"observation":"已回到营地，正在检查');
assert.equal(prefix.value.observation,'已回到营地，正在检查');assert.equal(prefix.complete,false);
const partialAction=context.modelStreamMarkup('main',{...stream,status:'responding',content:'{"observation":"入口可见","action":{"type":"tap","label":"点击任务'});
assert.match(partialAction,/建议点击/);assert.match(partialAction,/<span>点击任务<\/span>/);
assert.ok(!partialAction.includes('<pre data-model-text="content">'));
for(const sample of [
  {observation:'逗号, 引号" 冒号: 括号{} \\ 换行\n末尾',action:{type:'tap',label:'任务',box:[.82,.93,.98,.995]},done:false},
  {experiences:[{title:'付费窗口',body:'加载后需要关闭'}, {title:'任务入口',body:'底部任务按钮'}],amount:-1.2e-3,ok:true,empty:null},
  [{title:'第一项'},{title:'第二项',values:[1,2,false,null]}]
]){
  const text=JSON.stringify(sample);
  for(let i=1;i<=text.length;i++)assert.ok(context.parseModelJsonPrefix(text.slice(0,i)),`valid prefix ${i}: ${text.slice(0,i)}`);
  const parsed=context.parseModelJsonPrefix(text);assert.equal(parsed.complete,true);
  assert.deepEqual(JSON.parse(JSON.stringify(parsed.value)),sample);
}
assert.equal(context.parseModelJsonPrefix('{"text":"已收到\\u4e').value.text,'已收到');
assert.equal(context.parseModelJsonPrefix('{"text":"\\u4e2d').value.text,'中');
assert.equal(context.parseModelJsonPrefix('{"text":"\\ud83d').value.text,'');
assert.equal(context.parseModelJsonPrefix('{"text":"\\ud83d\\ude00').value.text,'😀');
assert.equal(Object.hasOwn(context.parseModelJsonPrefix('{"done":tru').value,'done'),false);
assert.equal(Object.hasOwn(context.parseModelJsonPrefix('{"confidence":0.').value,'confidence'),false);
assert.equal(context.parseModelJsonPrefix('{"x":truegarbage'),null);
assert.equal(context.parseModelJsonPrefix('{"x":"\\z'),null);
const hostile=context.parseModelJsonPrefix('{"__proto__":{"polluted":true},"constructor":"value"}');
assert.equal(Object.getPrototypeOf(hostile.value),null);assert.equal({}.polluted,undefined);
console.log('Model stream markup tests passed');

if(process.argv.includes('--preview')||process.argv.includes('--dom')){
  const root=path.resolve('runtime/verification/model-streaming-ui');
  fs.mkdirSync(root,{recursive:true});
  const baseCss=fs.readFileSync('src/slg_agent/static/style.css','utf8');
  const agentCss=fs.readFileSync('src/slg_agent/static/agent.css','utf8');
  const tests=String.raw`
    const log=document.getElementById('agent-chat-log');
    let chatAid='fixture',chatMessages=[],chatLatestRun=null,chatProfile=null;
    const state={detail:{running:true,execution_mode:'agent',agent:{phase:'模型决策中',model_streams:{}}}};
    const $=id=>document.getElementById(id);
    const emptyChat=()=>'<p>模拟数据，用于验证流式显示。未调用模型或设备。</p>';
    const clock=t=>String(t),dayClock=clock,shorten=(text,length)=>String(text).slice(0,length);
    const actions={tap:'TAP'},risks={navigation:'界面导航'},outcomeText=value=>value;
    let stream={id:'request-1',started_at:1,status:'thinking',revision:1,reasoning:'正在检查当前截图中的可见入口。',reasoning_chars:18,content:''};
    const assert=(ok,label)=>{if(!ok)throw new Error(label)};
    const checks=[];
    function update(){state.detail.agent.model_streams.main={...stream};renderChat()}
    function add(){stream={...stream,revision:stream.revision+1,status:'responding',reasoning:stream.reasoning+'已找到任务入口。',content:'{"screen":"主界面","observation":"任务入口可见"}'};update()}
    try{
      update();
      assert(!log.querySelector('details').open,'默认折叠');checks.push('默认折叠');
      log.querySelector('details').open=true;
      add();
      assert(log.querySelector('details').open,'流式更新保留展开');checks.push('流式更新保留展开');
      const host=log;
      const modelRow=log.querySelector('.model-timeline');
      state.detail.agent.phase='上下文已压缩';renderChat();
      assert(log.querySelector('.model-timeline')===modelRow&&log.querySelector('details').open,'任务更新保留展开');checks.push('任务更新保留展开');
      stream={...stream,status:'completed',revision:3};update();
      const first=log.querySelector('[data-model-request="request-1"]'),firstText=first.textContent;
      stream={...stream,id:'request-2',started_at:2,status:'thinking',revision:1,reasoning:'新请求',content:''};update();
      assert(!log.querySelector('[data-model-thinking="request-2"]').open,'新请求默认折叠');checks.push('新请求默认折叠');
      assert(log.querySelector('[data-model-request="request-1"]')===first&&first.textContent===firstText,'保留上一条响应及节点');checks.push('保留上一条响应及节点');
      const timeline=log.firstElementChild;
      stream={...stream,revision:2,reasoning:'新片段'};update();
      assert(log.firstElementChild===timeline,'不重写历史 DOM');checks.push('不重写历史 DOM');
      stream={...stream,revision:3,content:'{"observation":"已回到营地，正在检查","action":{"type":"tap","label":"点击任务'};update();
      const partial=log.querySelector('[data-model-request="request-2"]');
      assert(partial.querySelector('.model-action-line').textContent.includes('点击任务')&&!partial.querySelector('.model-stream-answer pre'),'未闭合 JSON 直接显示可读字段');checks.push('未闭合 JSON 直接显示可读字段');
      stream={...stream,revision:4,content:JSON.stringify({observation:'已回到营地。'.repeat(30),action:{type:'tap',label:'点击野外入口',risk:'navigation',confidence:.9,box:[.82,.93,.98,.995]},knowledge:[]})};update();
      const compact=log.querySelector('[data-model-request="request-2"]');
      assert(!compact.querySelector('.model-parameters').open&&compact.querySelector('.model-parameters .model-value-inline').textContent==='0.82, 0.93, 0.98, 0.995','参数折叠且坐标单行');checks.push('参数折叠且坐标单行');
      assert(compact.querySelector('.model-text-more')&&!compact.querySelector('.model-text-more').open&&!compact.querySelector('.model-data-group'),'长观察可展开并省略空字段');checks.push('长观察可展开并省略空字段');
      compact.querySelector('.model-text-more').open=true;compact.querySelector('.model-parameters').open=true;
      stream={...stream,revision:5};update();
      assert(log.querySelector('[data-model-request="request-2"] .model-text-more').open&&log.querySelector('[data-model-request="request-2"] .model-parameters').open,'流式更新保留正文和参数展开状态');checks.push('流式更新保留正文和参数展开状态');
      state.detail.agent.model_streams.progress_watchdog={...stream,id:'progress-1',started_at:3,reasoning:'后台进度总结'};renderChat();
      assert(log.querySelectorAll('.model-stream').length===3,'并发角色分开显示');checks.push('并发角色分开显示');
      stream={...stream,revision:6,reasoning:'<img src=x onerror=alert(1)>',content:'<script>alert(1)</scr'+'ipt>'};update();
      assert(!log.querySelector('img,script'),'HTML 转义');checks.push('HTML 转义');
      state.detail.agent.model_streams.stale={id:'request-1',role:'main',started_at:1,revision:0,status:'thinking',reasoning:'过期内容'};renderChat();
      assert(first.textContent===firstText,'过期片段不覆盖完成记录');checks.push('过期片段不覆盖完成记录');
      const saved=[...host.modelRecords.values()].map(item=>({...item,kind:'model_output',at:item.started_at,persisted:true}));
      log.innerHTML='';delete log.modelRecords;chatMessages=saved;state.detail.agent.model_streams={};renderChat();
      assert(log.querySelectorAll('.model-stream').length===3,'刷新后恢复独立历史');checks.push('刷新后恢复独立历史');
      const restored=log;
      restored.modelRecords.set('request-1',{...saved[0],content:'{"summary":"完整响应"}',full_loaded:true});renderChat();
      renderChat();assert(log.querySelector('[data-model-request="request-1"]').textContent.includes('完整响应'),'完整响应不被预览覆盖');checks.push('完整响应不被预览覆盖');
      chatAid='other';chatMessages=[];renderChat();assert(!log.querySelector('.model-stream'),'切换助手隔离记录');checks.push('切换助手隔离记录');
      chatAid='fixture';chatMessages=saved;chatProfile={history_cleared_at:4};renderChat();
      assert(!log.querySelector('.model-stream'),'清空后不恢复旧响应');checks.push('清空后不恢复旧响应');
      chatProfile=null;
      chatMessages=[
        {kind:'run',at:10,run_id:'run',goal:'打开任务'},
        {kind:'model_output',id:'decision',at:11,started_at:11,status:'completed',role:'main',has_input:true,has_input_image:true,content:'{"action":{"type":"tap"}}'},
        {kind:'step',at:12,step_id:7,run_id:'run',screen:'主界面',observation:'任务入口可见',outcome:'screen_changed',has_evidence:true,has_action_evidence:true,action:{type:'tap',label:'打开任务',risk:'navigation',box:[.1,.2,.3,.4]}},
        {kind:'user_message',at:13,message_id:'followup',run_id:'run',status:'applied',content:'查看每日任务'}
      ];
      renderChat();
      assert([...log.children].slice(0,4).map(node=>node.dataset.chatKey).join(',')==='run:run,model:decision,step:7,user_message:followup','时间线按发生时间排列');checks.push('时间线按发生时间排列');
      assert(log.querySelectorAll('.msg-evidence img').length===3&&log.querySelector('.step-call code').textContent==='device.tap','展示三张操作截图及调用');checks.push('展示三张操作截图及调用');
      assert(!log.querySelector('.model-request-details').open&&log.querySelector('.model-request-image').dataset.chatEvidence.endsWith('/decision/input/image'),'模型详情默认折叠且原图可直接打开');checks.push('模型详情默认折叠且原图可直接打开');
      chatMessages=[];chatProfile=null;
      state.detail.agent.model_streams={};stream={id:'preview',status:'responding',revision:1,reasoning:'截图中可见任务按钮。将核对按钮文字与当前目标后再决定操作。',reasoning_chars:30,content:'{"screen":"主界面","observation":"任务入口可见","action":{"type":"tap"'};
      state.detail.agent.phase='接收模型输出';update();
      document.getElementById('checks').textContent='通过 '+checks.length+' 项：'+checks.join('、');
    }catch(error){document.getElementById('checks').textContent='失败：'+error.message;throw error}
    document.getElementById('append').onclick=add;
    document.getElementById('next').onclick=()=>{stream={...stream,id:'request-'+Date.now(),revision:1,status:'thinking',content:'',reasoning:'新请求正在检查当前截图。'};update()};
    document.getElementById('phase').onclick=()=>{state.detail.agent.phase='当前任务状态已更新';renderChat()};
    document.getElementById('narrow').onclick=()=>document.querySelector('main').classList.toggle('narrow');
  `;
  const html=`<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>游戏助手流式显示验证</title><style>${baseCss}\n${agentCss}\nbody{display:block;padding:32px;overflow:auto}main{max-width:680px;margin:auto}main.narrow{width:340px;max-width:100%}h1{font-size:22px;margin-bottom:16px}#checks{display:block;margin:16px 0;font-size:13px;color:var(--lime);overflow-wrap:anywhere}.test-controls{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:20px}.test-controls button{padding:8px;border:1px solid var(--border);color:var(--text);background:var(--surface-2)}#agent-chat-log{height:520px;overflow:auto;border:1px solid var(--border);padding:16px;border-radius:8px}</style><main><h1>游戏助手 · 流式显示验证</h1><output id="checks"></output><div class="test-controls"><button id="append">追加片段</button><button id="phase">更新任务状态</button><button id="next">下一次请求</button><button id="narrow">切换窄屏</button></div><div id="agent-chat-log"></div></main><script>const esc=${esc.toString()};\n${renderers}\n${tests}</script></html>`;
  fs.writeFileSync(path.join(root,'preview.html'),html);
  console.log(path.join(root,'preview.html'));
  if(process.argv.includes('--dom')){
    const {parseHTML}=require('linkedom');
    const {window,document}=parseHTML(html);
    // LinkeDOM does not implement the native reflected details.open property.
    Object.defineProperty(window.HTMLElement.prototype,'open',{
      get(){return this.hasAttribute('open')},
      set(value){if(value)this.setAttribute('open','');else this.removeAttribute('open')}
    });
    const domContext=vm.createContext({document,console});
    for(const script of document.querySelectorAll('script'))vm.runInContext(script.textContent,domContext);
    const result=document.getElementById('checks').textContent;
    assert.match(result,/^通过 20 项/);
    console.log(result);
  }
}
