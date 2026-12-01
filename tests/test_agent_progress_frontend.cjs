const fs=require('node:fs');
const vm=require('node:vm');
const assert=require('node:assert/strict');
const agent=fs.readFileSync('src/slg_agent/static/agent.js','utf8');
const progress=fs.readFileSync('src/slg_agent/static/agent-progress.js','utf8');
const html=fs.readFileSync('src/slg_agent/static/index.html','utf8');
const esc=value=>String(value??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');

async function run(){
  const elements=new Map();
  const $=id=>{
    if(!elements.has(id))elements.set(id,{value:'',open:false,checked:false,disabled:false,textContent:'',innerHTML:'',
      parent:{hidden:false},closest(){return this.parent},querySelectorAll(){return []},showModal(){this.open=true},close(){this.open=false}});
    return elements.get(id);
  };
  const notices=[],requests=[];
  const start=vm.createContext({$,busy:false,chatLatestDeviceRun:null,agentModel:{roles:{}},AbortSignal,JSON,Number,
    selectedPlugins:()=>['mobile_use','timer'],document:{querySelectorAll:()=>[{value:'navigation'}]},
    state:{active:'demo'},api:async(path,options)=>{requests.push({path,body:JSON.parse(options.body)});return {agent:{id:'agent'}}},
    renderAgent:()=>{},loadAgents:async()=>{},poll:async()=>{},loadConversation:async()=>{},toast:message=>notices.push(message)});
  vm.runInContext(agent.slice(agent.indexOf('  async function start('),agent.indexOf("  $('agent-form').onsubmit")),start);
  $('agent-minutes').value='5';$('agent-actions').value='40';$('agent-calls').value='40';$('agent-mode').value='explore';
  await start.start();
  assert.equal(requests[0].body.mode,'explore');assert.ok(requests[0].body.goal.includes('持续探索'));
  start.agentModel={};await start.start();
  assert.equal(requests.length,1);assert.match(notices.at(-1),/手动重启/);

  let data={tasks:[{id:'task',title:'<img src=x onerror=alert(1)>',category:'导航',summary:'已打开设置',status:'completed',
    started:100,finished:105,duration_seconds:5,lookup:{knowledge:[],scripts:[]},operation_count:1,
    operations:[{id:1,ts:101,duration_seconds:1,outcome:'screen_changed',action:{label:'打开设置'},after_path:'after.jpg'}]}],
    report:{created:110,report:{summary:'本周期总结',todos:[{task_id:'task',category:'导航',progress:'已完成',completed_points:[{text:'设置窗口可见',completed_at:105,duration_seconds:5}]}]}},
    scripts:[],stats:{steps:10,navigation:2,documents:3}};
  const ui=vm.createContext({window:{},document:{getElementById:$,hidden:false},esc,Date,Map,encodeURIComponent,
    setInterval:()=>{},confirm:()=>false,api:async()=>data});
  vm.runInContext(progress,ui);
  ui.window.PlayOpsAgentProgress.setContext('a'.repeat(32),{},true);
  $('agent-progress-dialog').open=true;
  await $('agent-progress-refresh').onclick();
  assert.match($('agent-progress-tasks').innerHTML,/&lt;img/);
  assert.ok(!$('agent-progress-tasks').innerHTML.includes('<img'));
  assert.match($('agent-progress-tasks').innerHTML,/设置窗口可见/);
  assert.match($('agent-progress-tasks').innerHTML,/画面发生变化/);
  assert.match($('agent-progress-tasks').innerHTML,/evidence\/1\/after/);
  assert.match($('agent-progress-funnel').textContent,/3 条知识/);
  ui.window.PlayOpsAgentProgress.setContext('a'.repeat(32),{},false);
  await $('agent-progress-refresh').onclick();
  assert.match($('agent-progress-error').textContent,/手动重启/);

  $('agent-model-context-window').options=[{value:'32768',dataset:{}}];
  const models=vm.createContext({$,agentModel:{name:'main',base_url:'https://example.invalid/v1',roles:{progress_watchdog:{inherit:true}}},api:async(path,options)=>{requests.push({path,body:JSON.parse(options.body)});return models.agentModel},renderAgent:()=>{},toast:()=>{}});
  vm.runInContext(agent.slice(agent.indexOf('  function loadModelRole('),agent.indexOf("  document.querySelectorAll('.risk-chip")),models);
  $('agent-model-role').value='progress_watchdog';models.loadModelRole();
  assert.equal($('agent-model-base').disabled,true);
  assert.equal($('agent-model-context-window').disabled,true);
  $('agent-model-inherit').checked=false;models.syncModelRole();
  assert.equal($('agent-model-base').disabled,false);
  $('agent-model-name').value='summary';$('agent-model-base').value='https://other.invalid/v1';
  await $('agent-model-form').onsubmit({preventDefault(){},currentTarget:{querySelector:()=>({disabled:false})}});
  assert.equal(requests.at(-1).path,'/api/agent-model/progress_watchdog');
  assert.equal(requests.at(-1).body.name,'summary');assert.equal(requests.at(-1).body.inherit,false);
  assert.ok(!Object.hasOwn(requests.at(-1).body,'context_window'));
  for(const id of ['agent-mode','agent-progress-dialog','agent-progress-open','agent-model-role','agent-model-inherit'])assert.ok(html.includes(`id="${id}"`));
  console.log('Assistant progress frontend: modes, stale service guard, evidence display, escaping and independent models passed');
}
run().catch(error=>{console.error(error);process.exitCode=1});
