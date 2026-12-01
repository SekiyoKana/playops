// Shared geometry for H.264, MJPEG and pointer coordinates.
function fitDeviceDisplay(width,height,availableWidth,availableHeight){
  if(!width||!height||availableWidth<=10||availableHeight<=10)return null;
  const scale=Math.min((availableWidth-10)/width,(availableHeight-10)/height);
  return {width:Math.floor(width*scale)+10,height:Math.floor(height*scale)+10};
}
function deviceDisplayPoint(event,rect,width,height,nativeWidth,nativeHeight){
  if(!width||!height||!nativeWidth||!nativeHeight)return null;
  const scale=Math.min(rect.width/width,rect.height/height),w=width*scale,h=height*scale;
  const left=rect.left+(rect.width-w)/2,top=rect.top+(rect.height-h)/2;
  if(event.clientX<left||event.clientX>=left+w||event.clientY<top||event.clientY>=top+h)return null;
  return {x:Math.max(0,Math.min(nativeWidth-1,Math.round((event.clientX-left)/w*nativeWidth))),y:Math.max(0,Math.min(nativeHeight-1,Math.round((event.clientY-top)/h*nativeHeight)))};
}
function applyDeviceDisplay(width,height){
  const phone=document.getElementById('live-frame').parentElement,stage=document.getElementById('monitor-stage');
  const preview=document.getElementById('region-frame');
  if(preview?.hidden===false&&preview.naturalWidth&&preview.naturalHeight){width=preview.naturalWidth;height=preview.naturalHeight}
  phone.dataset.displayWidth=width;phone.dataset.displayHeight=height;
  phone.classList.toggle('landscape',width>height);
  phone.style.aspectRatio=`${width}/${height}`;
  phone.style.marginLeft='0px';
  const fit=fitDeviceDisplay(width,height,stage.clientWidth*.92,stage.clientHeight-48);
  if(fit){phone.style.width=fit.width+'px';phone.style.height=fit.height+'px'}
  if(typeof state!=='undefined')renderOperationTrace(state.detail);
}

// Map native coordinates through screenshot cropping and object-fit: contain.
function deviceTraceGeometry(trace,rect,width,height,crop=[0,0,1,1]){
  if(!trace||!['tap','swipe'].includes(trace.type)||!width||!height||!rect.width||!rect.height||!trace.width||!trace.height)return null;
  const cw=crop[2]-crop[0],ch=crop[3]-crop[1];
  if(cw<=0||ch<=0)return null;
  const nativeRatio=(width/cw)/(height/ch);
  if(Math.abs(nativeRatio/(trace.width/trace.height)-1)>.05)return null;
  const scale=Math.min(rect.width/width,rect.height/height),w=width*scale,h=height*scale;
  const point=(x,y)=>({x:(rect.width-w)/2+(x/trace.width-crop[0])/cw*w,y:(rect.height-h)/2+(y/trace.height-crop[1])/ch*h});
  if(![trace.x,trace.y,...(trace.type==='swipe'?[trace.x2,trace.y2]:[])].every(Number.isFinite))return null;
  return {start:point(trace.x,trace.y),end:trace.type==='swipe'?point(trace.x2,trace.y2):null};
}
function renderOperationTrace(detail){
  const overlay=document.getElementById('operation-trace');if(!overlay)return;
  const video=document.getElementById('live-video'),isVideo=video&&!video.hidden;
  const surface=isVideo?video:document.getElementById('live-frame');
  const rect=surface.getBoundingClientRect();
  const width=isVideo?surface.width:(surface.naturalWidth||detail?.stream?.width);
  const height=isVideo?surface.height:(surface.naturalHeight||detail?.stream?.height);
  const geometry=deviceTraceGeometry(detail?.latest_input,rect,width,height,isVideo?[0,0,1,1]:(detail?.stream?.content_box||[0,0,1,1]));
  overlay.toggleAttribute('hidden',!geometry);if(!geometry)return;
  overlay.setAttribute('viewBox',`0 0 ${rect.width} ${rect.height}`);
  const {start,end}=geometry,trace=detail.latest_input,target=end||start;
  const key=JSON.stringify([trace.type,trace.x,trace.y,trace.x2,trace.y2,start,end,rect.width,rect.height]);
  if(overlay.traceKey===key)return;overlay.traceKey=key;
  const label=end?'拖拽落点':'点击';
  const description=end?`拖拽：(${trace.x}, ${trace.y}) → (${trace.x2}, ${trace.y2})`:`点击：(${trace.x}, ${trace.y})`;
  overlay.setAttribute('aria-label',description);
  overlay.innerHTML=`<title>${description}</title>`+(end?`<defs><marker id="trace-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto"><path d="M0 0 L10 5 L0 10" fill="#ffd166" stroke="none"/></marker></defs><line class="trace-path" x1="${start.x}" y1="${start.y}" x2="${end.x}" y2="${end.y}" marker-end="url(#trace-arrow)"/><circle class="trace-point" cx="${start.x}" cy="${start.y}" r="5"/>`:'')+`<circle class="trace-point" cx="${target.x}" cy="${target.y}" r="11"/><path d="M${target.x-16} ${target.y}h32 M${target.x} ${target.y-16}v32" stroke="#ffd166" stroke-width="1.5"/><text class="trace-label" x="${Math.max(6,Math.min(rect.width-58,target.x+17))}" y="${Math.max(16,Math.min(rect.height-6,target.y-17))}">${label}</text>`;
}
