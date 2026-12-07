import { tree, inferLocal, validateReply, confirmedPlan, agentMessages, binaryEye, solveRidge, predictGaze } from './core.mjs';

const $=s=>document.querySelector(s), esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let turn=tree.root,node='root',version=0,history=[],backups=[],busy=false,paused=false,remote=false,active=false,stream=null,controller=null,faceStop=null,recognition=null;
let lastInput=-Infinity,selectedScan=0,scanTimer=null,voiceRestart=null,eyeState={},eyeReadyAt=0,baselineSince=0,faceState={key:null,since:0,spent:false},faceArmed=false,gazeNeedsExit=true,gazeModel=null,gazeHold={index:null,since:0},gateHintAt=0,gazeExitSince=0,requestController=null,sensorVersion=0,speakingUntil=0,gazeBuf=[],gazeSmooth=null,gazeOutSince=0;
const gazeHint=t=>{const el=$('#gazeHint');if(!el)return;if(t){el.textContent=t;el.hidden=false;}else el.hidden=true;};
// Calibration survives page refreshes: ridge coefficients are tiny JSON in localStorage.
const GAZE_STORE='yiqiaoGazeModel';
function storeGazeModel(m){try{m?localStorage.setItem(GAZE_STORE,JSON.stringify({x:m.x,y:m.y})):localStorage.removeItem(GAZE_STORE);}catch{}}
function loadStoredGazeModel(){try{const s=localStorage.getItem(GAZE_STORE);if(!s)return null;const m=JSON.parse(s);return Array.isArray(m.x)&&Array.isArray(m.y)&&m.x.length===m.y.length&&m.x.every(Number.isFinite)?{x:m.x,y:m.y}:null;}catch{return null;}}
let calibration=null,calibrationTimer=null,reminders=new Map(),executed=new Set();
let longClosureSince=null;
let interacted=false,audioStream=null,micVersion=0,cameraPending=false,micPending=false;
let agentResponded=false;
let taskStart=0,requestFailed=false,pendingPayload=null;
function reveal(){const first=!interacted||$('#choiceSheet').hidden;interacted=true;document.body.classList.add('has-dialog');$('#choiceSheet').hidden=false;if(first)requestAnimationFrame(()=>window.scrollTo({top:0,behavior:'instant'}));}
function syncMedia(){
 const camera=!!stream?.getVideoTracks().some(t=>t.readyState==='live');
 const mic=!!audioStream?.getAudioTracks().some(t=>t.readyState==='live');
 active=camera||mic;
 $('#cameraOrbit').classList.toggle('live',camera);
 $('#cameraToggle').setAttribute('aria-pressed',String(camera));
 $('#micToggle').setAttribute('aria-pressed',String(mic));
 $('#camStatus').textContent=camera?'摄像头已开启':'摄像头已关闭';
 $('#micLabel').textContent='语音'; $('#micToggle').setAttribute('aria-label',mic?'关闭语音输入':'开启语音输入'); $('#cameraToggle').setAttribute('aria-label',camera?'关闭摄像头':'开启摄像头');
 $('#sessionToggle').textContent=paused?'恢复摄像头与语音':active?'输入方式已开启':'开启摄像头与语音';
 $('#pauseSession').setAttribute('aria-label',paused?'恢复会话（触摸与键盘）':'暂停会话');
 $('#pauseSession').setAttribute('aria-pressed',String(paused)); $('#pauseSession').innerHTML=paused?'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="m9 5 11 7-11 7Z"/></svg>':'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="M9 5v14M15 5v14"/></svg>';
}
function resumeTouch(){paused=false;document.body.classList.remove('paused-session');syncMedia();startScan();}

