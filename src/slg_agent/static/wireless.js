let wirelessSerial=null;
let wirelessBusy=false;
let wirelessPreset={};
function wirelessMessage(id,text,error=false){const el=$(id);el.hidden=!text;el.textContent=text;el.classList.toggle('error',error)}
function openWireless(preset){
  wirelessPreset=preset||{};
  if($('connect-dialog').open)$('connect-dialog').close();
  $('wireless-dialog').showModal();
}
document.querySelectorAll('.wireless-trigger').forEach(b=>b.onclick=()=>openWireless());
$('wireless-close').onclick=()=>{if(!wirelessBusy)$('wireless-dialog').close()};
$('wireless-dialog').addEventListener('cancel',e=>{if(wirelessBusy)e.preventDefault()});
function setWirelessBusy(busy){wirelessBusy=busy;$('wireless-dialog').querySelectorAll('button').forEach(b=>b.disabled=busy)}
// Pairing credentials are transient, sent only to the local ADB process and never stored.
$('wireless-pair-form').onsubmit=async e=>{
  e.preventDefault();if(wirelessBusy)return;
  const address=$('wireless-pair-address').value.trim(),code=$('wireless-code').value;
  $('wireless-code').value='';setWirelessBusy(true);wirelessMessage('wireless-pair-result','正在配对，请保持手机配对弹窗打开…');
  try{const result=await api('/api/wireless/pair',{method:'POST',body:JSON.stringify({address,code})});wirelessMessage('wireless-pair-result',result.message);toast('无线设备配对成功，请继续填写连接地址');$('wireless-connect-address').focus()}
  catch(error){wirelessMessage('wireless-pair-result',error.message,true)}finally{setWirelessBusy(false)}
};
$('wireless-connect-form').onsubmit=async e=>{
  e.preventDefault();if(wirelessBusy)return;
  setWirelessBusy(true);$('wireless-connected-actions').hidden=true;wirelessSerial=null;wirelessMessage('wireless-connect-result','正在连接并检查设备状态…');
  try{const result=await api('/api/wireless/connect',{method:'POST',body:JSON.stringify({address:$('wireless-connect-address').value.trim()})});wirelessSerial=result.serial;wirelessMessage('wireless-connect-result',result.message);$('wireless-connected-actions').hidden=false;await scanDevices();toast('Wi-Fi 设备已连接')}
  catch(error){wirelessMessage('wireless-connect-result',error.message,true)}finally{setWirelessBusy(false)}
};
$('wireless-attach').onclick=()=>{if(!wirelessSerial)return;$('wireless-dialog').close();openConnect(wirelessSerial,wirelessPreset)};
async function disconnectWireless(address){
  const result=await api('/api/wireless/disconnect',{method:'POST',body:JSON.stringify({address})});
  if(address===wirelessSerial){wirelessSerial=null;$('wireless-connected-actions').hidden=true;wirelessMessage('wireless-connect-result',result.message)}
  toast(result.message);await scanDevices();
}
$('wireless-disconnect').onclick=async()=>{if(!wirelessSerial||wirelessBusy)return;setWirelessBusy(true);try{await disconnectWireless(wirelessSerial)}catch(e){wirelessMessage('wireless-connect-result',e.message,true)}finally{setWirelessBusy(false)}};
document.addEventListener('click',async e=>{const b=e.target.closest('[data-wireless-disconnect]');if(!b)return;b.disabled=true;try{await disconnectWireless(b.dataset.wirelessDisconnect)}catch(error){toast(error.message,true)}finally{b.disabled=false}});
// Erase the code when dismissing or navigating away; do not put it in localStorage.
$('wireless-dialog').addEventListener('close',()=>{$('wireless-code').value=''});

$('wireless-tcpip-form').onsubmit=async e=>{e.preventDefault();if(wirelessBusy)return;setWirelessBusy(true);wirelessMessage('wireless-tcpip-result','正在通过 USB 设置设备调试端口…');try{const result=await api('/api/wireless/tcpip',{method:'POST',body:JSON.stringify({serial:$('wireless-usb-serial').value.trim(),port:Number($('wireless-usb-port').value)})});wirelessMessage('wireless-tcpip-result',result.message);toast('TCP/IP 已启用，请继续填写手机连接地址')}catch(error){wirelessMessage('wireless-tcpip-result',error.message,true)}finally{setWirelessBusy(false)}};

$('wireless-connect-address').addEventListener('input',()=>{wirelessSerial=null;$('wireless-connected-actions').hidden=true;wirelessMessage('wireless-connect-result','')});
