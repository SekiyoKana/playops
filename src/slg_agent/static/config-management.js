(() => {
  let target=null,deleting=false;
  document.addEventListener('click',event=>{
    const button=event.target.closest('[data-config-delete]');
    if(!button||button.disabled||deleting)return;
    const kind=button.dataset.configDelete==='task'?'task':'adapter';
    const adapterId=button.dataset.adapterId;
    const taskId=button.dataset.taskId||'';
    if(!adapterId||(kind==='task'&&!taskId))return;
    target={kind,adapterId,taskId,label:button.dataset.taskName||taskId};
    if(kind==='task'){
      $('config-delete-title').textContent='删除自动化任务';
      $('config-delete-description').textContent=`从适配器 ${adapterId} 中删除任务“${target.label}”（${taskId}），将生成新的适配器版本并自动生效。历史执行记录会保留。`;
    }else{
      $('config-delete-title').textContent='删除适配器配置';
      $('config-delete-description').textContent=`从工作台移除 ${adapterId}。生成文件与历史执行记录会保留。`;
    }
    $('config-delete-error').textContent='';
    $('config-delete-dialog').showModal();
  });
  $('config-delete-form').onsubmit=async event=>{
    event.preventDefault();if(!target||deleting)return;
    const current=target,button=$('config-delete-confirm');
    deleting=true;button.disabled=true;$('config-delete-error').textContent='';
    try{
      const url=current.kind==='task'
        ?`/api/adapters/${encodeURIComponent(current.adapterId)}/tasks/${encodeURIComponent(current.taskId)}`
        :`/api/adapters/${encodeURIComponent(current.adapterId)}`;
      const result=await api(url,{method:'DELETE'});
      state.adapters=result.adapters;
      if(current.kind==='task'&&state.selected?.delete)state.selected.delete(current.taskId);
      renderAdapters();renderAdapterControls();
      $('config-delete-dialog').close();
      if($('adapter-dialog').open)$('adapter-dialog').close();
      await poll(true);
      toast(current.kind==='task'?'自动化任务已删除':'适配器配置已删除');
      target=null;
    }catch(error){$('config-delete-error').textContent=error.message}
    finally{deleting=false;button.disabled=false}
  };
})();