const notice=message=>{$('#notice').textContent=message;};
function speak(text,force=false){
  if((!force&&!$('#readAloud').checked)||!window.speechSynthesis)return false;
  speechSynthesis.cancel();const utterance=new SpeechSynthesisUtterance(text);utterance.lang='zh-CN';utterance.rate=.88;
  utterance.onend=()=>{speakingUntil=performance.now()+500;};
  utterance.onerror=event=>{speakingUntil=performance.now()+500;if(!['canceled','interrupted'].includes(event.error))notice('朗读不可用；文字与其他输入仍可使用。');};
  speechSynthesis.speak(utterance);return true;
}
function render(){
 eyeState={};eyeReadyAt=performance.now()+1800;faceState={key:null,since:0,spent:false};faceArmed=false;gazeNeedsExit=true;gazeExitSince=0;gazeHold={index:null,since:0};gazeBuf=[];gazeSmooth=null;gazeHint($('#eyeMode')?.value==='gaze'?'注视选项停留 1.5 秒即可选择':'');
 document.body.classList.toggle('busy',busy);
 const result=!requestFailed&&turn.kind==='result',plan=!requestFailed&&turn.kind==='plan';
 const question=requestFailed?'刚才没有完成，要再试一次吗？':result?'这次需求的结果':plan?'是这个意思吗？':turn.question;
 const options=requestFailed?['重试理解','修改需求']:result?['表达另一个需求','查看本页提醒']:plan?['确认，开始执行','还需要修改']:turn.options;
 $('#sheetStage').textContent=busy?'正在理解，请稍等…':paused?'已暂停，需求已保留':requestFailed?'需要再试一次':result?'执行反馈':plan?'执行前确认':'一起确认一下';
 $('#dialog').innerHTML=`<h2 tabindex="-1">${esc(question)}</h2>${plan?`<div class="result-card"><p>${esc(turn.summary)}</p><small>${turn.tool==='mobile'?'手机执行器尚未接入，本次只保留任务，不会实际操作手机。':turn.tool==='reminder'?'提醒仅在此页面保持开启期间有效。':'确认后将通过本机语音朗读。'}</small></div>`:result?`<div class="result-card"><p>${esc(turn.message)}</p></div>`:''}<div class="binary-options" role="group" aria-label="本轮两个选项">${options.map((label,i)=>`<button id="option${i}" class="option" data-choice="${i}" ${busy||paused?'disabled':''}><span class="number" aria-hidden="true">${i+1}</span><span>${esc(label)}</span></button>`).join('')}</div><span id="inputSource">${busy?'你可以继续编辑文字，待本轮返回后发送。':'可轻触、说“选一 / 选二”，或使用已设置的眼部交互。'}</span>`;
 $('#history').innerHTML=history.map(e=>`<li><strong>${e.role==='user'?'你':'意桥'}：</strong>${esc(e.content)}</li>`).join('');
 $('#undo').disabled=busy||paused||!backups.length||result;
 $('#sendText').disabled=busy||paused;$('#neither').disabled=busy||paused||requestFailed;$('#repeat').disabled=busy||paused;
 $('#agentStatus').textContent=remote?(agentResponded?'模型代理 · 已响应':'模型已配置 · 待实际响应验证'):'本地演示 · 模型未连接';
 $('#localAgent').hidden=!remote;
 selectedScan=0;highlightScan();
 if(interacted&&!paused&&!result&&!busy&&!$('#choiceSheet').hidden)speak(`${question}。${plan?turn.summary+'。':''}选项一，${options[0]}。选项二，${options[1]}。`);
}
function snapshot(){return {turn:structuredClone(turn),node,history:structuredClone(history),taskStart};}
function update(next){turn=next;requestFailed=false;pendingPayload=null;version++;render();}
function beginTask(){taskStart=history.length;backups=[];pendingPayload=null;requestFailed=false;lastInput=-Infinity;}
function highlightScan(){
  for(let i=0;i<2;i++)$(`#option${i}`)?.classList.toggle('scanning',!!scanTimer&&selectedScan===i);
}
function startScan(){clearInterval(scanTimer);scanTimer=null;if($('#scan').checked&&!paused){scanTimer=setInterval(()=>{if(!busy){selectedScan=1-selectedScan;highlightScan();}},3500);}highlightScan();}
const agentErrors={
  agent_not_configured:'模型配置尚未完整，请填写本地配置并重启服务。',
  agent_auth_failed:'模型密钥无效，或模型服务尚未开通：请到阿里云百炼控制台确认已开通 qwen-plus（首次免费开通），再重试。',
  invalid_agent_response:'模型回复格式异常，请重试一次。',
  agent_balance_required:'模型账户余额不足，请检查服务商账户。',
  agent_model_not_found:'模型名称或接口地址不可用，请检查配置。',
  agent_rate_limited:'模型请求较多，请稍等片刻再重试。',
  agent_timeout:'模型响应超时，可以重试或修改需求。',
  agent_network_error:'暂时无法连接模型，请检查网络后重试。',
  agent_response_truncated:'模型回复未完整返回，可以缩短需求后重试。',
  invalid_agent_response:'模型暂未返回有效结果，可以重试理解。',
  invalid_agent_payload:'当前需求无法提交，请返回上一步或重新表达。',
};
async function askModel(retry=false){
  if(busy||paused||!remote)return;
  const payload=retry&&pendingPayload?pendingPayload:{messages:agentMessages(history.slice(taskStart))};
  if(!retry&&(turn.kind==='question'||turn.kind==='plan'))payload.currentTurn=validateReply(turn);
  pendingPayload=payload;
  const current=version;requestController?.abort();const controller=new AbortController();requestController=controller;
  const timeout=setTimeout(()=>controller.abort(),25000);busy=true;requestFailed=false;notice('');render();
  try{
    const response=await fetch('/api/agent/turn',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload),signal:controller.signal});
    const body=await response.json();
    if(!response.ok){const error=new Error('model');error.code=body?.error;throw error;}
    let reply;
    try{reply=validateReply(body);}catch{const error=new Error('model');error.code='invalid_agent_response';throw error;}
    if(version!==current||paused)return;
    history.push({role:'assistant',content:reply.kind==='question'?reply.question+'（'+reply.options.join(' / ')+'）':reply.summary+'（等待确认）'});
    busy=false;agentResponded=true;update(reply);
  }catch(error){if(version===current&&!paused){busy=false;requestFailed=true;version++;render();notice((error.name==='AbortError'?agentErrors.agent_timeout:agentErrors[error.code]||'模型连接暂不可用，请稍后重试。')+' 原话和对话仍保留，尚未执行任务。');}}
  finally{clearTimeout(timeout);if(version===current){busy=false;}}
}
async function choose(index,source,expected=version){
  const now=performance.now();if(!interacted||$('#choiceSheet').hidden||![0,1].includes(index)||busy||paused||expected!==version||now-lastInput<800)return;
  lastInput=now;$('#inputSource').textContent=`本次回应：${source}`;
  if(requestFailed){
    if(index===0){await askModel(true);return;}
    requestFailed=false;pendingPayload=null;node='root';update(tree.root);notice('可以补充或修改刚才的需求。');$('#requestText').focus();return;
  }
  if(turn.kind==='result'){
    if(index===1){notice(reminders.size?`本页有 ${reminders.size} 个待触发提醒；说“取消提醒”或输入该指令可清空。`:'本页没有待触发提醒。');return;}
    beginTask();node='root';update(tree.root);return;
  }
  const current=turn;backups.push(snapshot());
  if(current.kind==='plan'){
    if(index===1){history.push({role:'user',content:'不对，请重新澄清，不要执行。'});node='root';if(remote)await askModel();else update(tree.root);return;}
    const approved=confirmedPlan({...current,version},index,version), id=version;
    if(executed.has(id))return;executed.add(id);busy=true;
    let message;
    if(approved.tool==='speak')message=speak(approved.text,true)?'已提交本机朗读。是否听到声音取决于设备音量与语音引擎。':'未能启动朗读：设备不支持语音合成。';
    if(approved.tool==='reminder'){
      const timer=setTimeout(()=>{reminders.delete(id);notice(`提醒：${approved.text}`);speak(approved.text);},approved.delaySeconds*1000);reminders.set(id,timer);
      message=`已建立本页提醒：${approved.delaySeconds} 秒后“${approved.text}”。请保持页面开启；暂停会话不会取消已确认的提醒，可用“取消提醒”清空。`;
    }
    if(approved.tool==='mobile')message='未执行：当前没有连接手机执行器。已明确的任务仍保留，不会显示为成功。';
    busy=false;history.push({role:'assistant',content:message});
    update({kind:'result',message});return;
  }
  const content=current.question+'（'+current.options.join(' / ')+'）';
  if(history.at(-1)?.role!=='assistant'||history.at(-1)?.content!==content)history.push({role:'assistant',content});
  history.push({role:'user',content:current.options[index]});
  if(remote){await askModel();return;}
  node=current.next[index];update(tree[node]);
}
function undo(){if(busy||paused)return;const old=backups.pop();if(!old)return;node=old.node;history=old.history;taskStart=old.taskStart;update(old.turn);notice('已退回上一步；没有执行新的动作。');}
async function submit(text,source){
  text=text.trim();if(!text||text.length>2000)return;
  if(/^(暂停|停止)[。！!\s]*$/.test(text)){pause();return;}
  if(/^取消提醒[。！!\s]*$/.test(text)){for(const timer of reminders.values())clearTimeout(timer);reminders.clear();notice('已取消本页全部提醒。');return;}
  if(/^(返回|不对|上一步)[。！!\s]*$/.test(text)){undo();return;}
  if(paused||busy){notice(paused?'会话已暂停，请先点击右上角恢复。':'正在处理上一条，你的文字仍保留。');return;}
  if(/^重试[。！!\s]*$/.test(text)&&requestFailed){await askModel(true);return;}
  reveal();
  if(/^(一|第一个|选一|选项一|1)[。！!\s]*$/.test(text)){await choose(0,source);return;}
  if(/^(二|第二个|选二|选项二|2)[。！!\s]*$/.test(text)){await choose(1,source);return;}
  if(/^校准眼动[。！!\s]*$/.test(text)){beginCalibration();return;}
  if(turn.kind==='result'){beginTask();node='root';turn=tree.root;}
  backups.push(snapshot());history.push({role:'user',content:text});
  if(remote)await askModel();else{node=inferLocal(text);update(tree[node]);notice('本地演示代理仅支持预置需求；开放需求理解需连接模型。原话已保留。');}
}
function stopCamera(){
 sensorVersion++;controller?.abort();faceStop?.();faceStop=null;
 const old=stream;stream=null;old?.getTracks().forEach(t=>{t.onended=null;t.stop();});
 $('#preview').srcObject=null;baselineSince=0;longClosureSince=null;gazeModel=null;
 gazeHold={index:null,since:0};$('#gazeCursor').hidden=true;cancelCalibration();
 $('#sensorStatus').textContent='摄像头已关闭，触摸与键盘仍可用。';syncMedia();
}
function stopMic(){
 micVersion++;clearTimeout(voiceRestart);const oldRecognition=recognition;recognition=null;
 try{oldRecognition?.abort();}catch{}
 const old=audioStream;audioStream=null;old?.getTracks().forEach(t=>{t.onended=null;t.stop();});
 $('#micStatus').textContent='语音已关闭';syncMedia();
}
function stopMedia(){stopCamera();stopMic();}
function pause(){
 const interrupted=busy&&remote;
 paused=true;version++;busy=false;requestController?.abort();stopMedia();clearInterval(scanTimer);scanTimer=null;window.speechSynthesis?.cancel();
 if(interrupted)requestFailed=true;
 document.body.classList.add('paused-session');render();syncMedia();notice('已暂停并关闭音视频，当前需求和文字保留。点击右上角可恢复。');
}
function startRecognition(generation){
 const Recognition=window.SpeechRecognition||window.webkitSpeechRecognition;
 if(!Recognition)return;
 const session=new Recognition();recognition=session;session.lang='zh-CN';session.continuous=true;session.interimResults=false;
 session.onstart=()=>{if(generation===micVersion){$('#micStatus').textContent='语音转写已开始';syncMedia();}};
 session.onresult=event=>{
  if(generation!==micVersion||paused||window.speechSynthesis?.speaking||performance.now()<speakingUntil)return;
  for(let i=event.resultIndex;i<event.results.length;i++)if(event.results[i].isFinal){const text=event.results[i][0].transcript;$('#requestText').value=text;submit(text,'语音');}
 };
 session.onerror=event=>{
  if(generation!==micVersion||event.error==='aborted')return;
  if(event.error==='no-speech'){$('#micStatus').textContent='暂未听到声音，仍在等待';return;}
  stopMic();$('#micStatus').textContent='语音转写未连接，可检查浏览器和网络后重试';notice('语音暂不可用，摄像头、触摸和键盘不受影响。');
 };
 session.onend=()=>{if(audioStream&&!paused&&generation===micVersion)voiceRestart=setTimeout(()=>startRecognition(generation),700);};
 try{session.start();}catch{stopMic();notice('语音启动失败，可以继续打字或选择。');}
}
async function startMic(){
 if(micPending||audioStream)return;
 const Recognition=window.SpeechRecognition||window.webkitSpeechRecognition;
 if(!Recognition){$('#micStatus').textContent='当前浏览器不支持语音转写';notice('当前浏览器不支持语音转写，触摸、键盘和摄像头仍可用。');return;}
 micPending=true;$('#micToggle').disabled=true;const generation=++micVersion;
 try{
  if(!navigator.mediaDevices?.getUserMedia)throw new Error('media unavailable');
  const granted=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true},video:false});
  if(generation!==micVersion||paused){granted.getTracks().forEach(t=>t.stop());return;}
  audioStream=granted;granted.getTracks().forEach(t=>t.onended=()=>{if(generation===micVersion){stopMic();notice('麦克风连接已结束，其他输入仍可用。');}});
  $('#micStatus').textContent='麦克风已授权，正在连接转写';syncMedia();startRecognition(generation);
 }catch{if(generation===micVersion){$('#micStatus').textContent='麦克风未开启';notice('麦克风未开启，请检查设备或授权。也可以继续选择和打字。');}}
 finally{micPending=false;$('#micToggle').disabled=false;syncMedia();}
}
async function startCamera(){
 if(cameraPending||stream)return;
 cameraPending=true;$('#cameraToggle').disabled=true;const generation=++sensorVersion;
 try{
  if(!navigator.mediaDevices?.getUserMedia)throw new Error('media unavailable');
  const granted=await navigator.mediaDevices.getUserMedia({audio:false,video:{facingMode:'user',width:{ideal:640}}});
  if(generation!==sensorVersion||paused){granted.getTracks().forEach(t=>t.stop());return;}
  stream=granted;controller=new AbortController();$('#preview').srcObject=granted;await $('#preview').play();syncMedia();
  if($('#eyeMode').value==='gaze'&&!gazeModel)gazeModel=loadStoredGazeModel(); // refresh-proof calibration
  granted.getTracks().forEach(t=>t.onended=()=>{if(generation===sensorVersion){stopCamera();notice('摄像头连接已结束，其他输入仍可用。');}});
  $('#sensorStatus').textContent='摄像头预览已开启，画面不上传。';
  if($('#eyeMode').value!=='system'||$('#faceMode').value==='on')await startDetector(generation);
 }catch{if(generation===sensorVersion){if(stream)stopCamera();notice('摄像头未开启，请检查设备或授权。语音、触摸和键盘可继续使用。');}}
 finally{cameraPending=false;$('#cameraToggle').disabled=false;syncMedia();}
}
let detectorPending=false;
async function startDetector(generation=sensorVersion){
 if(!stream||faceStop||detectorPending)return;
 detectorPending=true;
 try{
  const {observeFace}=await import('./sensors.js');if(generation!==sensorVersion)return;
  const stop=await observeFace($('#preview'),stream,processFrame,message=>{if(generation===sensorVersion)$('#sensorStatus').textContent=message;},controller.signal);
  if(generation!==sensorVersion){stop();return;}faceStop=stop;
 }catch{if(generation===sensorVersion){$('#sensorStatus').textContent='预览可用，眼部组件未连接；可稍后重试。';notice('摄像头预览正常；眼部识别组件尚未连接，暂用触摸、语音或键盘。');}}
 finally{detectorPending=false;}
}
async function startMedia(audio=true,video=true){
 resumeTouch();reveal();render();$('#sessionToggle').disabled=true;
 notice('正在请求输入权限。拒绝其中一项不会关闭其他方式。');
 await Promise.allSettled([audio?startMic():Promise.resolve(),video?startCamera():Promise.resolve()]);
 $('#sessionToggle').disabled=false;syncMedia();
}
function processFrame(frame){
  if(paused||$('#settingsDialog').open||$('#historyDialog').open)return;
  if($('#eyeMode').value!=='system'&&frame.eyes==='closed'){longClosureSince??=frame.now;if(frame.now-longClosureSince>=4000){pause();return;}}
  else longClosureSince=null;
  if(frame.eyes==='lost'){
    baselineSince=0;eyeState={};faceState={key:null,since:0,spent:false};gazeHold={index:null,since:0};gazeBuf=[];gazeSmooth=null;gazeOutSince=0;$('#gazeCursor').hidden=true;
    $('#sensorStatus').textContent='双眼追踪丢失：已停止接收眼部和表情选择；恢复后重新稳定 2 秒。';return;
  }
  if(!baselineSince)baselineSince=frame.now;
  if(frame.now-baselineSince<2000)return;
  if(calibration){calibration.frames.push(frame);return;}
  if(!interacted||$('#choiceSheet').hidden||!$('#option0')||busy||frame.now<eyeReadyAt){
    if($('#calibration').hidden&&frame.now-gateHintAt>1500){gateHintAt=frame.now;
      const msg=!interacted?'眼动已校准：说出第一句话后，视线选择自动启用。':busy?'正在思考，请稍候。':'先进行一次表达，出现选项后即可用视线选择。';
      $('#sensorStatus').textContent=msg;gazeHint($('#eyeMode').value==='gaze'?msg:'');
    }
    return;
  }
  const mode=$('#eyeMode').value;
  if(mode==='binary'){
    if(window.speechSynthesis?.speaking||frame.now<speakingUntil)return;
    eyeState=binaryEye(eyeState,frame.eyes,frame.now,version);
    $('#sensorStatus').textContent=eyeState.phase==='ready'?'已准备选择：睁眼保持 2 秒选 1；闭眼保持 1.2 秒选 2。':'每一轮先主动闭眼约 1 秒再睁开，准备选择；阅读时睁眼不会直接选中。';
    if(eyeState.pick!==null&&eyeState.pick!==undefined)choose(eyeState.pick,'眼部二选一',version);
  }
  if(mode==='gaze'){
    const speaking=!!window.speechSynthesis?.speaking||frame.now<speakingUntil;
    const point=frame.eyes==='open'?predictGaze(gazeModel,frame.features):null;
    if(!point||point.x<0||point.x>1||point.y<0||point.y>1){gazeHold={index:null,since:0};gazeBuf=[];gazeSmooth=null;gazeOutSince=0;$('#gazeCursor').hidden=true;return;}
    // 信号处理：5帧中位数去尖刺 + 指数平滑去抖动
    gazeBuf.push(point);if(gazeBuf.length>5)gazeBuf.shift();
    const xs=gazeBuf.map(p=>p.x).sort((a,b)=>a-b),ys=gazeBuf.map(p=>p.y).sort((a,b)=>a-b);
    const mx=xs[Math.floor(xs.length/2)],my=ys[Math.floor(ys.length/2)];
    if(!gazeSmooth)gazeSmooth={x:mx,y:my};else gazeSmooth={x:gazeSmooth.x+(mx-gazeSmooth.x)*.35,y:gazeSmooth.y+(my-gazeSmooth.y)*.35};
    const nx=gazeSmooth.x,ny=gazeSmooth.y;
    if(nx<0||nx>1||ny<0||ny>1){gazeHold={index:null,since:0};gazeOutSince=0;$('#gazeCursor').hidden=true;return;}
    const x=nx*innerWidth,y=ny*innerHeight,cursor=$('#gazeCursor');cursor.hidden=false;cursor.style.setProperty('--cursor-x',`${x}px`);cursor.style.setProperty('--cursor-y',`${y}px`);
    const hit=[0,1].find(i=>{const r=$(`#option${i}`).getBoundingClientRect();return x>=r.left&&x<=r.right&&y>=r.top&&y<=r.bottom;});
    // 吸附：视线落入某选项范围时，光标直接锁定到按钮中心——绕开像素级精度问题，反馈更明确
    let x2=x,y2=y;
    if(hit!==undefined){const r=$(`#option${hit}`).getBoundingClientRect();x2=r.left+r.width/2;y2=r.top+r.height/2;}
    cursor.hidden=false;cursor.style.setProperty('--cursor-x',`${x2}px`);cursor.style.setProperty('--cursor-y',`${y2}px`);
    const index=hit;
    for(let i=0;i<2;i++)$(`#option${i}`).classList.toggle('target-focus',i===index);
    if(index===undefined){gazeNeedsExit=false;gazeExitSince=0;if(!gazeOutSince)gazeOutSince=frame.now;else if(frame.now-gazeOutSince>400){gazeHold={index:null,since:0};}return;}
    gazeOutSince=0;
    if(gazeNeedsExit){
      if(!gazeExitSince)gazeExitSince=frame.now;
      if(frame.now-gazeExitSince>2500){gazeNeedsExit=false;gazeExitSince=0;}
      else{const m='请先将视线移开选项再回看；或保持注视 2.5 秒直接确认。';$('#sensorStatus').textContent=m;gazeHint(m);return;}
    }
    if(speaking){gazeHold={index:null,since:0};const m='正在朗读，先看准选项；朗读结束后停留 1.5 秒即可选择。';$('#sensorStatus').textContent=m;gazeHint(m);return;}
    if(gazeHold.index!==index){
      // 切换防抖：新目标需连续看住 400ms 才接管计时，单帧飘移不清零原进度
      if(gazeHold.cand!==index){gazeHold.cand=index;gazeHold.candSince=frame.now;}
      else if(frame.now-gazeHold.candSince>400)gazeHold={index,since:frame.now,cand:index,candSince:frame.now};
    }
    else if(frame.now-gazeHold.since>1500){gazeHold={index:null,since:0,cand:null,candSince:0};choose(index,'校准后的注视停留',version);}
  }
  if($('#faceMode').value==='on'){
    if(window.speechSynthesis?.speaking||frame.now<speakingUntil)return;
    const key=frame.brow>.65&&frame.mouth<.35?0:frame.mouth>.65&&frame.brow<.35?1:null;
    if(key===null){faceArmed=true;faceState={key:null,since:0,spent:false};return;}
    if(!faceArmed)return;
    if(key!==faceState.key)faceState={key,since:frame.now,spent:false};
    else if(!faceState.spent&&frame.now-faceState.since>1200){faceState.spent=true;choose(key,'约定表情动作',version);}
  }
}
const calibrationPoints=[[.15,.2],[.5,.2],[.85,.2],[.15,.5],[.5,.5],[.85,.5],[.15,.8],[.5,.8],[.85,.8],[.28,.35],[.72,.65],[.5,.5]];
function cancelCalibration(){clearTimeout(calibrationTimer);calibration=null;$('#calibration').hidden=true;}
function beginCalibration(){
  if(!active||!stream?.getVideoTracks().length){$('#eyeMode').value='system';notice('请先开启摄像头，再校准注视位置。');return;}
  if(!baselineSince||performance.now()-baselineSince<2000){$('#eyeMode').value='system';notice('请等待双眼稳定可见，再开始校准。');return;}
  gazeModel=null;calibration={index:0,frames:[],samples:[],validation:[],validationIris:[],model:null,modelIris:null};$('#calibration').hidden=false;$('#cancelCalibration').focus();calibrationStep();
}
function calibrationStep(){
  if(!calibration)return;
  const point=calibrationPoints[calibration.index];calibration.frames=[];
  $('#calibrationDot').style.setProperty('--dot-x',point[0]);$('#calibrationDot').style.setProperty('--dot-y',point[1]);
  $('#calibrationTitle').textContent=calibration.index<9?`跟随圆点 · 校准 ${calibration.index+1}/9`:`继续看圆点 · 独立验证 ${calibration.index-8}/3`;
  const start=performance.now();
  calibrationTimer=setTimeout(()=>{
    if(!calibration)return;
    const frames=calibration.frames.filter(f=>f.now-start>900&&f.eyes==='open'&&f.features?.every(Number.isFinite));
    if(frames.length<10){cancelCalibration();$('#eyeMode').value='system';notice('视线校准未通过：有效样本不足。已关闭网页眼部选择，可重新校准。');return;}
    if(calibration.index<9){calibration.samples.push(...frames.map(f=>({features:f.features,target:point})));}
    else{
      const avgError=m=>{const errors=frames.map(f=>{const p=predictGaze(m,f.features);return p?Math.hypot(p.x-point[0],p.y-point[1]):Infinity;});return errors.reduce((a,b)=>a+b,0)/errors.length;};
      calibration.validation.push(avgError(calibration.model));
      calibration.validationIris.push(avgError(calibration.modelIris));
      const last=frames.at(-1);console.debug('[gaze诊断]',`点${calibration.index-8}`,`目标(${point[0]},${point[1]})`,`全模型预测`,predictGaze(calibration.model,last?.features),`虹膜预测`,predictGaze(calibration.modelIris,last?.features),`视线角`,last?.features?.slice(5).map(v=>v?.toFixed(3)));
    }
    calibration.index++;
    if(calibration.index===9){
      try{calibration.model={x:solveRidge(calibration.samples,0),y:solveRidge(calibration.samples,1)};}
      catch{cancelCalibration();notice('无法建立视线映射，请重新校准或使用睁闭眼选择。');return;}
      try{const irisSamples=calibration.samples.map(s=>({...s,features:s.features.slice(0,5)}));calibration.modelIris={x:solveRidge(irisSamples,0),y:solveRidge(irisSamples,1)};}catch{calibration.modelIris=null;}
    }
    if(calibration.index===calibrationPoints.length){
      const fullOk=Math.max(...calibration.validation)<.5;
      const irisOk=!!calibration.modelIris&&Math.max(...calibration.validationIris)<.5;
      const model=fullOk?calibration.model:irisOk?calibration.modelIris:null;
      const fullErr=calibration.validation.map(e=>Number.isFinite(e)?e.toFixed(2):'∞').join('/'),irisErr=calibration.validationIris.map(e=>Number.isFinite(e)?e.toFixed(2):'∞').join('/');
      cancelCalibration();gazeModel=model;$('#eyeMode').value=model?'gaze':'system';
      if(model){gazeNeedsExit=false;storeGazeModel(model);}else storeGazeModel(null);
      notice(model?(fullOk?'校准和独立验证通过：看向选项并停留 1.5 秒选择。它仍是实验性估计，不等于硬件眼动仪精度。':'校准通过（基础虹膜模式）：视线模型特征本次未达标，已自动用虹膜特征补位，精度可能稍低。'):`独立验证未通过（全模型误差 ${fullErr}，虹膜 ${irisErr}，判据：最大<0.5）；已关闭网页眼部选择。`);return;
    }
    calibrationStep();
  },2400);
}
document.addEventListener('click',event=>{
 const option=event.target.closest('[data-choice]');if(option){if(!interacted){reveal();render();}choose(Number(option.dataset.choice),'触摸 / 系统辅助点击',version);}
 const close=event.target.closest('[data-close]');if(close)document.getElementById(close.dataset.close).close();
});
$('#composer').onsubmit=event=>{event.preventDefault();submit($('#requestText').value,'文字');};
$('#requestText').onkeydown=event=>{if(event.key==='Enter'&&!event.shiftKey&&!event.isComposing){event.preventDefault();submit($('#requestText').value,'文字');}};
$('#requestText').onfocus=()=>$('#keyboardToggle').setAttribute('aria-pressed','true');
$('#requestText').onblur=()=>$('#keyboardToggle').setAttribute('aria-pressed','false');
$('#keyboardToggle').onclick=()=>{$('#requestText').focus();};
$('#showChoices').onclick=()=>{if(paused)resumeTouch();reveal();render();};
$('#hideChoices').onclick=()=>{$('#choiceSheet').hidden=true;document.body.classList.remove('has-dialog');window.speechSynthesis?.cancel();$('#showChoices').focus();};
$('#undo').onclick=undo;
$('#repeat').onclick=()=>speak($('#dialog h2').textContent+'。'+[...document.querySelectorAll('.option')].map(x=>x.textContent).join('。'),true);
$('#neither').onclick=()=>{if(busy||paused)return;backups.push(snapshot());history.push({role:'user',content:'这些选项都不符合，请重新澄清。'});if(remote)askModel();else{node='root';update(tree.root);notice('已回到需求入口。可以选择新方向，也可以补充一句话。');}};
$('#sessionToggle').onclick=()=>startMedia();
$('#pauseSession').onclick=()=>{if(paused){resumeTouch();render();notice('已恢复当前需求，音视频可分别重新开启。');}else pause();};
$('#cameraToggle').onclick=()=>{if(stream)stopCamera();else{resumeTouch();startCamera();}};
$('#micToggle').onclick=()=>{if(audioStream)stopMic();else{resumeTouch();startMic();}};
$('#settingsOpen').onclick=()=>{$('#settingsDialog').showModal();window.speechSynthesis?.cancel();};
$('#historyOpen').onclick=()=>$('#historyDialog').showModal();
$('#calibrate').onclick=async()=>{
 if(!stream){notice('先开启摄像头，再进行视线校准。');return;}
 $('#settingsDialog').close();$('#calibrate').disabled=true;
 const generation=sensorVersion;
 try{
  await startDetector();if(!faceStop||generation!==sensorVersion)return;
  notice('请保持双眼可见，稳定后会开始校准。');
  const deadline=performance.now()+6000;
  while(generation===sensorVersion&&!paused&&performance.now()<deadline&&(!baselineSince||performance.now()-baselineSince<2000))await new Promise(r=>setTimeout(r,150));
  if(generation===sensorVersion&&!paused)beginCalibration();
 }finally{$('#calibrate').disabled=false;}

};
$('#cancelCalibration').onclick=()=>{cancelCalibration();$('#eyeMode').value='system';notice('已取消校准，当前需求保留。');};
$('#scan').onchange=startScan;
$('#eyeMode').onchange=async()=>{
 eyeState={};gazeHold={index:null,since:0};$('#gazeCursor').hidden=true;
 if($('#eyeMode').value!=='system'&&stream)await startDetector();
 if($('#eyeMode').value==='gaze'&&!gazeModel)notice('请点击“校准注视位置”，完成校准后再使用。');
};
$('#faceMode').onchange=()=>{faceState={key:null,since:0,spent:false};faceArmed=false;if($('#faceMode').value==='on'&&stream)startDetector();};
$('#contrast').onchange=()=>document.documentElement.classList.toggle('high-contrast',$('#contrast').checked);
$('#localAgent').onclick=()=>{requestController?.abort();version++;busy=false;remote=false;beginTask();node='root';reveal();update(tree.root);$('#settingsDialog').close();notice('已切换本地固定需求树，对话记录仍保留。');};
$('#readAloud').onchange=()=>{if(!$('#readAloud').checked)window.speechSynthesis?.cancel();};
for(const modal of document.querySelectorAll('dialog'))modal.addEventListener('close',()=>{eyeState={};eyeReadyAt=performance.now()+1800;faceArmed=false;});
document.addEventListener('keydown',event=>{
 if($('#settingsDialog').open||$('#historyDialog').open)return;
 if(calibration){if(event.key==='Tab'){event.preventDefault();$('#cancelCalibration').focus();}if(event.key==='Escape'){$('#cancelCalibration').click();}return;}
 if(event.key==='Escape'){event.preventDefault();pause();return;}
 if(event.target.matches('input,textarea,select')||event.repeat)return;
 if(event.key==='1'||event.key==='2'){event.preventDefault();if(!interacted){reveal();render();return;}choose(Number(event.key)-1,'键盘');}
 if((event.code==='Space'||event.key==='Enter')&&$('#scan').checked){event.preventDefault();choose(selectedScan,'单开关扫描');}
});
window.addEventListener('resize',()=>{gazeModel=null;storeGazeModel(null);$('#gazeCursor').hidden=true;if(calibration)cancelCalibration();if($('#eyeMode').value==='gaze'){$('#eyeMode').value='system';notice('屏幕尺寸改变，请重新校准注视位置。');}});
document.addEventListener('visibilitychange',()=>{if(document.hidden)pause();});
window.addEventListener('pagehide',()=>{stopMedia();for(const timer of reminders.values())clearTimeout(timer);});
if(loadStoredGazeModel()){gazeModel=loadStoredGazeModel();$('#eyeMode').value='gaze';notice('已恢复上次的视线校准；如坐姿改变建议重新校准。');}
render();syncMedia();
fetch('/api/agent/config').then(r=>r.ok?r.json():null).then(config=>{if(config?.available){remote=true;$('#agentStatus').textContent='模型已配置 · 待实际响应验证';$('#localAgent').hidden=false;}}).catch(()=>{});
