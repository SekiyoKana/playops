const fs=require('node:fs');
const vm=require('node:vm');
const assert=require('node:assert/strict');
const flush=()=>new Promise(resolve=>setImmediate(resolve));
const appSource=fs.readFileSync('src/slg_agent/static/app.js','utf8');
const powerSource=appSource.slice(appSource.indexOf('const simulatorPowerTransitions='),appSource.indexOf('function groupKeyOf('));

function elements(){
  const values=new Map();
  const get=id=>{
    if(!values.has(id))values.set(id,{value:'',innerHTML:'',textContent:'',disabled:false,open:false,events:{},
      addEventListener(name,handler){this.events[name]=handler},querySelector(){return get(id+'-submit')},querySelectorAll(){return []},focus(){this.focused=true},
      showModal(){this.open=true},close(){this.open=false}});
    return values.get(id);
  };
  return get;
}

async function configurationDeletion(){
  const $=elements(),listeners={},calls=[];
  let finish,fail=false;
  const context=vm.createContext({$,state:{adapters:[],selected:new Set(['task']),detail:{adapter_id:'game'}},
    document:{addEventListener:(name,handler)=>{listeners[name]=handler}},encodeURIComponent,
    renderAdapters(){},renderAdapterControls(){},poll:async()=>{},toast(){},
    api:(path,options)=>{calls.push({path,options});return new Promise((resolve,reject)=>{finish=()=>fail?reject(new Error('依赖任务阻止删除')):resolve({adapters:[{id:'game'}]})})}});
  vm.runInContext(fs.readFileSync('src/slg_agent/static/config-management.js','utf8'),context);
  listeners.click({target:{closest:()=>({dataset:{configDelete:'adapter',adapterId:'game'}})}});
  assert.equal($('config-delete-dialog').open,true);
  const pending=$('config-delete-form').onsubmit({preventDefault(){}});
  await $('config-delete-form').onsubmit({preventDefault(){}});
  assert.equal(calls.length,1);assert.equal($('config-delete-confirm').disabled,true);
  assert.equal(calls[0].path,'/api/adapters/game');assert.equal(calls[0].options.method,'DELETE');
  finish();await pending;
  assert.equal($('config-delete-dialog').open,false);
  assert.equal(context.state.selected.has('task'),true);
  fail=true;
  listeners.click({target:{closest:()=>({dataset:{configDelete:'adapter',adapterId:'game'}})}});
  const rejected=$('config-delete-form').onsubmit({preventDefault(){}});finish();await rejected;
  assert.equal($('config-delete-dialog').open,true);
  assert.match($('config-delete-error').textContent,/依赖任务/);
  assert.equal($('config-delete-confirm').disabled,false);
  fail=false;
  listeners.click({target:{closest:()=>({dataset:{configDelete:'task',adapterId:'game',taskId:'task',taskName:'每日奖励'}})}});
  assert.equal($('config-delete-dialog').open,true);
  assert.match($('config-delete-title').textContent,/删除自动化任务/);
  const taskDelete=$('config-delete-form').onsubmit({preventDefault(){}});finish();await taskDelete;
  assert.equal(calls.at(-1).path,'/api/adapters/game/tasks/task');
  assert.equal(calls.at(-1).options.method,'DELETE');
  assert.equal(context.state.selected.has('task'),false);
}

