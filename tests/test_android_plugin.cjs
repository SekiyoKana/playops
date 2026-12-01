const fs=require('node:fs');
const vm=require('node:vm');
const assert=require('node:assert/strict');
const source=fs.readFileSync('src/slg_agent/static/android-plugin.js','utf8');
const pluginCode=source.slice(0,source.indexOf("  const zone=$('apk-dropzone');"))+'})();';
const missing={status:'not_installed',installed:false,progress:0,downloaded_bytes:0,total_bytes:0,
  offline:{supported:true,host:'linux',architecture:'x64',abi:'x86_64'}};
const ready={...missing,status:'ready',installed:true};
const catalogue={packages:[{license_id:'test',license:'terms'}],download_bytes:100,required_free_bytes:12*1024**3,license_digest:'digest'};
const flush=()=>new Promise(resolve=>setImmediate(resolve));

function fixture({catalogError=true,pendingCatalog=false,uploadError=false}={}){
  const elements=new Map(),calls=[],requests=[],timers=[],notices=[];
  let result=missing,failCatalog;
  const element=id=>{
    if(!elements.has(id))elements.set(id,{hidden:false,disabled:false,open:false,checked:false,files:[],textContent:'',
      focus(){this.focused=true},showModal(){this.open=true},close(){this.open=false},removeAttribute(name){delete this[name]},
      reset(){element('android-plugin-emulator-file').files=[];element('android-plugin-image-file').files=[];element('android-plugin-offline-accept').checked=false}});
    return elements.get(id);
  };
  class FormData{
    constructor(){
      this.data=new Map();
      for(const [name,id] of [['emulator','android-plugin-emulator-file'],['image','android-plugin-image-file']]){
        const input=element(id);
        if(!input.disabled)this.data.set(name,input.files[0]);
      }
    }
    set(key,value){this.data.set(key,value)}
    get(key){return this.data.get(key)}
  }
  class XHR{
    constructor(){this.upload={};this.headers={};requests.push(this)}
    open(method,path){this.method=method;this.path=path}
    setRequestHeader(key,value){this.headers[key]=value}
    send(body){
      this.body=body;
      this.upload.onprogress({lengthComputable:true,loaded:50,total:100});
      this.upload.onload();
      this.finish=()=>{
        this.status=uploadError?400:200;
        result=uploadError?{...missing,status:'error',error:'镜像版本不匹配'}:ready;
        this.responseText=JSON.stringify(uploadError?{error:'镜像版本不匹配'}:ready);
        this.onload();
      };
    }
  }
  const context=vm.createContext({
    state:{token:'stale',sessions:[],active:'demo'},$:element,AbortSignal,FormData,XMLHttpRequest:XHR,window:{},
    setInterval:callback=>timers.push(callback),toast:(...args)=>notices.push(args),
    openConnect:(serial,preset)=>calls.push({connect:true,serial,preset,pluginOpen:element('android-plugin-dialog').open}),
    openDeviceCenter:()=>calls.push({manage:true,pluginOpen:element('android-plugin-dialog').open}),
    openSimulator:(...args)=>calls.push({launch:args,pluginOpen:element('android-plugin-dialog').open}),switchSession:()=>{},
    api:async(path,options)=>{
      calls.push({path,options});
      if(path==='/api/bootstrap')return {token:'fresh'};
      if(path==='/api/plugins/android')return structuredClone(result);
      if(path==='/api/plugins/android/catalog'){
        if(pendingCatalog)return new Promise((resolve,reject)=>{failCatalog=reject});
        if(catalogError)throw new Error('Google 仓库连接失败');
        return catalogue;
      }
      if(path==='/api/plugins/android/install')return {...missing,status:'installing'};
      throw new Error('Unexpected request '+path);
    }
  });
  vm.runInContext(pluginCode,context);
  const selectFiles=()=>{
    element('android-plugin-emulator-file').files=[{name:'emulator-linux.zip',size:100}];
    element('android-plugin-image-file').files=[{name:'image.zip',size:100}];
    element('android-plugin-offline-accept').checked=true;
  };
  const submit=()=>element('android-plugin-offline-form').onsubmit({preventDefault(){},currentTarget:element('android-plugin-offline-form')});
  return {element,calls,requests,timers,notices,selectFiles,submit,setResult:value=>{result=value},failCatalog:error=>failCatalog(error)};
}

