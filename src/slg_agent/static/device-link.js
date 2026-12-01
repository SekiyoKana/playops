(() => {
  let timer = null, snapshot = null, selected = null, preset = {};

  const dialog = () => $('device-link-dialog');
  const secs = (value) => {
    const remaining = Math.max(0, Math.floor((Number(value) || 0) - Date.now() / 1000));
    return `${String(Math.floor(remaining / 60)).padStart(2, '0')}:${String(remaining % 60).padStart(2, '0')}`;
  };

  function updateExpiry() {
    const pairing = snapshot && snapshot.pairing;
    $('device-link-expiry').textContent = !pairing ? '配对码已使用或过期，可生成新的'
      : (Number(pairing.expires_at) > Date.now() / 1000 ? `剩余 ${secs(pairing.expires_at)}` : '已过期，请生成新配对码');
  }

  function render() {
    const pairing = snapshot && snapshot.pairing;
    $('device-link-code').textContent = pairing ? pairing.code : '------';
    $('device-link-address').textContent = pairing ? `${pairing.host}:${pairing.port}` : '—';
    const qr = $('device-link-qr');
    const qrWrap = qr ? qr.closest('.device-link-qr') : null;
    if (pairing && pairing.qr) {
      qr.src = pairing.qr;
      qr.alt = `扫码连接 ${pairing.host}:${pairing.port}`;
      if (qrWrap) qrWrap.hidden = false;
    } else {
      qr.removeAttribute('src');
      if (qrWrap) qrWrap.hidden = true;
    }
    updateExpiry();
    const devices = (snapshot && snapshot.devices) || [];
    const connected = devices.filter((item) => item.connected).length;
    $('device-link-status').textContent = connected
      ? `已连接 ${connected} 台 App 设备。选择下方设备加入工作台。`
      : '等待 App 连接。请在手机上打开 PlayOps Link，扫描上方二维码，或填写地址、端口和配对码。';
    $('device-link-status').classList.toggle('warn', false);
    if (!devices.length) {
      $('device-link-devices').innerHTML = '<div class="info-line">还没有已配对的手机。手机配对成功后会出现在这里。</div>';
      return;
    }
    $('device-link-devices').innerHTML = devices.map((device) => {
      const session = state.sessions.find((item) => item.mode === 'lan' && item.serial === device.id);
      const online = device.connected ? '在线' : '离线';
      const version = device.versionName || '未知版本';
      const latest = snapshot && snapshot.latest ? snapshot.latest.versionName : '';
      const versionText = device.needsUpdate ? `App ${version} · 最新 ${latest || '—'} · 可更新` : `App ${version} · 已最新`;
      const actions = session
        ? `<button type="button" class="button secondary" data-lan-open="${esc(session.id)}">打开</button>`
        : `<button type="button" class="button secondary" data-lan-add="${esc(device.id)}" ${device.connected ? '' : 'disabled'}>添加到工作台</button>`;
      const update = `<button type="button" class="button secondary" data-lan-update="${esc(device.id)}">${device.needsUpdate ? '更新 App' : '检查更新'}</button>`;
      return `<div class="device-link-device"><div><strong><span class="status-dot ${device.connected ? '' : 'offline'}"></span>${esc(device.name || device.model || 'Android App')}</strong><small>${esc(device.model || '')} · Android ${esc(device.android || '?')} · ${Number(device.width) || '?'} × ${Number(device.height) || '?'} · ${online}</small><small class="${device.needsUpdate ? 'app-version-outdated' : 'app-version'}">${esc(versionText)}</small></div><div class="device-link-device-actions">${update}${actions}<button type="button" class="button secondary" data-lan-remove="${esc(device.id)}">移除</button></div></div>`;
    }).join('');
    hydrateIcons($('device-link-devices'));
    $('device-link-devices').querySelectorAll('[data-lan-update]').forEach((button) => {
      button.onclick = () => {
        const device = devices.find((item) => item.id === button.dataset.lanUpdate);
        if (device && window.openAppUpdate) window.openAppUpdate(device, snapshot);
      };
    });
  }

  async function refresh(generate = false) {
    try {
      let data = await api('/api/device-link');
      if (generate || !data.pairing) {
        const pairing = await api('/api/device-link/pairing', { method: 'POST' });
        data = { ...data, pairing };
      }
      snapshot = data;
      render();
    } catch (error) {
      $('device-link-status').textContent = error.message;
      $('device-link-status').classList.add('warn');
      toast(error.message, true);
    }
  }

  function startPolling() {
    if (timer) clearInterval(timer);
    timer = setInterval(async () => {
      if (!dialog().open) return;
      try {
        snapshot = await api('/api/device-link');
        render();
      } catch (error) {
        $('device-link-status').textContent = error.message;
      }
    }, 2000);
  }

  function open(options = {}) {
    preset = options || {};
    if (!dialog().open) dialog().showModal();
    $('device-link-session').hidden = true;
    selected = null;
    refresh(false);
    startPolling();
  }

  function showSession(device) {
    selected = device;
    $('device-link-session').hidden = false;
    $('device-link-session-name').textContent = `${device.name || device.model || device.id} · ${device.model || ''}`;
    $('device-link-name').value = preset.name || device.name || device.model || '我的手机';
    $('device-link-account').value = preset.account || 'main';
    $('device-link-error').textContent = '';
    const ready = state.adapters.filter((adapter) => adapter.ready && adapter.id !== 'android_manual' && (adapter.platform || 'android') === 'android');
    $('device-link-adapter').innerHTML = '<option value="android_manual">手动操作与游戏助手识别</option>'
      + ready.map((adapter) => `<option value="${esc(adapter.id)}">${esc(adapter.id)} · ${esc(adapter.package)}</option>`).join('');
    $('device-link-session').scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }

  async function addSession() {
    if (!selected) return;
    const button = $('device-link-session-add');
    const body = {
      device_id: selected.id,
      adapter_id: $('device-link-adapter').value,
      account: $('device-link-account').value.trim(),
      name: $('device-link-name').value.trim(),
    };
    if (!body.name || !body.account) {
      $('device-link-error').textContent = '请填写设备名称与账号标签';
      return;
    }
    button.disabled = true;
    $('device-link-error').textContent = '';
    try {
      const session = await api('/api/device-link/sessions', { method: 'POST', body: JSON.stringify(body) });
      if (!state.sessions.some((item) => item.id === session.id)) state.sessions.push(session);
      dialog().close();
      await switchSession(session.id);
      toast('手机已加入工作台，App 连接已启用');
    } catch (error) {
      $('device-link-error').textContent = error.message;
    } finally {
      button.disabled = false;
    }
  }

  $('device-link-refresh').onclick = () => refresh(true);
  $('device-link-copy').onclick = async () => {
    const pairing = snapshot && snapshot.pairing;
    if (!pairing) return toast('当前没有可复制的配对地址', true);
    try {
      await navigator.clipboard.writeText(`${pairing.host}:${pairing.port}`);
      toast(`已复制地址：${pairing.host}:${pairing.port}`);
    } catch (error) {
      toast('复制失败，请手动填写地址与端口', true);
    }
  };
  $('device-link-session-cancel').onclick = () => { $('device-link-session').hidden = true; selected = null; };
  $('device-link-session-add').onclick = addSession;
  $('device-link-devices').onclick = async (event) => {
    const add = event.target.closest('[data-lan-add]');
    const openSession = event.target.closest('[data-lan-open]');
    const remove = event.target.closest('[data-lan-remove]');
    if (add) {
      const device = (snapshot.devices || []).find((item) => item.id === add.dataset.lanAdd);
      if (device) showSession(device);
    } else if (openSession) {
      dialog().close();
      await switchSession(openSession.dataset.lanOpen);
    } else if (remove) {
      if (!confirm('移除这台 App 设备？它对应的运行会话也会从工作台移除。')) return;
      try {
        const deviceId = remove.dataset.lanRemove;
        const removedSessions = state.sessions.filter((item) => item.mode === 'lan' && item.serial === deviceId);
        await api(`/api/device-link/${encodeURIComponent(deviceId)}`, { method: 'DELETE' });
        state.sessions = state.sessions.filter((item) => !(item.mode === 'lan' && item.serial === deviceId));
        if (removedSessions.some((item) => item.id === state.active)) {
          await switchSession('demo');
        } else {
          await poll(true);
        }
        renderSidebar();
        renderDevices();
        await refresh(false);
        toast('App 设备已移除');
      } catch (error) {
        toast(error.message, true);
      }
    }
  };
  dialog().addEventListener('close', () => { if (timer) clearInterval(timer); timer = null; });
  document.querySelectorAll('.device-link-trigger').forEach((button) => { button.onclick = () => { const connect = button.closest('dialog'); if (connect) connect.close(); open(); }; });
  window.openDeviceLink = open;
})();
