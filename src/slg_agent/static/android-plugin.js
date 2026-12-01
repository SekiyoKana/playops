(() => {
  let catalogue=null, pluginStatus=null, lastActive=null, uploading=false, installError=null;
  let importing=false, starting=false, catalogueRequest=null;
  const bytes=n=>(n/1024**3).toFixed(2)+' GiB';
  const runtime=()=>window.playops||{};
  const activeDevice=()=>runtime().activeSession?runtime().activeSession():(state.sessions.find(s=>s.id===state.active)||null);
  function blockReason(){
    const session=activeDevice();
    if(!session)return '尚未选择设备，请在“添加设备”中连接 Android 设备';
    const reason=runtime().installBlockReason?runtime().installBlockReason(session):'';
    if(reason)return reason;
    if(uploading)return '正在上传安装包，请等待当前安装结束';
    return '';
  }
  function renderRuntime(){
    lastActive=state.active;
    const session=activeDevice(),reason=blockReason();
    const blocked=runtime().installBlockReason?runtime().installBlockReason(session):'';
    $('simulator-install').hidden=(session?.mode)!=='ios-simulator';
    $('simulator-launch').textContent=state.detail?.adapter_id==='android_manual'?'打开系统设置':'启动游戏';
    $('apk-dropzone').setAttribute('aria-disabled',String(Boolean(reason)));
    $('apk-target').textContent=blocked||`安装目标：${session.name||session.id} · ${session.serial||session.mode}`;
    if(state.detail?.installing){$('apk-status').textContent=state.detail.apk_install?.message||'正在安装应用，请检查手机上的确认提示';$('apk-progress').hidden=false;$('apk-progress').removeAttribute('value')}
    else if(!uploading&&state.detail?.apk_install){$('apk-status').textContent=state.detail.apk_install.message;$('apk-progress').hidden=true}
  }
  function renderPlugin(data){
    pluginStatus=data;
    $('android-plugin-status').textContent=installError||data.error||({ready:'插件已安装，可以启动内置 Android 模拟器。',not_installed:'插件尚未安装。',installing:data.total_bytes?`${data.phase} · ${bytes(data.downloaded_bytes)} / ${bytes(data.total_bytes)}`:data.phase}[data.status]||data.phase);
    $('android-plugin-progress').hidden=data.status!=='installing';
    if(data.total_bytes)$('android-plugin-progress').value=data.progress;else $('android-plugin-progress').removeAttribute('value');
    $('android-plugin-install').hidden=data.installed;
    $('android-plugin-launch').hidden=!data.installed;
    $('android-plugin-license-area').hidden=data.installed;
    $('android-plugin-online-error').hidden=data.installed;
    if(data.installed)$('android-plugin-catalog-retry').hidden=true;
    const busy=starting||importing||data.status==='installing';
    $('android-plugin-install').disabled=!catalogue||!$('android-plugin-accept').checked||busy;
    $('android-plugin-install').textContent=busy?'正在安装…':data.status==='error'?'重试下载安装':'下载并安装';
    $('android-plugin-offline').hidden=data.installed;
    const host=data.offline;
    $('android-plugin-offline-host').textContent=host?.supported
      ?`运行主机：${{linux:'Linux',macosx:'macOS',windows:'Windows'}[host.host]||host.host} / ${host.architecture}。模拟器组件须匹配此主机；镜像须为 Android 15（API 35）default / ${host.abi}。`
      :host?.error||'当前服务未提供离线安装信息，请更新并重启服务。';
    ['android-plugin-emulator-file','android-plugin-image-file','android-plugin-offline-accept'].forEach(id=>{$(id).disabled=busy});
    $('android-plugin-import').disabled=busy||!host?.supported;
    $('android-plugin-import').textContent=importing?'正在上传并安装…':data.status==='installing'?'正在安装…':'上传并添加模拟器';
  }
  async function loadCatalogue(){
    if(catalogueRequest)return catalogueRequest;
    $('android-plugin-online-error').textContent='';
    $('android-plugin-catalog-retry').hidden=true;
    $('android-plugin-license').textContent='正在获取官方许可条款…';
    catalogueRequest=(async()=>{
      try{
        catalogue=await api('/api/plugins/android/catalog',{signal:AbortSignal.timeout(120000)});
        $('android-plugin-license').textContent=[...new Map(catalogue.packages.map(p=>[p.license_id,p.license])).values()].join('\n\n');
        $('android-plugin-size').textContent=`下载大小 ${bytes(catalogue.download_bytes)}，安装需要至少 ${bytes(catalogue.required_free_bytes)} 可用空间。`;
      }catch(e){
        $('android-plugin-online-error').textContent=`在线安装信息读取失败：${e.message}。你可以重试，或手动展开“上传离线安装包”。`;
        $('android-plugin-license').textContent='许可条款读取失败。';
        $('android-plugin-catalog-retry').hidden=false;
      }finally{catalogueRequest=null;if(pluginStatus)renderPlugin(pluginStatus)}
    })();
    return catalogueRequest;
  }
  async function openPlugin(){
    if(!$('android-plugin-dialog').open)$('android-plugin-dialog').showModal();
    try{
      renderPlugin(await api('/api/plugins/android'));
      if(!pluginStatus.installed&&!catalogue)void loadCatalogue();
    }catch(e){$('android-plugin-status').textContent=e.message}
  }
  window.playopsOpenAndroidPlugin=openPlugin;
  $('android-plugin-open').onclick=openPlugin;
  $('android-plugin-catalog-retry').onclick=loadCatalogue;
  $('android-plugin-connect').onclick=()=>{
    $('android-plugin-dialog').close();
    openConnect('',{name:'安卓模拟器',account:'emulator'});
  };
  $('android-plugin-offline-form').onsubmit=async e=>{
    e.preventDefault();
    if(starting||importing||pluginStatus?.status==='installing')return;
    const form=e.currentTarget,emulator=$('android-plugin-emulator-file').files[0],image=$('android-plugin-image-file').files[0];
    const error=$('android-plugin-offline-error'),status=$('android-plugin-offline-status'),progress=$('android-plugin-upload-progress');
    error.textContent='';
    if(!emulator||!image||![emulator,image].every(file=>file.name.toLowerCase().endsWith('.zip'))){error.textContent='请选择模拟器组件和系统镜像的 ZIP 文件';return}
    if(!emulator.size||!image.size||emulator.size>2*1024**3||image.size>4*1024**3){error.textContent='模拟器组件限 2 GiB，系统镜像限 4 GiB，文件不能为空';return}
    if(!$('android-plugin-offline-accept').checked){error.textContent='请先阅读并接受所上传组件随附的许可条款';return}
    // Capture the files before disabling the form controls.
    const body=new FormData(form);body.set('accepted','true');
    importing=true;installError=null;if(pluginStatus)renderPlugin(pluginStatus);
    progress.hidden=false;progress.value=0;status.textContent='正在上传离线安装包…';
    try{
      state.token=(await api('/api/bootstrap')).token;
      const result=await new Promise((resolve,reject)=>{
        const xhr=new XMLHttpRequest();xhr.open('POST','/api/plugins/android/import');
        xhr.setRequestHeader('X-Playops-Token',state.token);xhr.timeout=1800000;
        xhr.upload.onprogress=event=>{if(event.lengthComputable)progress.value=event.loaded/event.total*100};
        xhr.upload.onload=()=>{progress.removeAttribute('value');status.textContent='上传完成，正在校验并安装组件…'};
        xhr.onload=()=>{let data={};try{data=JSON.parse(xhr.responseText)}catch{}if(xhr.status>=200&&xhr.status<300&&data.installed)resolve(data);else reject(new Error(data.error||'离线安装未完成，请检查插件状态'))};
        xhr.onerror=()=>reject(new Error('上传连接中断，请检查插件状态后重试'));
        xhr.ontimeout=()=>reject(new Error('上传或安装超时，请检查插件状态后重试'));
        xhr.send(body);
      });
      renderPlugin(result);form.reset();status.textContent='组件已安装，可点击“管理内置安卓模拟器”创建实例。';toast('安卓模拟器已添加');
    }catch(e){
      status.textContent='';error.textContent=e.message;
      try{renderPlugin(await api('/api/plugins/android'))}catch{}
    }finally{importing=false;progress.hidden=true;if(pluginStatus)renderPlugin(pluginStatus)}
  };
  $('android-plugin-accept').onchange=()=>{if(pluginStatus)renderPlugin(pluginStatus)};
  $('android-plugin-install').onclick=async()=>{
    if($('android-plugin-install').disabled)return;
    installError=null;starting=true;renderPlugin(pluginStatus);
    try{renderPlugin(await api('/api/plugins/android/install',{method:'POST',body:JSON.stringify({accepted:$('android-plugin-accept').checked,license_digest:catalogue.license_digest})}))}
    catch(e){installError=e.message}
    finally{starting=false;renderPlugin(pluginStatus)}
  };
  function launchPlugin(){
    if($('android-plugin-dialog').open)$('android-plugin-dialog').close();
    openDeviceCenter();
    $('builtin-simulator-open').focus();
  }
  $('android-plugin-launch').onclick=launchPlugin;
  setInterval(async()=>{if(state.token&&$('android-plugin-dialog').open){try{renderPlugin(await api('/api/plugins/android'))}catch{}}},1500);
  const zone=$('apk-dropzone');
  async function install(file){
    const blocked=blockReason();
    if(blocked){toast(blocked,true);return}
    if(!file){toast('请选择 .apk 或 .xapk 文件',true);return}
    const name=file.name.toLowerCase(),bundle=/\.(xapk|apks|apkm)$/.test(name);
    if(!name.endsWith('.apk')&&!bundle){toast('请选择 .apk 或 .xapk 文件',true);return}
    const limit=bundle?4*1024**3:2*1024**3;
    if(file.size>limit){toast(bundle?'XAPK 压缩包不能超过 4 GiB':'APK 文件不能超过 2 GiB',true);return}
    const key=state.active,target=state.detail?.name||key;
    uploading=true;renderRuntime();$('apk-progress').hidden=false;$('apk-progress').value=0;
    $('apk-status').textContent=`正在上传 ${file.name} 到 ${target}${bundle?'（解包安装）':''}`;
    try{
      state.token=(await api("/api/bootstrap")).token;
      await new Promise((resolve,reject)=>{
        const xhr=new XMLHttpRequest();xhr.open('POST',`/api/sessions/${encodeURIComponent(key)}/apk`);
        xhr.setRequestHeader('X-Playops-Token',state.token);xhr.setRequestHeader('X-Filename',encodeURIComponent(file.name));xhr.setRequestHeader('Content-Type',bundle?'application/zip':'application/vnd.android.package-archive');xhr.timeout=bundle?1800000:600000;
        xhr.upload.onprogress=e=>{if(e.lengthComputable)$('apk-progress').value=e.loaded/e.total*100};
        xhr.upload.onload=()=>{$('apk-status').textContent=`上传完成，正在${bundle?'解包并安装':'安装'}到 ${target}…`;$('apk-progress').removeAttribute('value')};
        xhr.onload=()=>{let data={};try{data=JSON.parse(xhr.responseText)}catch{}if(xhr.status>=200&&xhr.status<300)resolve();else reject(new Error(data.error||'安装失败'))};
        xhr.onerror=()=>reject(new Error('上传连接中断，请检查设备状态后重试'));xhr.ontimeout=()=>reject(new Error('上传或安装超时，请检查设备中的安装结果'));xhr.send(file);
      });
      $('apk-status').textContent=`${file.name} 已安装到 ${target}`;toast(bundle?'XAPK 安装完成':'APK 安装完成');
    }catch(e){$('apk-status').textContent=e.message;toast(e.message,true)}
    finally{uploading=false;$('apk-progress').hidden=true;$('apk-file').value='';renderRuntime()}
  }
  zone.onclick=()=>{if(zone.getAttribute('aria-disabled')!=='true')$('apk-file').click()};
  $('apk-file').onclick=e=>e.stopPropagation();
  zone.onkeydown=e=>{if(e.target===zone&&['Enter',' '].includes(e.key)){e.preventDefault();zone.click()}};
  $('apk-file').onchange=e=>install(e.target.files[0]);
  zone.ondragover=e=>{e.preventDefault();zone.classList.add('dragover')};
  zone.ondragleave=()=>zone.classList.remove('dragover');
  zone.ondrop=e=>{e.preventDefault();zone.classList.remove('dragover');if(e.dataTransfer.files.length!==1){toast('请每次拖入一个安装包',true);return}install(e.dataTransfer.files[0])};
  // Dropping onto the screen or other dashboard space uses the same explicit target.
  const dashboard=document.querySelector('[data-view="dashboard"]');
  dashboard.addEventListener('dragover',e=>{if(e.dataTransfer.types.includes('Files'))e.preventDefault()});
  dashboard.addEventListener('drop',e=>{if(zone.contains(e.target))return;e.preventDefault();if(e.dataTransfer.files.length===1)install(e.dataTransfer.files[0]);else toast('请每次拖入一个安装包',true)});
  window.addEventListener('playops:state',renderRuntime);
  window.addEventListener('playops:ready',renderRuntime);
  if(state.token)renderRuntime();
})();
