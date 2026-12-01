(() => {
  const transitions=simulatorPowerTransitions;
  let refreshing=false,creating=false;
  function render(){
    if($('device-center-dialog').open)renderDevices();
  }
  async function refresh(){
    if(refreshing||!state.token)return;
    refreshing=true;
    try{
      const data=await api('/api/plugins/android/instances');
      for(const session of data.instances){
        const index=state.sessions.findIndex(s=>s.id===session.id);
        if(index<0)state.sessions.push(session);else state.sessions[index]=session;
      }
      render();
    }catch(error){$('device-center-error').textContent=error.message}
    finally{refreshing=false}
  }
  $('builtin-simulator-open').onclick=async event=>{
    const button=event.currentTarget;
    button.disabled=true;
    $('device-center-error').textContent='';
    try{
      if(!(await api('/api/plugins/android')).installed){
        await window.playopsOpenAndroidPlugin();
        return;
      }
      $('builtin-simulator-error').textContent='';
      $('builtin-simulator-dialog').showModal();
      $('builtin-simulator-name').focus();
    }catch(error){$('device-center-error').textContent=error.message}
    finally{button.disabled=false}
  };
  $('builtin-simulator-form').onsubmit=async event=>{
    event.preventDefault();if(creating)return;
    const name=$('builtin-simulator-name').value.trim(),account=$('builtin-simulator-account').value.trim();
    if(!name||!account){$('builtin-simulator-error').textContent='请填写模拟器名称与账号标签';return}
    const button=event.currentTarget.querySelector('[type="submit"]');
    creating=true;button.disabled=true;$('builtin-simulator-error').textContent='';
    try{
      const session=await api('/api/plugins/android/instances',{method:'POST',body:JSON.stringify({name,account})});
      state.sessions.push(session);renderDevices();render();
      $('builtin-simulator-name').value='';
      $('builtin-simulator-dialog').close();
      toast('模拟器已创建，当前保持关机');
    }catch(error){$('builtin-simulator-error').textContent=error.message}
    finally{creating=false;button.disabled=false}
  };
  document.addEventListener('click',async event=>{
    const button=event.target.closest('[data-vm-power]');
    if(!button||button.disabled||transitions.has(button.dataset.vmId))return;
    const id=button.dataset.vmId,action=button.dataset.vmPower;
    const session=state.sessions.find(s=>s.id===id);
    if(!session?.power_managed||!['on','off'].includes(action)||session.running||session.planning||session.installing||['starting','stopping'].includes(session.power_state)||session.power_state===action)return;
    transitions.add(id);$('device-center-error').textContent='';renderDevices();
    try{
      const result=await api(`/api/sessions/${encodeURIComponent(id)}/power`,{method:'POST',signal:AbortSignal.timeout(180000),body:JSON.stringify({action})});
      const index=state.sessions.findIndex(s=>s.id===id);
      if(index>=0)state.sessions[index]=result;
      if(state.active===id){state.detail=result;await poll(true);connectStream()}
      else if(!state.active&&action==='on')await switchSession(id);
      renderDevices();toast(action==='on'?'模拟器已开机':'模拟器已关机，磁盘数据保留');
    }catch(error){$('device-center-error').textContent=error.message;toast(error.message,true);await refresh()}
    finally{transitions.delete(id);renderDevices()}
  });
  window.addEventListener('playops:state',render);
  window.addEventListener('playops:ready',render);
  window.addEventListener('playops:devices',refresh);
  setInterval(()=>{if($('device-center-dialog').open)void refresh()},2000);
  render();
})();
