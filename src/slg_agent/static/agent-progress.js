(() => {
  const $=id=>document.getElementById(id);
  const status={running:'进行中',pending:'待处理',completed:'已完成',paused:'已暂停',blocked:'已阻塞',failed:'已失败'};
  const outcomes={screen_changed:'画面发生变化',no_visible_change:'画面未明显变化',observation:'观察记录',confirmed:'已确认执行',pending:'结果待确认',uncertain:'结果未确认',text_entered:'输入已核实',stale_screen:'画面已变化，本步未执行',timer_elapsed:'等待结束',waiting_timer:'等待中',timer_cancelled:'等待已取消',timer_superseded:'追加指令中断等待',decision_error:'决策无效',answered:'已回答',waiting_input:'等待用户输入',watchdog_intervention:'停滞恢复',harness_inspection:'等待检查'};
  let aid='',agent=null,supported=false,loading=false,version=0;
  const stamp=value=>value?new Date(value*1000).toLocaleString('zh-CN',{hour12:false}):'尚未完成';
  const duration=value=>value==null?'耗时未记录':value<60?`约 ${Math.round(value)} 秒`:`约 ${Math.round(value/60)} 分钟`;
  const operationName=op=>op.action?.label||op.observation||op.screen||'观察';
  function taskMarkup(task,todo,agentId){
    const points=(todo?.completed_points||[]).map(point=>`<li>${esc(point.text)}<small>${stamp(point.completed_at)} · ${duration(point.duration_seconds)}</small></li>`).join('');
    const remaining=(todo?.remaining||[]).map(text=>`<li>${esc(text)}</li>`).join('');
    const ops=(task.operations||[]).map(op=>`<li><span>${esc(operationName(op))}</span><small>${stamp(op.ts)} · ${duration(op.duration_seconds)} · ${esc(op.outcome==='reward_verified'?'领奖已核实':outcomes[op.outcome]||op.outcome)}</small>${op.after_path?`<a class="text-link" href="/api/agents/${encodeURIComponent(agentId)}/evidence/${op.id}/after" target="_blank" rel="noopener">查看结果截图</a>`:''}</li>`).join('');
    return `<article class="progress-task"><div class="progress-task-heading"><strong>${esc(task.title)}</strong><span class="tag muted">${esc(status[task.status]||task.status)}</span></div><p>${esc(['failed','blocked'].includes(task.status)?task.summary:todo?.progress||task.summary||'等待下一次进度总结')}</p>${todo?.summary&&todo.summary!==task.title?`<p>${esc(todo.summary)}</p>`:''}${task.retry_condition?`<p>恢复条件 ${esc(task.retry_condition)}</p>`:''}<small>开始 ${stamp(task.started)} · ${duration(task.duration_seconds)}${task.finished?` · ${task.status==='completed'?'完成':'结束'} ${stamp(task.finished)}`:''}</small>${points?`<details open><summary>已完成小点</summary><ul>${points}</ul></details>`:''}${remaining?`<details open><summary>待处理事项</summary><ul>${remaining}</ul></details>`:''}<details><summary>操作与证据 ${task.operation_count||0} 条${task.operation_count>(task.operations||[]).length?'（显示最近记录）':''}</summary><ol>${ops||'<li>尚无操作</li>'}</ol></details><small>任务开始前检索：${task.lookup?.knowledge?.length||0} 条经验 · ${task.lookup?.scripts?.length||0} 个脚本</small></article>`;
  }
  async function refresh(){
    if(loading||!aid||!$('agent-progress-dialog').open)return;
    if(!supported){$('agent-progress-error').textContent='当前服务尚未加载新接口，请手动重启服务后查看任务进度。';return}
    const expected=aid,generation=version;loading=true;
    try{
      const data=await api(`/api/agents/${encodeURIComponent(expected)}/progress`);
      if(expected!==aid||generation!==version)return;
      $('agent-progress-error').textContent=agent?.progress_watchdog_error||'';
      const report=data.report?.report;
      $('agent-progress-updated').textContent=data.report?`最近总结 ${stamp(data.report.created)} · 每 5 分钟`:'每 5 分钟总结一次；任务记录实时更新';
      $('agent-progress-summary').textContent=report?.summary||'运行满 5 分钟后生成分类总结，已完成的短任务可直接查看下方操作证据。';
      const todos=new Map((report?.todos||[]).map(todo=>[todo.task_id,todo]));
      const groups=new Map();
      for(const task of data.tasks||[]){const category=todos.get(task.id)?.category||task.category||'任务';if(!groups.has(category))groups.set(category,[]);groups.get(category).push(task)}
      $('agent-progress-tasks').innerHTML=[...groups].map(([name,tasks])=>`<section class="progress-group"><h3>${esc(name)}</h3>${tasks.map(task=>taskMarkup(task,todos.get(task.id),aid)).join('')}</section>`).join('')||'<p class="agent-caption">尚无任务记录。</p>';
      $('agent-progress-scripts').innerHTML=(data.scripts||[]).map(script=>`<article class="progress-task"><div class="progress-task-heading"><strong>${esc(script.title)}</strong><button class="text-link" type="button" data-remove-script="${esc(script.id)}" aria-label="删除脚本 ${esc(script.title)}">删除</button></div><p>${script.steps.actions.length} 步导航 · 已移除 ${script.steps.removed_step_ids.length} 步重复路径</p><small>启用 ${script.uses} 次 · 到达目标页面 ${script.successes} 次 · 未适配或回退 ${script.failures} 次</small><details><summary>操作与来源</summary><ol>${script.steps.actions.map(step=>`<li>${esc(step.source_screen)} → ${esc(step.target_screen)}<small>${esc(step.action.label)} · 来源操作 #${step.source_step}</small><a class="text-link" href="/api/agents/${encodeURIComponent(aid)}/evidence/${step.source_step}/before" target="_blank" rel="noopener">查看来源截图</a></li>`).join('')}</ol></details></article>`).join('')||'<p class="agent-caption">尚无符合证据和权限条件的导航脚本。</p>';
      const stats=data.stats||{};
      $('agent-progress-funnel').textContent=`${stats.steps||0} 条运行记录 · ${stats.navigation||0} 条页面记忆 · ${stats.documents||0} 条知识 · ${(data.scripts||[]).length} 个可复用脚本`;
      $('agent-progress-scripts').querySelectorAll('[data-remove-script]').forEach(button=>button.onclick=async()=>{
        if(!confirm('删除此导航脚本？后续任务将停止复用，来源操作证据保留。'))return;
        button.disabled=true;
        try{await api(`/api/agents/${encodeURIComponent(expected)}/scripts/${button.dataset.removeScript}`,{method:'DELETE'});await refresh()}
        catch(error){$('agent-progress-error').textContent=error.message}finally{button.disabled=false}
      });
    }catch(error){if(expected===aid)$('agent-progress-error').textContent=/404|Not Found/i.test(error.message)?'当前服务尚未加载新接口，请手动重启后查看任务进度。':error.message}
    finally{loading=false}
  }
  window.PlayOpsAgentProgress={setContext(next,current,ready){
    agent=current;
    supported=ready;
    if(next!==aid){aid=next;version++;$('agent-progress-tasks').textContent='';$('agent-progress-scripts').textContent='';$('agent-progress-error').textContent='';$('agent-progress-summary').textContent='';$('agent-progress-funnel').textContent='';$('agent-progress-updated').textContent='尚无报告';refresh()}
    $('agent-progress-open').disabled=!aid;
  }};
  $('agent-progress-open').onclick=()=>{$('agent-progress-dialog').showModal();refresh()};
  $('agent-progress-refresh').onclick=refresh;
  setInterval(()=>{if(!document.hidden)refresh()},5000);
})();
