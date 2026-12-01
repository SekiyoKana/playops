const fs=require('node:fs');
const vm=require('node:vm');
const assert=require('node:assert/strict');
const {parseHTML}=require('linkedom');
const source=fs.readFileSync('src/slg_agent/static/agent.js','utf8');
const html=fs.readFileSync('src/slg_agent/static/index.html','utf8');
const esc=value=>String(value??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const question={step_id:15,prompt:'请选择服务器并填写备注',fields:[
  {id:'server',type:'select',label:'服务器',required:true,options:[{value:'asia',label:'亚洲'},{value:'eu',label:'欧洲'}]},
  {id:'note',type:'text',label:'备注',required:false},
  {id:'confirm',type:'checkbox',label:'确认',required:false}
]};
const saved=()=>({kind:'step',step_id:15,run_id:'run',at:1,active:true,outcome:'waiting_input',action:{type:'question',...question}});
function fixture(){
  const {document,window}=parseHTML(html);
  for(const dialog of document.querySelectorAll('dialog')){
    Object.defineProperty(dialog,'open',{get(){return this.hasAttribute('open')}});
    dialog.shows=0;
    dialog.showModal=function(){this.setAttribute('open','');this.shows++};
    dialog.close=function(){this.removeAttribute('open')};
  }
  const context=vm.createContext({document,console,esc,Date,Number,JSON,Map,Set,Object,
    $:id=>document.getElementById(id),clock:()=>'',dayClock:()=>'',shorten:v=>String(v??''),
    emptyChat:()=>'',actions:{},risks:{},outcomes:{},outcomeText:v=>v,
    state:{active:'session',detail:{running:true,execution_mode:'agent',agent:{id:'agent',run_id:'run',waiting:15,question}}},
    chatAid:'agent',chatSignature:'',chatMessages:[],chatLatestRun:{id:'run'},chatProfile:null,
    loadConversation:async()=>{},poll:async()=>{},toasts:[],
    FormData:class{
      constructor(form){this.entries=[...form.querySelectorAll('input,select')].filter(e=>e.type!=='checkbox'||e.checked).map(e=>[e.name,e.value||''])}
      get(name){return this.entries.find(([key])=>key===name)?.[1]??null}
      getAll(name){return this.entries.filter(([key])=>key===name).map(([,value])=>value)}
    }
  });
  context.toast=(...args)=>context.toasts.push(args);
  context.api=async()=>({answers:{server:'eu',note:'草稿',confirm:true},active:true});
  vm.runInContext(source.slice(source.indexOf('  function userMessage('),source.indexOf('  async function loadConversation(')),context);
  vm.runInContext(source.slice(source.indexOf('  async function submitQuestion('),source.indexOf("  $('agent-chat-log').addEventListener('click'")),context);
  return {context,document,dialog:document.getElementById('agent-question-dialog'),notice:document.getElementById('agent-question-notice'),window};
}
async function run(){
  const f=fixture(),c=f.context,d=f.dialog;
  c.renderChat();
  assert.equal(d.open,true);assert.equal(d.shows,1);
  assert.equal(f.notice.hidden,false);
  assert.match(d.textContent,/请选择服务器并填写备注/);
  const form=d.querySelector('form'),input=form.querySelector('[name=note]');
  form.querySelector('option[value=eu]').selected=true;
  input.value='草稿';form.querySelector('[name=confirm]').checked=true;
  c.chatMessages=[saved()];
  c.state.detail.agent.phase='等待你的输入';
  c.renderChat();c.renderChat();
  assert.equal(d.querySelector('form'),form);assert.equal(input.value,'草稿');
  assert.equal(form.querySelector('[name=server]').value,'eu');
  assert.equal(form.querySelector('[name=confirm]').checked,true);
  assert.equal(d.shows,1);assert.equal(f.document.querySelectorAll('form[data-question="15"]').length,1);
  d.close();c.renderChat();assert.equal(d.open,false);assert.equal(f.notice.hidden,false);
  f.document.getElementById('agent-question-open').click();assert.equal(d.open,true);assert.equal(d.querySelector('form'),form);
  let resolve,calls=0;
  c.api=async()=>{calls++;return new Promise(r=>resolve=r)};
  const submitted=c.submitQuestion(form);await c.submitQuestion(form);
  assert.equal(calls,1);assert.equal(form.querySelector('button').disabled,true);
  c.renderChat();assert.equal(d.querySelector('form'),form);
  resolve({answers:{server:'eu',note:'草稿'},active:true});await submitted;
  assert.equal(d.open,false);assert.equal(f.notice.hidden,true);
  c.renderChat();assert.equal(d.open,false,'stale session waiting does not reopen answered history');

  const fail=fixture();fail.context.renderChat();
  const failedForm=fail.dialog.querySelector('form');
  failedForm.querySelector('option[value=asia]').selected=true;
  failedForm.querySelector('[name=note]').value='保留内容';
  fail.context.api=async()=>{throw new Error('提交失败')};
  await fail.context.submitQuestion(failedForm);
  assert.equal(fail.dialog.open,true);assert.equal(failedForm.querySelector('button').disabled,false);
  assert.equal(failedForm.querySelector('[name=note]').value,'保留内容');
  assert.equal(failedForm.dataset.submitting,undefined);
  assert.equal(fail.context.toasts.at(-1)[0],'提交失败');
  let failedAttempts=0;fail.context.api=async()=>{failedAttempts++;return {answers:{server:'asia'},active:true}};
  await fail.context.submitQuestion(failedForm);assert.equal(failedAttempts,1);assert.equal(fail.dialog.open,false);

  const switching=fixture();switching.context.renderChat();
  const switchingForm=switching.dialog.querySelector('form');switchingForm.querySelector('option[value=asia]').selected=true;
  let finish;switching.context.api=async()=>new Promise(r=>finish=r);
  const inflight=switching.context.submitQuestion(switchingForm);
  switching.context.chatAid='other';switching.context.chatMessages=[];switching.context.renderChat();
  finish({answers:{server:'asia'},active:true});await inflight;
  assert.equal(switching.context.chatMessages.length,0);assert.equal(switching.dialog.open,false);

  const state=fixture(),s=state.context;
  s.state.detail.agent={id:'agent',run_id:'run'};
  s.chatMessages=[{...saved(),run_id:'old',active:false}];s.renderChat();assert.equal(state.dialog.open,false);
  s.chatMessages=[saved()];s.renderChat();assert.equal(state.dialog.open,true);
  s.state.detail.agent.waiting=null;s.state.detail.agent.question=null;s.renderChat();assert.equal(state.dialog.open,false);
  s.state.detail.agent={id:'agent',run_id:'run',model_streams:{main:{id:'raw',content:JSON.stringify({skill:'ask_user',...question}),status:'responding'}}};
  s.chatMessages=[];s.renderChat();assert.equal(state.dialog.open,false,'raw JSON must never create an actionable question');
  s.state.detail.agent={id:'other',run_id:'run',waiting:15,question};s.renderChat();assert.equal(state.dialog.open,false);
  s.state.detail.agent={id:'agent',run_id:'run',waiting:15,question};s.state.detail.running=false;s.renderChat();assert.equal(state.dialog.open,false);
  s.state.detail.running=true;s.chatMessages=[{...saved(),run_id:'child',actor:'subagent'}];
  const other=state.document.getElementById('agent-model-dialog');other.showModal();
  s.renderChat();assert.equal(state.dialog.open,false);assert.equal(state.notice.hidden,false);
  other.close();s.renderChat();assert.equal(state.dialog.open,true,'delegated question opens after another modal closes');
  console.log('Question frontend tests passed: dialog, drafts, submission, stale state, isolation and delegated input');
}
run().catch(error=>{console.error(error);process.exitCode=1});
