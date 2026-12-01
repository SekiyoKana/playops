(() => {
  let current = null, latest = null;

  const dialog = () => $('app-update-dialog');
  const status = (text, bad = false) => {
    const el = $('app-update-status');
    el.textContent = text || '';
    el.classList.toggle('warn', bad);
  };

  function render() {
    if (!current) return;
    const version = current.versionName || '未知版本';
    const target = latest ? latest.versionName : '—';
    $('app-update-summary').textContent = current.needsUpdate
      ? `${current.name || current.model || '手机 App'} · 当前 ${version}，最新 ${target}。更新会替换手机上的 PLAYOPS Link。`
      : `${current.name || current.model || '手机 App'} · 当前 ${version}，已是最新版本。`;
    const supports = Array.isArray(current.capabilities) && current.capabilities.includes('update');
    $('app-update-wifi').disabled = !supports;
    const adb = $('app-update-adb-current');
    adb.hidden = !current.adbSessionId && !current.adbSerial;
    adb.textContent = current.adbSerial ? `安装到当前设备 (${current.adbSerial})` : '安装到当前设备';
    $('app-update-wifi-hint').textContent = supports
      ? '手机必须保持当前 App 连接，安装时会弹出系统确认。'
      : '当前 App 版本太旧，不能自更新；请先用 ADB 或下载 APK 安装一次新版，之后即可 Wi-Fi 更新。';
  }

  window.openAppUpdate = (device, snapshot) => {
    current = device;
    latest = (snapshot && snapshot.latest) || null;
    status('');
    $('app-update-devices').innerHTML = '';
    render();
    if (!dialog().open) dialog().showModal();
  };

  $('app-update-wifi').onclick = async () => {
    if (!current) return;
    const button = $('app-update-wifi');
    button.disabled = true;
    status('正在通过 Wi-Fi 发送更新…');
    try {
      const result = await api(`/api/device-link/${encodeURIComponent(current.id)}/update`, {
        method: 'POST', body: JSON.stringify({ method: 'wifi' })
      });
      status(result.message || '更新已发送，请在手机上确认安装');
      toast('更新包已发送到手机');
    } catch (error) {
      status(error.message, true);
    } finally {
      button.disabled = false;
    }
  };

  $('app-update-adb-current').onclick = async () => {
    if (!current || (!current.adbSessionId && !current.adbSerial)) return;
    const button = $('app-update-adb-current');
    button.disabled = true;
    status('正在通过 ADB 安装到当前设备…');
    try {
      const result = current.adbSessionId
        ? await api(`/api/sessions/${encodeURIComponent(current.adbSessionId)}/client`, { method: 'POST' })
        : await api('/api/client/install', { method: 'POST', body: JSON.stringify({ serial: current.adbSerial }) });
      const install = current.adbSessionId ? result.client_install : result;
      if (!install || install.status !== 'installed') throw new Error(install?.message || 'ADB 安装未完成');
      status(install.message || 'ADB 安装完成');
      toast('PLAYOPS Link 已更新');
    } catch (error) {
      status(error.message, true);
    } finally {
      button.disabled = false;
    }
  };

  $('app-update-scan').onclick = async () => {
    const output = $('app-update-devices');
    $('app-update-scan').disabled = true;
    output.textContent = '正在扫描 ADB 设备…';
    try {
      const data = await api('/api/devices');
      const devices = (data.devices || []).filter((item) => item.state === 'device');
      output.innerHTML = devices.length
        ? devices.map((item) => `<div class="app-update-device"><div><strong>${esc(item.model)}</strong><small>${esc(item.serial)}</small></div><button type="button" class="button secondary" data-adb-install="${esc(item.serial)}">安装</button></div>`).join('')
        : `<div class="info-line">${esc(data.error || '未发现 ADB 设备。请用 USB 连接并开启调试。')}</div>`;
      output.querySelectorAll('[data-adb-install]').forEach((button) => {
        button.onclick = async () => {
          button.disabled = true;
          status('正在通过 ADB 安装…');
          try {
            const result = await api('/api/client/install', {
              method: 'POST', body: JSON.stringify({ serial: button.dataset.adbInstall })
            });
            status(result.message || 'ADB 安装完成');
            toast('PLAYOPS Link 已更新');
          } catch (error) {
            status(error.message, true);
          } finally {
            button.disabled = false;
          }
        };
      });
    } catch (error) {
      output.textContent = error.message;
    } finally {
      $('app-update-scan').disabled = false;
    }
  };
})();
