const fs=require('node:fs');
const vm=require('node:vm');
const assert=require('node:assert/strict');
const source=fs.readFileSync('src/slg_agent/static/agent.js','utf8');
const section=source.slice(source.indexOf('  async function loadConversation('),source.indexOf('  async function start('));

async function run(){
  const elements=new Map();
  const context=vm.createContext({
    chatAid:'test-agent',conversationVersion:0,chatLoading:false,chatMessages:[],chatSignature:'',
    chatStats:null,chatProfile:null,chatLatestRun:null,chatLatestDeviceRun:null,AbortSignal,
    $:id=>{if(!elements.has(id))elements.set(id,{});return elements.get(id)},
    renderAgent:()=>{},renderChat:()=>{},api:async()=>({}),
  });
  vm.runInContext(section,context);
  const step=(id,outcome='screen_changed')=>({kind:'step',step_id:id,run_id:'run',at:id,outcome,observation:`原始记录 ${id}`});
  const first=Array.from({length:28},(_,i)=>step(i+1));
  context.api=async()=>({messages:first,latest_run:{id:'run'},stats:{steps:28}});
  await context.loadConversation();
  const oldFirst=JSON.stringify(context.chatMessages[0]);
  context.api=async()=>({messages:Array.from({length:28},(_,i)=>step(i+2)),latest_run:{id:'run'},stats:{steps:29}});
  await context.loadConversation();
  assert.equal(context.chatMessages.length,29,'polling must retain already displayed history');
  assert.equal(JSON.stringify(context.chatMessages[0]),oldFirst);
  context.api=async()=>({messages:[step(29,'confirmed')],latest_run:{id:'run'},stats:{steps:29}});
  await context.loadConversation();
  assert.equal(context.chatMessages.length,29);
  assert.equal(context.chatMessages.at(-1).outcome,'confirmed');
  context.api=async()=>({messages:[{kind:'model_output',id:'request-a',run_id:'run',at:29.1,status:'completed'},
    {kind:'model_output',id:'request-b',run_id:'run',at:29.2,status:'completed'}],latest_run:{id:'run'},stats:{steps:29}});
  await context.loadConversation();await context.loadConversation();
  assert.equal(context.chatMessages.filter(m=>m.kind==='model_output').length,2,'same-role responses must retain separate request identities');

  const pending=[];
  context.api=()=>new Promise(resolve=>pending.push(resolve));
  const earlier=context.loadConversation(true);
  const later=context.loadConversation(true);
  pending[1]({messages:[step(29,'not_applied'),step(30)],latest_run:{id:'run'},stats:{steps:30}});
  await later;
  pending[0]({messages:[step(29,'pending')],latest_run:{id:'run'},stats:{steps:29}});
  await earlier;
  assert.equal(context.chatMessages.find(m=>m.step_id===29).outcome,'not_applied');
  assert.equal(context.chatStats.steps,30,'late responses must not restore older state');

  context.api=async()=>({messages:[{...step(31),run_id:'new-run'}],latest_run:{id:'new-run'},
    profile:{history_cleared_at:30.5},stats:{steps:1}});
  await context.loadConversation();
  assert.equal(context.chatMessages.length,1,'a clear in another page must remove retained history');
  assert.equal(context.chatMessages[0].step_id,31);

  context.api=async()=>({messages:[],latest_run:null,stats:{steps:0}});
  await context.loadConversation();
  assert.equal(context.chatMessages.length,0,'cleared history must not be restored by merging');
  console.log('Chat history regression tests passed');
}
run().catch(error=>{console.error(error);process.exitCode=1});
