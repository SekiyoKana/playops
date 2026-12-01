// Device model: one visible "current device", channels are secondary.
// Run with: node tests/test_device_model.cjs
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');

const source = fs.readFileSync('src/slg_agent/static/app.js', 'utf8');
const slice = source.slice(source.indexOf('const deviceStates='), source.indexOf('function renderSidebar'));

function elements() {
  const map = new Map();
  const make = () => ({
    textContent: '', innerHTML: '', hidden: false, title: '', className: '', dataset: {}, open: false,
    classList: { toggle() {}, add() {}, remove() {} },
    style: { setProperty() {}, width: '' },
    setAttribute() {}, getAttribute() { return null; }, querySelectorAll() { return []; },
    querySelector() { return make(); }, closest() { return null; }, showModal() {}, close() {},
  });
  return id => {
    if (!map.has(id)) map.set(id, make());
    return map.get(id);
  };
}

const $ = elements();
const context = vm.createContext({
  $,
  esc: value => String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])),
  icon: () => '<svg></svg>',
  hydrateIcons() {},
  connectionLabel: s => ({ demo: '演示', adb: 'USB (ADB)', lan: 'App', 'android-emulator': 'Android 模拟器' }[s.mode] || s.mode),
  switchSession: async id => { context.__switched = id; },
  deviceGroups: () => context.__groups,
  location: { hash: '' },
  state: { active: 'adb-1', sessions: [] },
  window: {},
});
vm.runInContext(slice, context);
// In a browser `window.playops = {...}` also creates the global; mirror that for the harness.
context.playops = context.window.playops;

const ready = { id: 'adb-1', name: '我的手机', mode: 'adb', serial: 'ABC123', state: 'ready' };
const running = { id: 'adb-2', name: '二手机', mode: 'adb', serial: 'DEF456', state: 'running', running: true };
const agent = { ...running, state: 'agent', execution_mode: 'agent' };
const installing = { ...ready, state: 'installing', installing: true };
const demo = { id: 'demo', name: '演示环境', mode: 'demo', state: 'ready' };
const lan = { ...ready, id: 'lan-1', mode: 'lan', state: 'ready' };

const { sessionState, sessionStateLabel, installBlockReason, runBlockReason } = context.playops || vm.runInContext('({sessionState,sessionStateLabel,installBlockReason,runBlockReason})', context);

assert.equal(sessionState(ready), 'ready');
assert.equal(sessionState(running), 'running');
assert.equal(sessionState(agent), 'agent');
assert.equal(sessionState(installing), 'installing');
assert.equal(sessionStateLabel(running), '任务运行中');
assert.equal(sessionStateLabel(agent), '助手工作');

assert.equal(installBlockReason(ready), '');
assert.match(installBlockReason(running), /停止后/);
assert.match(installBlockReason(installing), /正在安装/);
assert.match(installBlockReason(demo), /演示环境/);
assert.match(installBlockReason(lan), /App 连接/);
// Region overlay maps native boxes into the picture, honouring the stream crop.
const regionRect = context.playops.regionRect;
let rect = regionRect([0.2, 0.2, 0.4, 0.5], [0, 0, 1, 1]);
assert.equal(Math.round(rect.left), 20);
assert.equal(Math.round(rect.top), 20);
assert.equal(Math.round(rect.width), 20);
assert.equal(Math.round(rect.height), 30);
assert.equal(rect.visible, true);
rect = regionRect([0.1, 0.5, 0.3, 0.75], [0, 0.25, 1, 0.75]);
assert.equal(Math.round(rect.top), 50, 'a cropped stream shifts the overlay down');
assert.equal(Math.round(rect.height), 50);
assert.equal(regionRect([0.2, 0.2, 0.2, 0.3], [0, 0, 1, 1]).visible, false, 'zero-width boxes are skipped');
assert.equal(regionRect([1.2, 0.2, 1.4, 0.3], [0, 0, 1, 1]).visible, false, 'boxes outside the picture are clipped away');
// The overlay toggle must say what the local detector produced, and which mode ran.
const hint = context.playops.regionToggleHint;
let info = hint({ candidate_regions: [{}, {}, {}], region_counts: { accessibility: 3, yolo: 0, panel: 0 }, detector_source: 'panel' });
assert.equal(info.text, '识别框 3+0');
assert.match(info.title, /橙色点线=面板/);
assert.match(info.title, /面板启发式/);
info = hint({ candidate_regions: [{}, {}, {}, {}, {}], region_counts: { accessibility: 3, yolo: 2, panel: 0 }, detector_source: 'yolo' });
assert.equal(info.text, '识别框 3+2');
assert.match(info.title, /蓝色虚线=本地 YOLO/);
assert.match(info.title, /YOLO 权重/);
info = hint({ candidate_regions: [{}, {}, {}, {}], region_counts: { accessibility: 3, yolo: 0, panel: 4 }, detector_source: 'panel' });
assert.equal(info.text, '识别框 3+4P', 'panel candidates are marked so they are not mistaken for YOLO');
assert.equal(hint({}).text, '识别框', 'nothing seen yet');
info = hint({ candidate_regions: [{}], region_counts: { accessibility: 1, yolo: 0, panel: 0 }, detector_error: '面板候选检测失败' });
assert.match(info.text, /⚠/);
assert.match(info.title, /本地检测器不可用/);
assert.equal(installBlockReason(null), '尚未选择设备');
assert.match(runBlockReason(installing), /安装/);
assert.equal(runBlockReason(ready), '');

// The switcher lists every saved device once, with its channels only when there are several.
context.state.sessions = [ready, { ...ready, id: 'adb-1-wifi', serial: '10.0.0.5:5555' }, running, demo];
context.__groups = [
  { key: '我的手机', name: '我的手机', sessions: [ready, { ...ready, id: 'adb-1-wifi', serial: '10.0.0.5:5555' }], current: ready, active: true, modes: ['adb'] },
  { key: '二手机', name: '二手机', sessions: [running], current: running, active: false, modes: ['adb'] },
  { key: 'demo', name: '演示环境', sessions: [demo], current: demo, active: false, modes: ['demo'] },
];
context.state.active = 'adb-1';
vm.runInContext('renderDeviceSwitch()', context);
const html = $('device-switch-list').innerHTML;
assert.match(html, /我的手机/);
assert.match(html, /二手机/);
assert.match(html, /任务运行中/);
assert.match(html, /当前设备/);
// one main row per device plus one chip per extra channel: 3 rows + 2 channels
assert.equal((html.match(/data-switch=/g) || []).length, 5);

// The header pill always answers "which device am I on and is it busy".
context.state.sessions = [ready, running];
context.state.active = 'adb-1';
vm.runInContext('renderDevicePill()', context);
assert.equal($('device-pill-name').textContent, '我的手机');
assert.match($('device-pill-state').textContent, /USB \(ADB\) · 空闲/);
assert.equal($('others-running').hidden, false, 'another device is running');
assert.equal($('others-running').textContent, '+1');
assert.match($('others-running').title, /二手机 · 任务运行中/);
assert.match($('device-switch-open').title, /我的手机 · USB \(ADB\) · 空闲/);

context.state.active = 'adb-2';
vm.runInContext('renderDevicePill()', context);
assert.match($('device-pill-state').textContent, /任务运行中/);
assert.match($('device-pill-dot').className, /warning/);
assert.equal($('others-running').hidden, true);

console.log('Device model: derived states, install gating reasons, per-device switcher and busy banner passed');
