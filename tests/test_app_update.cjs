const fs=require('node:fs');
const vm=require('node:vm');
const assert=require('node:assert/strict');
const source=fs.readFileSync('src/slg_agent/static/app-update.js','utf8');
const appSource=fs.readFileSync('src/slg_agent/static/app.js','utf8');
const css=fs.readFileSync('src/slg_agent/static/style.css','utf8');
const elements=new Map();
const $=id=>{
  if(!elements.has(id))elements.set(id,{textContent:'',innerHTML:'',disabled:false,hidden:false,open:false,
    classList:{toggle(){}},querySelectorAll:()=>[],showModal(){this.open=true}});
  return elements.get(id);
};
let response={client_install:{status:'installed',message:'安装完成'}},calls=[],toasts=[];
const context=vm.createContext({$,window:{},encodeURIComponent,Error,Array,
  api:async(path,options)=>{calls.push({path,options});return response},
  esc:String,toast:(message,bad)=>toasts.push({message,bad})});
vm.runInContext(source,context);
async function run(){
  const snapshot={latest:{versionName:'1.3.0'}};
  const device={id:'session:emulator',name:'内置 Android 模拟器',needsUpdate:true,
    adbSessionId:'emulator-session',adbSerial:'',capabilities:[]};
  context.window.openAppUpdate(device,snapshot);
  assert.equal($('app-update-adb-current').hidden,false);
  await $('app-update-adb-current').onclick();
  assert.equal(calls[0].path,'/api/sessions/emulator-session/client');
  assert.equal(calls[0].options.method,'POST');
  assert.equal(calls[0].options.body,undefined);
  assert.equal($('app-update-status').textContent,'安装完成');
  assert.equal($('app-update-adb-current').disabled,false);
  response={client_install:{status:'error',message:'设备连接已断开'}};
  toasts=[];
  await $('app-update-adb-current').onclick();
  assert.equal($('app-update-status').textContent,'设备连接已断开');
  assert.equal(toasts.length,0,'failed installation must not show a success toast');
  calls=[];response={status:'installed',message:'ADB 完成'};
  context.window.openAppUpdate({...device,adbSessionId:'',adbSerial:'emulator-5562'},snapshot);
  await $('app-update-adb-current').onclick();
  assert.equal(calls[0].path,'/api/client/install');
  assert.deepEqual(JSON.parse(calls[0].options.body),{serial:'emulator-5562'});
  context.window.openAppUpdate({...device,adbSessionId:''},snapshot);
  assert.equal($('app-update-adb-current').hidden,true);
  // Exercise the actual device-card handler that creates the modal target.
  const handlerSource=appSource.slice(appSource.indexOf("  $('devices-grid').querySelectorAll('[data-update-app]')"),appSource.indexOf('\nfunction renderAdapters'));
  const button={dataset:{updateApp:'emulator-group'}};
  const group={key:'emulator-group',name:'内置模拟器',sessions:[{id:'emulator-session',mode:'android-emulator',serial:'PlayOps_Builtin_35'}]};
  let opened;
  const handlerContext=vm.createContext({$:id=>id==='reset-demo'?null:({querySelectorAll:()=>[button]}),
    deviceGroups:()=>[group],api:async()=>snapshot,
    window:{openAppUpdate:(device)=>{opened=device}},toast:()=>{}});
  vm.runInContext(`function bind(){${handlerSource}\nbind();`,handlerContext);
  await button.onclick();
  assert.equal(opened.adbSessionId,'emulator-session');
  assert.equal(opened.adbSerial,'');
  assert.equal(opened.serial,'');
  assert.match(css,/#app-update-dialog\{width:780px\}/);
  assert.match(css,/@media\(max-width:640px\)\{\.app-update-grid\{grid-template-columns:1fr\}\}/);
  console.log('App update: emulator session routing, failure reporting, ADB fallback and responsive width passed');
}
run().catch(error=>{console.error(error);process.exitCode=1});
