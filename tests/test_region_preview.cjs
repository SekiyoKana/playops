const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync('src/slg_agent/static/app.js','utf8');
const classes=new Set(),sizes=[];
const phone={classList:{add:name=>classes.add(name),remove:name=>classes.delete(name)}};
const elements=new Map();
const $=id=>{
  if(!elements.has(id))elements.set(id,{hidden:true,innerHTML:'',dataset:{},parentElement:phone,
    setAttribute(){},removeAttribute(name){delete this[name]}});
  return elements.get(id);
};
const context=vm.createContext({$,esc:value=>String(value||''),state:{detail:null},
  localStorage:{getItem:()=>null,setItem(){}},applyDeviceDisplay:(w,h)=>sizes.push([w,h])});
vm.runInContext(source.slice(source.indexOf('function regionRect('),source.indexOf('window.playops=')),context);
const preview=$('region-frame'),layer=$('region-overlay');
const detail={running:true,stream:{width:1080,height:1920,content_box:[0,.25,1,.75]},agent:{
  id:'a'.repeat(32),region_frame:{id:'b'.repeat(32),width:1080,height:1920},
  candidate_regions:[{id:'R1',source:'yolo',box:[.1,.2,.3,.4]}]}};
context.state.detail=detail;
context.renderRegions(detail);
assert.match(preview.src,/\/region-previews\/b{32}\.jpg$/);
assert.equal(preview.hidden,true,'wait for the matching screenshot before showing boxes');
assert.equal(layer.hidden,true);
assert.match(layer.innerHTML,/top:20\.00%/,'source-frame coordinates ignore the live-stream crop');
const firstLoad=preview.onload;
firstLoad();
assert.equal(preview.hidden,false);
assert.equal(layer.hidden,false);
assert.ok(classes.has('region-preview-active'));
assert.deepEqual(sizes.at(-1),[1080,1920]);

const next={...detail,agent:{...detail.agent,region_frame:{id:'c'.repeat(32),width:1920,height:1080}}};
context.state.detail=next;
context.renderRegions(next);
assert.match(preview.src,/c{32}\.jpg$/,'identical boxes still load the new source frame');
assert.equal(preview.hidden,true);
firstLoad();
assert.equal(preview.hidden,true,'an older image callback cannot reveal mismatched boxes');
preview.onload();
assert.equal(preview.hidden,false);
assert.deepEqual(sizes.at(-1),[1920,1080]);
const lateLoad=preview.onload;
context.renderRegions({...next,agent:{...next.agent,candidate_regions:[],region_frame:null}});
assert.equal(preview.hidden,true,'clear the source frame when decision making ends');
assert.equal(layer.hidden,true);
assert.equal(layer.innerHTML,'');
assert.equal(preview.src,undefined);
assert.ok(!classes.has('region-preview-active'));
lateLoad();
assert.equal(preview.hidden,true,'a pending image load cannot restore a cleared preview');

context.renderRegions(next);
preview.onerror();
assert.equal(preview.hidden,true,'a missing screenshot never leaves boxes over live video');
assert.equal(layer.hidden,true);
context.renderRegions(next);
const pendingLoad=preview.onload;
$('region-toggle').onclick();
pendingLoad();
assert.equal(preview.hidden,true,'turning off recognition also cancels pending previews');
$('region-toggle').onclick();
preview.onload();
assert.equal(preview.hidden,false);
context.renderRegions({...next,running:false});
assert.equal(preview.hidden,true,'finished runs cannot retain candidate overlays');
context.renderRegions({...next,agent:{...next.agent,region_frame:null}});
assert.equal(layer.hidden,true,'candidate boxes without their source frame are not rendered');
console.log('Candidate preview: source-frame pairing, pre-action clearing, late loads, errors and toggles passed');
