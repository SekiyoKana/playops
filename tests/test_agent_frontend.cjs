const fs=require('node:fs');
const vm=require('node:vm');
const assert=require('node:assert/strict');
const source=fs.readFileSync('src/slg_agent/static/agent.js','utf8');
const html=fs.readFileSync('src/slg_agent/static/index.html','utf8');
const categories={device:'机型',troubleshooting:'故障排除',operation_guide:'操作指南',walkthrough:'攻略',captcha:'反作弊验证码'};
const escape=value=>String(value).replaceAll('<','&lt;');
async function run(){
  const context=vm.createContext({memoryCategories:categories,esc:escape});
  const outcomeContext=vm.createContext({outcomes:{not_applied:'人工确认未执行',confirmed:'人工确认已执行'}});
  vm.runInContext(source.slice(source.indexOf('  function outcomeText('),source.indexOf('  function memoryFor(')),outcomeContext);
  assert.equal(outcomeContext.outcomeText('not_applied','自动核实：客户端明确拒绝命令'),'自动核实未执行');
  assert.equal(outcomeContext.outcomeText('confirmed','自动核实：证据已核对'),'自动核实已执行');
  assert.equal(outcomeContext.outcomeText('not_applied','人工检查'),'人工确认未执行');
  const liveContext=vm.createContext({state:{detail:{agent:{phase:'模型 API 正在重试',api_retry:1,
    api_retry_error:'模型 API 请求超时（180 秒）<test>',observation:'正在整理历史记录'}}},
    esc:escape,shorten:value=>String(value||'')});
  vm.runInContext(source.slice(source.indexOf('  function liveMessage('),source.indexOf('  function renderChat(')),liveContext);
  const retryHTML=liveContext.liveMessage(true);
  assert.match(retryHTML,/请求超时（180 秒）&lt;test>/);
  assert.ok(!retryHTML.includes('正在整理历史记录'));
  liveContext.state.detail.agent.api_retry=0;
  assert.match(liveContext.liveMessage(true),/正在整理历史记录/);
  assert.equal(liveContext.liveMessage(false),'');
  vm.runInContext(source.slice(source.indexOf('  function knowledgeMarkup('),source.indexOf("  $('agent-resolve-form').onsubmit")),context);
  const grouped=context.groupExperiences([
    {category:'device',title:'设备菜单'},{category:'walkthrough',title:'关卡记录'},{category:'old',title:'旧类别'}
  ],item=>`<article>${item.title}</article>`);
  assert.match(grouped,/data-memory-category="device"[\s\S]+设备菜单/);
  assert.match(grouped,/data-memory-category="walkthrough"[\s\S]+关卡记录/);
  assert.match(grouped,/data-memory-category="other"[\s\S]+旧类别/);
  assert.doesNotMatch(grouped,/data-memory-category="troubleshooting"/);
  assert.match(html,/id="agent-clear-history"/);
  assert.match(html,/id="agent-screenshot-file" accept="image\/png,image\/jpeg,image\/webp"/);
  assert.equal((html.match(/id="device-center-title"/g)||[]).length,1);
  assert.doesNotMatch(html,/id="knowledge-review-dialog"/);
  const knowledge=context.knowledgeMarkup({id:'abcd',title:'入口',body:'设置路径',source_step_ids:[11,12]},'agent');
  assert.match(knowledge,/<summary>入口<\/summary>/);
  assert.match(knowledge,/data-delete-knowledge="abcd"/);
  assert.match(knowledge,/evidence\/11\/after/);
  assert.match(knowledge,/evidence\/12\/after/);

  const stats={documents:1,steps:1,runs:1};
  const agents=[
    {id:'one',platform:'android',package:'game.world.cn',game_name:'同名游戏',account:'主账号',stats},
    {id:'two',platform:'android',package:'game.world.cn',game_name:'另一个显示名称',account:'测试账号',stats},
    {id:'three',platform:'android',package:'game.world.global',game_name:'同名游戏',account:'其他账号',stats}
  ];
  const libraryNodes=new Map();
  const libraryElement=id=>{
    if(!libraryNodes.has(id))libraryNodes.set(id,{value:'',querySelectorAll:()=>[],setAttribute(){}});
    return libraryNodes.get(id);
  };
  const requests=new Map(),deletions=[],resolutions=[];
  const library=vm.createContext({
    $:libraryElement,esc:escape,icon:()=>'',memoryCategories:categories,chatAid:'one',agentModel:{},profiles:[],
    agentsRequest:null,knowledgeGame:'',knowledgeAgent:'',knowledgeQuery:'',knowledgeRequest:null,knowledgeKey:'',
    dayClock:()=> '15:30',outcomeText:value=>value,confirm:()=>true,toast:()=>{},openResolve:(...args)=>resolutions.push(args),
    api:(url,options)=>{
      if(url==='/api/agents')return Promise.resolve({agents});
      if(options?.method==='DELETE'){deletions.push(url);return Promise.resolve({})}
      return new Promise(resolve=>requests.set(url,resolve));
    }
  });
  vm.runInContext(source.slice(source.indexOf('  function loadAgents('),source.indexOf('  function renderNavigationMemories(')),library);
  const groups=library.groupKnowledgeGames(agents);
  assert.equal(groups.length,2);
  assert.deepEqual([...groups[0].profiles.map(p=>p.id)],['one','two']);
  assert.equal(groups[1].profiles[0].id,'three');
  const response=title=>({
    stats,candidates:[{id:'doc',category:'walkthrough',title,body:'正文',source_step:7}],knowledge:[],
    steps:[{id:7,screen:title,action:{},outcome:'uncertain',before_path:'before.jpg',after_path:'after.jpg'}]
  });
  const flush=()=>new Promise(resolve=>setImmediate(resolve));
  const first=library.refreshKnowledge();
  await flush();
  assert.match(libraryElement('knowledge-agent').innerHTML,/主账号[\s\S]+测试账号/);
  assert.doesNotMatch(libraryElement('knowledge-agent').innerHTML,/其他账号/);
  libraryElement('knowledge-agent').onchange({target:{value:'two'}});
  await flush();
  requests.get('/api/agents/two?query=')(response('当前账号记录'));
  await flush();
  requests.get('/api/agents/one?query=')(response('过期请求记录'));
  await first;
  assert.match(libraryElement('knowledge-candidates').innerHTML,/当前账号记录/);
  assert.doesNotMatch(libraryElement('knowledge-candidates').innerHTML,/过期请求记录/);
  assert.match(libraryElement('agent-memory-steps').innerHTML,/\/two\/evidence\/7\/after/);
  libraryElement('knowledge-operations-tab').onclick();
  assert.equal(libraryElement('knowledge-experiences').hidden,true);
  assert.equal(libraryElement('knowledge-operations').hidden,false);
  libraryElement('agent-memory-steps').onclick({target:{closest:()=>({dataset:{resolveStep:'7'}})}});
  assert.deepEqual(resolutions,[['two',7]]);
  const deleting=libraryElement('knowledge-candidates').onclick({target:{closest:()=>({dataset:{deleteKnowledge:'doc'}})}});
  await flush();
  assert.deepEqual(deletions,['/api/agents/two/knowledge/doc']);
  requests.get('/api/agents/two?query=')({...response('已删除'),candidates:[]});
  await deleting;
  assert.equal(libraryElement('knowledge-candidates').innerHTML,'');

  let resolveRequest;
  const elements=new Map();
  const element=id=>{if(!elements.has(id))elements.set(id,{value:'old goal'});return elements.get(id)};
  const stale=vm.createContext({
    chatAid:'a'.repeat(32),conversationVersion:0,chatLoading:false,chatMessages:['old'],
    chatStats:null,chatProfile:null,chatLatestRun:{id:'old'},chatLatestDeviceRun:{id:'old'},chatSignature:'old',
    busy:false,AbortSignal,$:element,confirm:()=>true,
    api:()=>new Promise(resolve=>{resolveRequest=resolve}),
    renderAgent:()=>{},renderChat:()=>{},loadAgents:async()=>{},poll:async()=>{},toast:()=>{},
  });
  vm.runInContext(source.slice(source.indexOf('  async function loadConversation('),source.indexOf('  async function start(')),stale);
  const pending=stale.loadConversation();
  stale.conversationVersion++;
  resolveRequest({messages:['stale response'],latest_run:{id:'old'}});
  await pending;
  assert.deepEqual(stale.chatMessages,['old']);
  const calls=[];
  stale.api=async(path,options)=>{calls.push({path,options});return {}};
  stale.loadConversation=async()=>{};
  await element('agent-clear-history').onclick();
  assert.equal(calls[0].options.method,'DELETE');
  assert.match(calls[0].path,/\/conversation$/);
  assert.equal(stale.chatMessages.length,0);
  assert.equal(stale.chatLatestRun,null);
  assert.equal(stale.chatLatestDeviceRun,null);
  assert.equal(element('agent-goal').value,'');
  assert.equal(stale.busy,false);
  const resumeContext=vm.createContext({dayClock:()=> '11:00'});
  vm.runInContext(source.slice(source.indexOf('  function resumeMessage('),source.indexOf('  function questionField(')),resumeContext);
  const resumed=resumeContext.resumeMessage({at:1,goal:'不应重复显示的原用户发言'});
  assert.match(resumed,/继续未完成目标/);
  assert.ok(!resumed.includes('不应重复显示的原用户发言'));
  const smsContext=vm.createContext({esc:escape,clock:()=> '11:00',shorten:value=>value});
  vm.runInContext(source.slice(source.indexOf('  function questionField('),source.indexOf('  function stepMessage(')),smsContext);
  const smsField={id:'sms_code',type:'text',label:'短信验证码',input_kind:'sms_code',max_length:8,required:true};
  const smsForm=smsContext.questionField({step_id:1},smsField,undefined,false);
  assert.match(smsForm,/inputmode="numeric"/);
  assert.match(smsForm,/autocomplete="one-time-code"/);
  const answeredSms=smsContext.questionMessage({step_id:1,action:{fields:[smsField],answer:{sms_code:'042681'}},outcome:'answered'},false);
  assert.ok(!answeredSms.includes('042681'));
  assert.match(answeredSms,/已提供/);
  const identityFields=[
    {id:'real_name',type:'text',label:'真实姓名',input_kind:'real_name',max_length:60,required:true},
    {id:'identity_number',type:'text',label:'身份证号',input_kind:'identity_number',max_length:18,required:true}
  ];
  const identityForm=smsContext.questionField({step_id:2},identityFields[1],undefined,false);
  assert.match(identityForm,/type="password"/);
  assert.match(identityForm,/autocomplete="off"/);
  const answeredIdentity=smsContext.questionMessage({step_id:2,action:{fields:identityFields,
    answer:{real_name:'测试用户',identity_number:'00000000000000000X'}},outcome:'answered'},false);
  assert.ok(!answeredIdentity.includes('测试用户'));
  assert.ok(!answeredIdentity.includes('00000000000000000X'));
  assert.equal((answeredIdentity.match(/已提供/g)||[]).length,2);
  const sent=[],requestPaths=[];
  const startContext=vm.createContext({$:element,busy:false,chatLatestDeviceRun:null,AbortSignal,JSON,Number,crypto:{randomUUID:()=> 'queued-message-id'},
    selectedPlugins:()=>['mobile_use'],document:{querySelectorAll:()=>[{value:'navigation'}]},
    state:{active:'demo'},api:async(path,options)=>{requestPaths.push(path);sent.push(JSON.parse(options.body));return {agent:{id:'agent-id'}}},
    renderAgent:()=>{},loadAgents:async()=>{},poll:async()=>{},loadConversation:async()=>{},toast:()=>{}});
  vm.runInContext(source.slice(source.indexOf('  async function start('),source.indexOf("  $('agent-form').onsubmit")),startContext);
  element('agent-minutes').value='5';element('agent-actions').value='40';element('agent-calls').value='40';
  element('agent-goal').value='输入框中的发言';
  await startContext.start(true,false);
  assert.equal(sent[0].resume,true);
  assert.equal(Object.hasOwn(sent[0],'goal'),false);
  assert.equal(sent[0].goal_mode,true);
  assert.equal(sent[0].inherit_context,true);
  await startContext.start(false,false);
  assert.equal(sent[1].goal,'输入框中的发言');
  assert.equal(element('agent-goal').value,'');
  vm.runInContext(source.slice(source.indexOf('  async function sendFollowup('),source.indexOf('  async function start(')),startContext);
  startContext.state.detail={running:true,execution_mode:'agent'};
  element('agent-goal').value='执行期间的补充';
  await startContext.start();
  assert.match(requestPaths[2],/\/agent\/messages$/);
  assert.equal(sent[2].message,'执行期间的补充');
  assert.equal(sent[2].message_id,'queued-message-id');
  assert.equal(element('agent-goal').value,'');
  const preview=element('agent-screenshot-preview');
  preview.getAttribute=()=>null;preview.removeAttribute=()=>{};
  startContext.agentModel={user_screenshots_supported:true};
  startContext.FileReader=class{readAsDataURL(){this.result='data:image/png;base64,c2NyZWVu';this.onload()}};
  element('agent-screenshot-file').files=[{type:'image/png',size:6,name:'屏幕.png'}];
  Object.defineProperty(element('agent-screenshot-file'),'value',{set(value){if(value==='')this.files=[]}});
  await startContext.sendFollowup();
  assert.equal(sent.at(-1).message,'');
  assert.equal(sent.at(-1).screenshot,'c2NyZWVu');
  assert.equal(element('agent-screenshot-file').files.length,0);
  startContext.api=async()=>{element('agent-goal').value='正在编辑的下一条';return {}};
  element('agent-goal').value='先发送这一条';
  await startContext.sendFollowup();
  assert.equal(element('agent-goal').value,'正在编辑的下一条');
  startContext.api=async()=>{throw new Error('网络失败')};
  element('agent-goal').value='发送失败时保留';
  await startContext.sendFollowup();
  assert.equal(element('agent-goal').value,'发送失败时保留');
  startContext.state.detail=null;
  let invalidRequests=0,openedBudget=0;
  startContext.api=async()=>{invalidRequests++;return {}};
  element('agent-budget-dialog').showModal=()=>openedBudget++;
  for(const [id,value] of [['agent-minutes','0'],['agent-actions','2.5'],['agent-calls','251']]){
    element('agent-minutes').value='5';element('agent-actions').value='40';element('agent-calls').value='40';
    element(id).value=value;await startContext.start();
  }
  assert.equal(invalidRequests,0);assert.equal(openedBudget,3);
  for(const id of ['agent-minutes','agent-actions','agent-calls']){
    assert.match(html,new RegExp(`<input form="agent-form" id="${id}"`));
  }
  assert.equal((html.match(/data-agent-dialog=/g)||[]).length,3);
  const subtaskContext=vm.createContext({actions:{skill:'SKILL'},chatAid:'a'.repeat(32),esc:escape,
    clock:()=> '11:00',dayClock:()=> '11:00',shorten:value=>String(value||''),outcomeText:String});
  vm.runInContext(source.slice(source.indexOf('  function chatEvidenceButton('),source.indexOf('  function liveMessage(')),subtaskContext);
  vm.runInContext(source.slice(source.indexOf('  function formatModelText('),source.indexOf('  function pendingQuestion(')),subtaskContext);
  const taskHTML=subtaskContext.stepMessage({step_id:9,has_evidence:true,action:{type:'skill',skill:'delegate_subtask',
    result:{goal:'进入装备页面',status:'completed',summary:'装备列表可见',usage:{actions:2,model_calls:3},evidence_ids:[7]}}},false);
  assert.match(taskHTML,/验收通过/);
  assert.match(taskHTML,/查看验收截图/);
  assert.match(taskHTML,/evidence\/7\/after/);
  assert.match(taskHTML,/<code>delegate_subtask<\/code>/);
  assert.ok(!taskHTML.includes('任务规划'));
  assert.ok(!taskHTML.includes('target="_blank"'));
  const pendingHTML=subtaskContext.stepMessage({step_id:2,has_before_evidence:true,has_action_evidence:true,
    has_after_evidence:false,action:{type:'tap'},outcome:'pending'},false);
  assert.match(pendingHTML,/<button[^>]+data-chat-evidence="[^"]+\/2\/before"/);
  assert.match(pendingHTML,/\/2\/before-action/);
  assert.doesNotMatch(pendingHTML,/\/2\/after/);
  assert.match(html,/<dialog id="agent-evidence-dialog"/);
  console.log('Assistant frontend tests passed');
}
run().catch(error=>{console.error(error);process.exitCode=1});
