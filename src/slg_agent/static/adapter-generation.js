(() => {
  const dialog = $('adapter-generation-dialog');
  const form = $('adapter-generation-form');
  const title = $('adapter-generation-name');
  const status = $('adapter-generation-status');
  const start = $('adapter-generation-start');
  const stop = $('adapter-generation-stop');
  const tasks = $('adapter-generation-tasks');
  const game = $('adapter-generation-game');
  let session, job, timer, request = 0, busy = false, supported = false;

  function endpoint(suffix = '') {
    return `/api/sessions/${encodeURIComponent(session)}/adapter-generation${suffix}`;
  }

  function render() {
    const running = job?.status === 'running';
    const current = dialog.open && session === state.active;
    start.disabled = !current || !supported || busy || running;
    title.disabled = busy || running;
    stop.hidden = !running || !job?.automatic;
    stop.disabled = !current || busy || job?.stage === '正在停止生成';
    tasks.hidden = job?.status !== 'published';
    if (job?.game) game.textContent = job.game;
    const cases = job?.report?.replay?.length;
    const schedule = job?.status === 'published' && job.schedule_source === 'local'
      ? ' · 本地每日周期 Asia/Shanghai 00:00' : '';
    status.textContent = job && !supported ? '当前服务版本尚未加载自动生成接口'
      : (job?.stage || '') + (cases ? ` · ${cases} 个起始状态通过` : '') + schedule;
  }

  async function showPublished() {
    const catalog = await api('/api/adapters');
    state.adapters = catalog.adapters;
    if (state.view === 'adapters') renderAdapters();
    state.selected.clear();
    state.detail = null;
    await poll(true);
  }

  async function refresh() {
    if (!dialog.open || !session || session !== state.active) return;
    const current = request;
    try {
      const result = await api(endpoint());
      if (current !== request || session !== state.active) return;
      const published = result.status === 'published' && job?.status !== 'published';
      job = result;
      supported = result.automatic_supported === true;
      render();
      if (published && supported) await showPublished();
    } catch (error) {
      if (current === request) status.textContent = error.message;
    } finally {
      if (current === request && dialog.open && session === state.active && job?.status === 'running') {
        timer = setTimeout(refresh, 2000);
      }
    }
  }

  async function open(name = '') {
    if (!state.active || state.detail?.mode === 'demo') { toast('请先选择 Android 设备', true); return; }
    const current = ++request;
    clearTimeout(timer);
    session = state.active;
    job = null;
    supported = false;
    title.value = name;
    game.textContent = state.detail?.detected_game?.game_name || state.detail?.name || '当前设备';
    busy = true;
    if (!dialog.open) dialog.showModal();
    render();
    await refresh();
    if (current !== request) return;
    busy = false;
    if (job) render();
    else title.disabled = false;
  }

  $('adapter-generate-open').onclick = () => open();
  $('adapter-generate-manage').onclick = () => open();
  const tasksTrigger = $('tasks-generate-open');
  if (tasksTrigger) tasksTrigger.onclick = () => open();
  window.playopsOpenAdapterGeneration = open;
  dialog.addEventListener('close', () => { clearTimeout(timer); request++; });

  async function mutate(suffix, body) {
    if (!dialog.open || busy || session !== state.active) return;
    const current = ++request;
    clearTimeout(timer);
    busy = true;
    render();
    let error;
    try {
      const result = await api(endpoint(suffix), {method:'POST', body:JSON.stringify(body)});
      if (current === request && session === state.active) {
        job = result;
        if (job.status === 'published') await showPublished();
      }
    } catch (failure) {
      error = failure;
    } finally {
      if (current === request) {
        busy = false;
        render();
        if (error) status.textContent = error.message;
        if (job?.status === 'running') timer = setTimeout(refresh, 2000);
      }
    }
  }

  form.onsubmit = event => {
    event.preventDefault();
    if (!start.disabled) return mutate('/automatic', {title:title.value.trim()});
  };
  stop.onclick = () => mutate('/automatic/stop', {});
  tasks.onclick = () => {
    if (session !== state.active) return;
    dialog.close();
    location.hash = 'tasks';
  };
})();