async function run(){
  {
    const f=fixture();await f.element('android-plugin-open').onclick();await flush();
    assert.equal(f.element('android-plugin-offline').open,false);
    assert.equal(f.element('android-plugin-import').disabled,false);
    assert.equal(f.element('android-plugin-install').disabled,true);
    assert.match(f.element('android-plugin-offline-host').textContent,/Linux.*x64.*x86_64/);
    await f.timers[0]();
    assert.match(f.element('android-plugin-online-error').textContent,/Google 仓库连接失败/);
    f.element('android-plugin-connect').onclick();
    const call=f.calls.find(call=>call.connect);
    assert.equal(call.pluginOpen,false);
    assert.equal(call.preset.name,'安卓模拟器');
  }
  {
    const f=fixture({pendingCatalog:true});await f.element('android-plugin-open').onclick();
    f.selectFiles();const submission=f.submit();await flush();
    assert.equal(f.requests.length,1);
    const xhr=f.requests[0];
    assert.equal(xhr.method,'POST');assert.equal(xhr.path,'/api/plugins/android/import');
    assert.equal(xhr.headers['X-Playops-Token'],'fresh');
    assert.equal(xhr.headers['Content-Type'],undefined);
    assert.equal(xhr.body.get('emulator').name,'emulator-linux.zip');
    assert.equal(xhr.body.get('image').name,'image.zip');assert.equal(xhr.body.get('accepted'),'true');
    assert.equal(f.element('android-plugin-import').disabled,true);
    assert.equal(f.element('android-plugin-emulator-file').disabled,true);
    assert.match(f.element('android-plugin-offline-status').textContent,/校验并安装/);
    await f.submit();assert.equal(f.requests.length,1);
    xhr.finish();await submission;
    assert.equal(f.element('android-plugin-launch').hidden,false);
    assert.equal(f.element('android-plugin-offline').hidden,true);
    assert.equal(f.element('android-plugin-upload-progress').hidden,true);
    f.failCatalog(new Error('late catalogue failure'));await flush();
    assert.equal(f.element('android-plugin-online-error').hidden,true);
    f.element('android-plugin-launch').onclick();
    assert.equal(f.calls.find(call=>call.manage).pluginOpen,false);
    assert.equal(f.element('builtin-simulator-open').focused,true);
    assert.equal(f.calls.some(call=>call.launch),false);
  }
  {
    const f=fixture({uploadError:true});await f.element('android-plugin-open').onclick();await flush();
    f.selectFiles();const submission=f.submit();await flush();f.requests[0].finish();await submission;
    assert.match(f.element('android-plugin-offline-error').textContent,/镜像版本不匹配/);
    assert.equal(f.element('android-plugin-import').disabled,false);
    assert.equal(f.element('android-plugin-emulator-file').disabled,false);
    assert.equal(f.element('android-plugin-emulator-file').files.length,1);
    assert.equal(f.element('android-plugin-launch').hidden,true);
  }
  {
    const f=fixture();await f.element('android-plugin-open').onclick();await flush();
    await f.submit();assert.match(f.element('android-plugin-offline-error').textContent,/ZIP/);
    f.selectFiles();f.element('android-plugin-emulator-file').files[0].size=2*1024**3+1;
    await f.submit();assert.match(f.element('android-plugin-offline-error').textContent,/2 GiB/);
    f.selectFiles();f.element('android-plugin-offline-accept').checked=false;
    await f.submit();assert.match(f.element('android-plugin-offline-error').textContent,/许可条款/);
    assert.equal(f.requests.length,0);
  }
  {
    const f=fixture({catalogError:false});await f.element('android-plugin-open').onclick();await flush();
    f.element('android-plugin-accept').checked=true;f.element('android-plugin-accept').onchange();
    assert.equal(f.element('android-plugin-install').disabled,false);
    await f.element('android-plugin-install').onclick();
    assert.equal(f.element('android-plugin-import').disabled,true);
    assert.equal(f.element('android-plugin-emulator-file').disabled,true);
    assert.equal(JSON.parse(f.calls.find(call=>call.path==='/api/plugins/android/install').options.body).license_digest,'digest');
    await f.submit();assert.equal(f.requests.length,0);
  }
  console.log('Android plugin: offline upload, host guidance, failed and pending catalogue, progress, retry, consent and existing connections passed');
}
run().catch(error=>{console.error(error);process.exitCode=1});
