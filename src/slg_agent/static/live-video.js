(() => {
  const canvas=$('live-video'), image=$('live-frame'), context=canvas.getContext('2d',{alpha:false});
  const jpegConnect=connectStream;
  let ws=null, decoder=null, retry=null, generation=0, config=null, codec=null, metadata=null;
  let active=false, firstFrame=false, waitingKey=true, fallbackReason='', status='';
  let decoderGeneration=0;
  let received=new Map(), samples=[], decodeMs=0, receivedFrames=0;
  const configFlag=1n<<63n,keyFlag=1n<<62n,ptsMask=(1n<<62n)-1n;
  function close(){
    clearTimeout(retry);retry=null;
    if(ws){ws.onclose=null;ws.close();ws=null}
    decoderGeneration++;if(decoder&&decoder.state!=='closed')decoder.close();decoder=null;
    active=false;firstFrame=false;config=null;codec=null;metadata=null;waitingKey=true;received.clear();samples=[];
    canvas.hidden=true;image.parentElement.classList.remove('video-active');
  }
  function telemetry(){
    if(active){
      $('stream-transport').textContent='H.264 · WebCodecs';
      $('stream-latency-label').textContent='解码';$('stream-latency').textContent=Math.round(decodeMs);
      const now=performance.now();samples=samples.filter(t=>now-t<2000);
      $('stream-fps').textContent=(samples.length>1?(samples.length-1)*1000/Math.max(1,samples.at(-1)-samples[0]):0).toFixed(1);
      $('stream-age').textContent='视频已连接';$('capture-state').textContent='实时视频';$('stream-overlay').hidden=true;
      $('stage-dimensions').textContent=`${canvas.width} × ${canvas.height}`;
      applyDeviceDisplay(canvas.width,canvas.height);
    }else{
      $('stream-latency-label').textContent='采集';
      if(fallbackReason)$('stream-transport').textContent='截图回退 · '+fallbackReason;
      else if(status)$('stream-transport').textContent=status;
    }
  }
  function fallback(reason,gen){
    if(gen!==generation)return;
    close();fallbackReason=reason;status='';state.streamKey=null;
    jpegConnect();telemetry();
  }
  function findCodec(data){
    for(let i=0;i<data.length-7;i++){
      let start=0;
      if(data[i]===0&&data[i+1]===0&&data[i+2]===1)start=i+3;
      else if(data[i]===0&&data[i+1]===0&&data[i+2]===0&&data[i+3]===1)start=i+4;
      if(start&&(data[start]&31)===7)return 'avc1.'+[data[start+1],data[start+2],data[start+3]].map(v=>v.toString(16).padStart(2,'0')).join('');
    }
    return null;
  }
  function newDecoder(gen){
    const epoch=++decoderGeneration;
    if(decoder&&decoder.state!=='closed')decoder.close();
    decoder=new VideoDecoder({
      output:frame=>{
        try{
          if(gen!==generation||epoch!==decoderGeneration)return;
          if(canvas.width!==frame.displayWidth||canvas.height!==frame.displayHeight){canvas.width=frame.displayWidth;canvas.height=frame.displayHeight}
          if(metadata){
            const landscape=frame.displayWidth>frame.displayHeight;
            const long=Math.max(metadata.native_width,metadata.native_height),short=Math.min(metadata.native_width,metadata.native_height);
            canvas.dataset.nativeWidth=landscape?long:short;canvas.dataset.nativeHeight=landscape?short:long;
          }
          context.drawImage(frame,0,0,canvas.width,canvas.height);
          const now=performance.now(),begin=received.get(frame.timestamp);
          if(begin!==undefined)decodeMs=now-begin;
          received.delete(frame.timestamp);samples.push(now);receivedFrames++;
          active=true;firstFrame=true;canvas.hidden=false;image.parentElement.classList.add('video-active');
          telemetry();
        }finally{frame.close()}
      },
      error:()=>{if(epoch===decoderGeneration)fallback('浏览器视频解码失败',gen)}
    });
    decoder.configure({codec,optimizeForLatency:true});
  }
  connectStream=function(){
    const gen=++generation;
    close();fallbackReason='';status='';receivedFrames=0;
    clearTimeout(jpegConnect.retry);
    state.streamKey=state.active;
    if(!state.active||['off','starting','stopping'].includes(state.detail?.power_state)||state.view!=='dashboard'||document.hidden){image.onerror=null;image.removeAttribute('src');return;}
    const mode=state.detail?.mode||state.sessions.find(s=>s.id===state.active)?.mode;
    if($('monitor-mode').value==='screenshots'||!['adb','android-emulator'].includes(mode)){
      jpegConnect();return;
    }
    if(!window.VideoDecoder||!window.EncodedVideoChunk||!context){fallback('浏览器不支持 WebCodecs',gen);return}
    image.onerror=null;image.removeAttribute('src');status='正在连接 H.264 视频';telemetry();
    const key=state.active;
    (async()=>{
      try{
        const fresh=await api('/api/bootstrap');
        if(gen!==generation)return;
        state.token=fresh.token;
        const socket=new WebSocket(`${location.protocol==='https:'?'wss':'ws'}://${location.host}/api/sessions/${encodeURIComponent(key)}/video?token=${encodeURIComponent(state.token)}`);
        ws=socket;socket.binaryType='arraybuffer';
        retry=setTimeout(()=>{if(!firstFrame)fallback('视频连接超时',gen)},25000);
        socket.onmessage=event=>{
          if(gen!==generation)return;
          try{
            if(typeof event.data==='string'){
              const data=JSON.parse(event.data);
              if(data.type==='metadata'){metadata=data;return}
              if(data.type==='error'){fallback(data.message,gen);return}
              if(data.type==='reset'){decoderGeneration++;if(decoder&&decoder.state!=='closed')decoder.close();decoder=null;waitingKey=true;config=null;codec=null;received.clear();return}
              return;
            }
            const view=new DataView(event.data);if(view.byteLength<13)throw new Error('Invalid frame');
            const flags=view.getBigUint64(0),payload=new Uint8Array(event.data,12);
            if(view.getUint32(8)!==payload.byteLength)throw new Error('Invalid frame size');
            if(flags&configFlag){decoderGeneration++;if(decoder&&decoder.state!=='closed')decoder.close();decoder=null;config=payload.slice();codec=findCodec(config);waitingKey=true;return}
            const keyframe=!!(flags&keyFlag);
            if(!config||!codec||(!keyframe&&waitingKey))return;
            if(decoder?.decodeQueueSize>4){waitingKey=true;received.clear();return}
            if(waitingKey){if(!keyframe)return;newDecoder(gen);waitingKey=false}
            let data=payload;
            if(keyframe){data=new Uint8Array(config.length+payload.length);data.set(config);data.set(payload,config.length)}
            const timestamp=Number(flags&ptsMask);received.set(timestamp,performance.now());
            while(received.size>20)received.delete(received.keys().next().value);
            decoder.decode(new EncodedVideoChunk({type:keyframe?'key':'delta',timestamp,data}));
          }catch{fallback('视频数据解码失败',gen)}
        };
        socket.onerror=()=>fallback('视频通道不可用',gen);
        socket.onclose=()=>{if(gen===generation)fallback('视频连接已断开',gen)};
      }catch(e){fallback(e.message,gen)}
    })();
  };
  $('monitor-mode').onchange=()=>{state.streamKey=null;connectStream()};
  window.addEventListener('playops:state',()=>{if(!state.active||['off','starting','stopping'].includes(state.detail?.power_state)){generation++;close();image.onerror=null;image.removeAttribute('src');return}telemetry()});
  window.addEventListener('playops:view',()=>{if(state.view!=='dashboard'){generation++;close();image.onerror=null;image.removeAttribute('src');state.streamKey=null}});
  document.addEventListener('visibilitychange',()=>{if(document.hidden){generation++;close();image.onerror=null;image.removeAttribute('src');state.streamKey=null}});
  window.addEventListener('pagehide',()=>{generation++;close()});
  if(state.token&&state.view==='dashboard'){state.streamKey=null;connectStream()}
})();
