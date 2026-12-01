const fs=require('node:fs');
const vm=require('node:vm');
const assert=require('node:assert/strict');
const source=fs.readFileSync('src/slg_agent/static/app.js','utf8');
const apiSource=source.slice(source.indexOf('async function api('),source.indexOf('\nfunction setView'));
async function run(){
  const calls=[];
  const queue=[{status:403,data:{code:'token_expired',error:'expired'}},{status:200,data:{token:'fresh'}},{status:200,data:{status:'installing'}}];
  const context=vm.createContext({state:{token:'stale'},AbortSignal,fetch:async(path,options)=>{
    calls.push({path,options});const item=queue.shift();return {status:item.status,ok:item.status===200,json:async()=>item.data};
  }});
  vm.runInContext(apiSource,context);
  const result=await context.api('/api/plugins/android/install',{method:'POST',body:'{"accepted":true}'});
  assert.equal(result.status,'installing');assert.equal(calls.length,3);
  assert.equal(calls[0].options.headers['X-Playops-Token'],'stale');
  assert.equal(calls[1].path,'/api/bootstrap');
  assert.equal(calls[2].options.headers['X-Playops-Token'],'fresh');
  assert.equal(calls[2].options.body,calls[0].options.body);
  let count=0;
  context.fetch=async()=>{count++;return {status:403,ok:false,json:async()=>({error:'invalid origin'})}};
  await assert.rejects(()=>context.api('/api/test',{method:'POST'}),/invalid origin/);
  assert.equal(count,1);
  context.fetch=async path=>({status:path==='/api/bootstrap'?200:403,ok:path==='/api/bootstrap',json:async()=>path==='/api/bootstrap'?{token:'fresh'}:{code:'token_expired',error:'expired'}});
  await assert.rejects(()=>context.api('/api/test',{method:'POST'}),/expired/);
  console.log('Frontend API: expired token refresh, single retry, request body preservation and origin rejection passed');
}
run().catch(e=>{console.error(e);process.exitCode=1});
