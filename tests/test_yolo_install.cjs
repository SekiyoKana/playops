const fs=require('node:fs');
const vm=require('node:vm');
const assert=require('node:assert/strict');
const source=fs.readFileSync('src/slg_agent/static/agent.js','utf8');
const code=source.slice(source.indexOf('  function detectorSize('),source.indexOf('  function renderPluginManager('));
const missing={ready:false,status:'not_installed',deps:{ok:true},available_model:{name:'OmniParser YOLOv8 图标检测模型',bytes:12136163}};
const ready={...missing,ready:true,status:'ready',model:{name:'OmniParser YOLOv8 图标检测模型'}};
function fixture(accepted,responses){
  const calls=[],notices=[],elements=new Map();
  const checkbox={name:'agent-plugin',checked:false,disabled:false};
  const context=vm.createContext({
    detectorStatus:null,detectorBusy:false,detectorPromise:null,state:{detail:{running:false}},
    $:id=>{if(!elements.has(id))elements.set(id,{});return elements.get(id)},
    document:{querySelectorAll:()=>[checkbox]},setTimeout:callback=>callback(),
    confirm:message=>{calls.push({confirm:message});return accepted},toast:(...args)=>notices.push(args),
    api:async(path,options)=>{
      calls.push({path,options});
      const response=responses.shift();
      if(response instanceof Error)throw response;
      assert.ok(response,'Unexpected extra API request');
      return structuredClone(response);
    }
  });
  vm.runInContext(code,context);
  return {context,calls,notices,elements,checkbox};
}
async function run(){
  {
    const f=fixture(true,[{ready:false,deps:{ok:true}}]);
    assert.equal(await f.context.ensureDetectorReady(),false);
    assert.equal(f.calls.some(c=>c.confirm||c.options?.method==='POST'),false);
    assert.ok(f.notices.some(n=>n[0].includes('请重启工作台服务')));
  }
  {
    const f=fixture(false,[missing]);
    assert.equal(await f.context.ensureDetectorReady(),false);
    assert.equal(f.calls.filter(c=>c.path).length,1);
    assert.equal(f.calls.some(c=>c.options?.method==='POST'),false);
    assert.equal(f.checkbox.checked,false);
    const prompt=f.calls.find(c=>c.confirm).confirm;
    assert.match(prompt,/必须安装模型/);
    assert.match(prompt,/12\.1 MB/);
    assert.match(prompt,/OmniParser/);
    assert.equal(f.context.detectorBusy,false);
  }
  {
    const installing={...missing,status:'installing',downloaded_bytes:0,total_bytes:12136163};
    const f=fixture(true,[missing,installing,{...installing,downloaded_bytes:6000000},ready]);
    const first=f.context.ensureDetectorReady();
    const second=f.context.ensureDetectorReady();
    assert.deepEqual(await Promise.all([first,second]),[true,true]);
    assert.equal(f.calls.filter(c=>c.confirm).length,1);
    const posts=f.calls.filter(c=>c.options?.method==='POST');
    assert.equal(posts.length,1);
    assert.equal(JSON.parse(posts[0].options.body).accepted,true);
    assert.equal(f.elements.get('detector-install').textContent,'模型已就绪');
    assert.equal(f.context.detectorBusy,false);
  }
  {
    const f=fixture(true,[missing,{...missing,status:'failed',error:'下载失败'}]);
    assert.equal(await f.context.ensureDetectorReady(),false);
    assert.equal(f.checkbox.checked,false);
    assert.equal(f.elements.get('detector-install').textContent,'重试下载模型');
    assert.ok(f.notices.some(n=>n[0]==='下载失败'&&n[1]===true));
    assert.equal(f.context.detectorPromise,null);
  }
  {
    const f=fixture(false,[ready]);
    assert.equal(await f.context.ensureDetectorReady(),true);
    assert.equal(f.calls.some(c=>c.confirm),false);
    assert.equal(f.calls.some(c=>c.options?.method==='POST'),false);
  }
  {
    const f=fixture(false,[{...missing,status:'installing'},ready]);
    assert.equal(await f.context.ensureDetectorReady(),true);
    assert.equal(f.calls.some(c=>c.confirm),false);
    assert.equal(f.calls.some(c=>c.options?.method==='POST'),false);
  }
  {
    let finishInstall;
    const makeInput=()=>{
      const label={textContent:'已停用'};
      return {dataset:{managedPlugin:'region_detect'},checked:true,label,
        closest:()=>({querySelector:()=>label})};
    };
    const original=makeInput();
    let current=original;
    const summary={};
    const root={querySelectorAll:()=>[original],querySelector:()=>current};
    const context=vm.createContext({
      pluginCatalog:[],esc:value=>value,detectorSummary:()=>'',refreshDetectorControls:()=>{},
      $:id=>id==='plugins-catalog'?root:id==='plugins-summary'?summary:null,
      ensureDetectorReady:()=>new Promise(resolve=>{finishInstall=resolve}),
    });
    vm.runInContext(source.slice(source.indexOf('  function renderPluginManager('),source.indexOf("  $('plugins-refresh').onclick=")),context);
    context.renderPluginManager();
    const change=original.onchange();
    assert.equal(original.checked,false);
    current=makeInput();current.checked=false;
    finishInstall(true);await change;
    assert.equal(current.checked,true);
    assert.equal(current.label.textContent,'启用待保存');
    assert.equal(original.checked,false);
    assert.equal(original.label.textContent,'已停用');
  }
  assert.match(source,/data\.plugins\.includes\('region_detect'\).*ensureDetectorReady/);
  assert.match(source,/input\.dataset\.managedPlugin==='region_detect'.*input\.checked/);
  assert.match(source,/input\.value==='region_detect'.*input\.checked/);
  console.log('YOLO install: consent, cancellation, progress, retry, shared downloads and readiness gating passed');
}
run().catch(error=>{console.error(error);process.exitCode=1});
