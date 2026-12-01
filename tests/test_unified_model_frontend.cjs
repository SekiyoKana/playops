const fs=require('node:fs');
const vm=require('node:vm');
const assert=require('node:assert/strict');
const source=fs.readFileSync('src/slg_agent/static/agent.js','utf8');
const app=fs.readFileSync('src/slg_agent/static/app.js','utf8');
const html=fs.readFileSync('src/slg_agent/static/index.html','utf8');

async function run(){
  const elements=new Map();
  const $=id=>{if(['agent-detector-model','agent-detector-labels'].includes(id))return null;if(!elements.has(id))elements.set(id,{value:'',checked:false,disabled:false,hidden:false,textContent:'',
    parent:{hidden:false},closest(){return this.parent},showModal(){this.open=true}});return elements.get(id)};
  const selectMarkup=html.match(/<select id="agent-model-context-window"[^>]*>([\s\S]*?)<\/select>/);
  assert.ok(selectMarkup,'context length must be a select');
  assert.ok(!/<input[^>]*id="agent-model-context-window"/.test(html));
  const values=[...selectMarkup[1].matchAll(/value="(\d+)"/g)].map(match=>Number(match[1]));
  assert.deepEqual(values,[1024,2048,4096,8192,16384,32768,65536,131072,262144,524288,1000000]);
  assert.match(html,/历史文本估算达到所选窗口的 75%/);
  const reasoningMarkup=html.match(/<select id="agent-model-reasoning-effort"[^>]*>([\s\S]*?)<\/select>/);
  assert.ok(reasoningMarkup,'reasoning effort must be selectable');
  assert.deepEqual([...reasoningMarkup[1].matchAll(/value="([a-z]+)"/g)].map(match=>match[1]),
    ['default','none','minimal','low','medium','high','xhigh','max']);
  class Option{
    constructor(text,value){this.text=text;this.value=value;this.dataset={}}
    remove(){const options=$('agent-model-context-window').options;options.splice(options.indexOf(this),1)}
  }
  const contextSelect=$('agent-model-context-window');
  contextSelect.options=values.map(value=>new Option('',String(value)));
  contextSelect.add=function(option,before){const index=this.options.indexOf(before);this.options.splice(index<0?this.options.length:index,0,option)};
  const requests=[];
  const context=vm.createContext({$,Option,state:{model:{base_url:'https://legacy.invalid/v1',name:'legacy',has_key:true}},
    agentModel:{context_window:8192,detector_model:'/models/existing.onnx',detector_labels:'icon,button',roles:{}},api:async(path,options)=>{
      requests.push({path,options});return {unified:true,base_url:'https://shared.invalid/v1',name:'shared',has_key:true,
        context_window:JSON.parse(options.body).context_window,reasoning_effort_supported:true,
        reasoning_effort:JSON.parse(options.body).reasoning_effort,roles:{}};
    },renderAgent:()=>{},toast:()=>{}});
  vm.runInContext(source.slice(source.indexOf('  function loadModelRole('),source.indexOf("  document.querySelectorAll('.risk-chip")),context);
  $('agent-model-role').value='main';context.loadModelRole();
  assert.equal($('agent-model-name').value,'legacy');
  assert.equal($('agent-model-base').value,'https://legacy.invalid/v1');
  assert.equal(contextSelect.value,'8192');
  assert.equal($('agent-model-key').value,'');
  assert.equal($('agent-model-reasoning-effort').value,'default');
  assert.equal($('agent-model-reasoning-effort').disabled,true);
  assert.match($('agent-model-reasoning-help').textContent,/手动重启/);
  const submit={preventDefault(){},currentTarget:{querySelector:()=>({disabled:false})}};
  await $('agent-model-form').onsubmit(submit);
  assert.equal(requests.length,0);
  assert.match($('agent-model-error').textContent,/手动重启/);
  context.agentModel={...context.agentModel,unified:true,base_url:'https://shared.invalid/v1',name:'shared',has_key:true,
    reasoning_effort_supported:true,reasoning_effort:'high'};
  context.loadModelRole();
  assert.equal($('agent-model-reasoning-effort').value,'high');
  assert.equal($('agent-model-reasoning-effort').disabled,false);
  $('agent-model-reasoning-effort').value='max';
  contextSelect.value='1000000';
  await $('agent-model-form').onsubmit(submit);
  assert.equal(requests[0].path,'/api/agent-model');
  assert.equal(JSON.parse(requests[0].options.body).api_key,'');
  assert.equal(JSON.parse(requests[0].options.body).context_window,1000000);
  assert.equal(JSON.parse(requests[0].options.body).reasoning_effort,'max');
  assert.equal(JSON.parse(requests[0].options.body).detector_model,'/models/existing.onnx');
  assert.equal(JSON.parse(requests[0].options.body).detector_labels,'icon,button');
  assert.equal($('agent-model-reasoning-effort').value,'max');
  assert.equal(contextSelect.value,'1000000');
  assert.equal(context.state.model.name,'shared');
  assert.equal($('agent-model-error').textContent,'');
  context.agentModel.context_window=200000;context.loadModelRole();
  assert.equal(contextSelect.value,'200000','legacy custom values remain selected without rounding');
  assert.equal(contextSelect.options.filter(option=>option.dataset.currentContextWindow).length,1);
  assert.deepEqual(contextSelect.options.map(option=>Number(option.value)),[...values,200000].sort((a,b)=>a-b));
  context.loadModelRole();
  assert.equal(contextSelect.options.filter(option=>option.dataset.currentContextWindow).length,1);
  context.agentModel.context_window=131072;context.loadModelRole();
  assert.equal(contextSelect.value,'131072');
  assert.equal(contextSelect.options.filter(option=>option.dataset.currentContextWindow).length,0);
  $('agent-model-role').value='loop_watchdog';context.loadModelRole();
  assert.equal($('agent-model-reasoning-effort').value,'max');
  assert.equal($('agent-model-reasoning-effort').disabled,true);
  assert.equal(contextSelect.disabled,true);
  assert.equal(contextSelect.parent.hidden,true);
  $('agent-model-role').value='main';context.loadModelRole();
  assert.equal(contextSelect.disabled,false);
  assert.equal(contextSelect.parent.hidden,false);
  context.agentModel.roles.progress_watchdog={inherit:false,base_url:'https://watchdog.invalid/v1',name:'watchdog',reasoning_effort:'low'};
  $('agent-model-role').value='progress_watchdog';context.loadModelRole();
  assert.equal($('agent-model-reasoning-effort').value,'low');
  assert.equal($('agent-model-reasoning-effort').disabled,false);
  $('agent-model-reasoning-effort').value='none';
  context.api=async(path,options)=>{
    requests.push({path,options});
    return {...context.agentModel,roles:{...context.agentModel.roles,
      progress_watchdog:{...context.agentModel.roles.progress_watchdog,...JSON.parse(options.body)}}};
  };
  await $('agent-model-form').onsubmit(submit);
  assert.equal(requests.at(-1).path,'/api/agent-model/progress_watchdog');
  assert.equal(JSON.parse(requests.at(-1).options.body).reasoning_effort,'none');
  assert.equal(context.agentModel.reasoning_effort,'max');
  assert.equal($('agent-model-reasoning-effort').value,'none');
  $('agent-model-inherit').checked=true;context.syncModelRole();
  assert.equal($('agent-model-reasoning-effort').disabled,true);
  assert.equal($('agent-model-reasoning-effort').value,'max');
  await $('agent-model-form').onsubmit(submit);
  assert.equal(Object.hasOwn(JSON.parse(requests.at(-1).options.body),'reasoning_effort'),false);
  assert.equal(context.agentModel.roles.progress_watchdog.reasoning_effort,'none');
  $('agent-model-role').value='main';context.loadModelRole();
  assert.equal($('agent-model-reasoning-effort').value,'max');
  context.agentModel.roles.task_planner={inherit:true};
  context.renderModelOverview();
  for(const role of ['main','loop_watchdog','progress_watchdog','task_planner']){
    assert.ok(html.includes(`id="model-banner-${role}"`));
  }
  assert.equal($('model-name-task_planner').textContent,'shared');
  assert.equal($('model-status-task_planner').textContent,'继承主模型');
  $('model-banner-task_planner').onclick();
  assert.equal($('agent-model-dialog').open,true);
  assert.equal($('agent-model-dialog-title').textContent,'任务脚本规划模型');
  assert.equal($('agent-model-name').disabled,true);
  assert.equal($('agent-model-name').value,'shared');
  assert.ok(!html.includes('id="model-form"'));
  assert.ok(!html.includes('id="model-base-url"'));
  assert.ok(!app.includes("$('model-form')"));
  assert.ok(!app.includes('updateModelUI'));
  assert.ok(html.includes('id="adb-runtime-status"'));
  assert.ok(html.includes('统一模型配置'));
  assert.equal((html.match(/id="agent-model-form"/g)||[]).length,1);
  assert.ok(!html.includes('agent-detector-model'));
  assert.ok(!html.includes('agent-detector-labels'));
  assert.ok(!html.includes('可选 YOLO ONNX 模型路径'));
  assert.ok(!html.includes('YOLO 类别名称'));
  let opened=0;
  const planner=vm.createContext({busy:false,state:{detail:{tasks:[{id:'task'}]},model:{}},agentModel:{},
    openAgentModel:async()=>{opened++},toast:()=>{}});
  vm.runInContext(source.slice(source.indexOf('  async function planTasks('),source.indexOf("  $('agent-skill-plan').onclick")),planner);
  await planner.planTasks();
  assert.equal(opened,1);
  console.log('Unified model frontend: single form, legacy values, restart guard, state synchronization and planning entry passed');
}
run().catch(error=>{console.error(error);process.exitCode=1});