async function simulatorManagement(){
  const $=elements(),calls=[],listeners={},windowListeners={},notices=[];
  let finish,fail=false,installed=false,installerOpened=false;
  const state={token:'test',active:'demo',sessions:[]};
  const session={id:'vm',name:'设备一',avd:'one',account:'one',power_managed:true,power_state:'off'};
  const context=vm.createContext({$,state,Set,JSON,AbortSignal,encodeURIComponent,esc:String,icon:()=>'<svg></svg>',
    connectionLabel:()=>'',sessionState:s=>s.power_state||'ready',sessionStateLabel:()=>'',
    deviceGroups:()=>state.sessions.map(s=>({key:s.id,name:s.name,current:s,sessions:[s],active:s.id===state.active})),
    document:{addEventListener:(name,handler)=>{listeners[name]=handler}},
    window:{addEventListener:(name,handler)=>{windowListeners[name]=handler},playopsOpenAndroidPlugin:async()=>{installerOpened=true}},setInterval(){},toast:(...args)=>notices.push(args),poll:async()=>{},connectStream(){},switchSession:async()=>{},
    api:(path,options)=>{
      if(path==='/api/plugins/android')return Promise.resolve({installed});
      calls.push({path,options});
      if(path.endsWith('/instances')&&!options)return Promise.resolve({instances:[session]});
      return new Promise((resolve,reject)=>{finish=()=>fail?reject(new Error('操作失败')):resolve({...session,power_state:path.endsWith('/power')?JSON.parse(options.body).action:'off'})});
    }});
  vm.runInContext(powerSource,context);
  vm.runInContext(appSource.slice(appSource.indexOf('function renderDevices(){'),appSource.indexOf('function renderAdapters(){')),context);
  vm.runInContext(fs.readFileSync('src/slg_agent/static/managed-simulators.js','utf8'),context);
  $('device-center-dialog').open=true;
  const open=()=> $('builtin-simulator-open').onclick({currentTarget:$('builtin-simulator-open')});
  await open();
  assert.equal(installerOpened,true);
  assert.equal($('builtin-simulator-dialog').open,false);
  installed=true;
  await open();
  assert.equal($('builtin-simulator-dialog').open,true);
  assert.equal($('builtin-simulator-name').focused,true);
  const event={preventDefault(){},currentTarget:$('builtin-simulator-form')};
  await $('builtin-simulator-form').onsubmit(event);
  assert.equal(calls.length,0,'empty creation fields do not submit');
  $('builtin-simulator-name').value='设备一';$('builtin-simulator-account').value='one';
  const pending=$('builtin-simulator-form').onsubmit(event);
  await $('builtin-simulator-form').onsubmit(event);
  assert.equal(calls.length,1);assert.equal(calls[0].options.method,'POST');
  finish();await pending;
  assert.equal(state.sessions[0].power_state,'off');
  assert.equal($('builtin-simulator-dialog').open,false);
  assert.equal(calls.some(call=>call.path.endsWith('/power')),false);
  const markup=()=>$('devices-grid').innerHTML;
  assert.match(markup(),/device-card-footer[^]*data-vm-power="on"/);
  assert.match(markup(),/data-vm-power="on"[^>]*><svg><\/svg><span>开机/);
  assert.match(markup(),/data-vm-power="off"[^>]*disabled/);
  assert.equal((markup().match(/data-vm-power=/g)||[]).length,2);
  const button={dataset:{vmId:'vm',vmPower:'on'}};
  const click={target:{closest:()=>button}};
  const starting=listeners.click(click);
  await listeners.click(click);
  assert.equal(calls.length,2);
  assert.match(markup(),/data-vm-power="on"[^>]*disabled[^>]*><svg><\/svg><span>开机中/);
  assert.equal(JSON.parse(calls[1].options.body).action,'on');
  finish();await starting;
  assert.equal(state.sessions[0].power_state,'on');
  assert.match(markup(),/data-vm-power="off"[^>]*><svg><\/svg><span>关机/);
  await listeners.click(click);assert.equal(calls.length,2,'an already running instance is not booted again');
  button.dataset.vmPower='off';
  state.sessions[0].running=true;await listeners.click(click);
  assert.equal(calls.length,2,'running tasks block power changes');state.sessions[0].running=false;
  const stopping=listeners.click(click);finish();await stopping;
  assert.equal(state.sessions[0].power_state,'off');
  assert.equal(JSON.parse(calls[2].options.body).action,'off');
  button.dataset.vmPower='on';
  fail=true;
  const failed=listeners.click(click);finish();await failed;await flush();
  assert.match($('device-center-error').textContent,/操作失败/);
  assert.ok(notices.some(([message,error])=>error&&message==='操作失败'));
  assert.match(markup(),/data-vm-power="on"[^>]*><svg><\/svg><span>开机/);
  await open();$('builtin-simulator-name').value='设备二';
  const creationFailure=$('builtin-simulator-form').onsubmit(event);finish();await creationFailure;
  assert.equal($('builtin-simulator-dialog').open,true);
  assert.match($('builtin-simulator-error').textContent,/操作失败/);
  assert.equal($('builtin-simulator-form-submit').disabled,false);
  const html=fs.readFileSync('src/slg_agent/static/index.html','utf8');
  assert.equal(html.includes('builtin-simulator-list'),false);
  assert.equal(html.includes('simulator-power-controls'),false);
  assert.match(html,/<dialog id="builtin-simulator-dialog"[^]*?<form id="builtin-simulator-form"/);
  for(const value of [null,{mode:'demo'},{mode:'adb'}])assert.equal(context.simulatorPowerButtons(value),'');
}

(async()=>{await configurationDeletion();await simulatorManagement();console.log('Management frontend: confirmation, deletion results, rejection, creation without boot, explicit power and duplicate submission guards passed')})().catch(error=>{console.error(error);process.exitCode=1});
