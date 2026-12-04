// Optional audio ASR. A transcript stays separate from the task until the user accepts it.
export function createSpeechRecorder({mode,paused,busy,startMic,releaseMic,onUse}) {
  const $=selector=>document.querySelector(selector);
  let config={available:false,adapted_available:false},state='idle',recorder=null;
  let generation=0,request=null,limit=null,captured=null;
  const messages={
    speech_dependencies_missing:'语音服务缺少推理依赖，请检查后端安装。',
    speech_model_missing:'通用中文模型尚未配置，请先配置模型。',
    adapted_model_missing:'中文构音适配模型尚未训练或配置。',
    invalid_audio:'录音格式无法读取，请重新录音。',
    audio_too_short:'录音过短，请重新说一遍。',
    audio_too_long:'这段录音超过一分钟，请分成两段表达。',
    no_speech:'没有识别到可确认的语音内容，请重新录音。',
    speech_busy:'语音服务正在处理其他录音，请稍后重试。',
    speech_model_invalid:'语音模型文件无法加载，请检查后端配置。',
    speech_inference_failed:'语音识别未完成，请重新录音或改用文字。',
    speech_timeout:'语音服务响应超时，请检查服务后重新录音。',
    speech_service_unavailable:'语音服务未启动，请先启动语音服务。',
    speech_configuration_invalid:'语音服务地址配置不正确，请检查后端配置。',
    invalid_speech_response:'语音服务返回了无法使用的结果，请重新录音。',
  };
  const status=text=>{$('#speechStatus').textContent=text;$('#micStatus').textContent=text;};
  function available(){return mode()==='general'?config.available:mode()==='dysarthric'?config.adapted_available:true;}
  function sync(){
    const enabled=mode()!=='browser';
    $('#speechPanel').hidden=!enabled;
    $('#speechRecord').textContent=state==='recording'?'说完了，识别':state==='recognizing'?'正在识别…':state==='captured'?'识别这段录音':'开始录音';
    $('#speechRecord').disabled=paused()||busy()||['recognizing','stopping'].includes(state)||!available();
    $('#speechCancel').hidden=!['recording','recognizing','captured','stopping'].includes(state);
    $('#speechUse').disabled=paused()||busy();
  }
  function cancel(release=true){
    generation++;clearTimeout(limit);limit=null;request?.abort();request=null;
    const old=recorder;recorder=null;
    if(old&&old.state!=='inactive'){try{old.stop();}catch{}}
    captured=null;state='idle';$('#speechReview').hidden=true;
    if(release)releaseMic();sync();
  }
  async function recognize(blob,token,selectedMode){
    if(token!==generation||paused())return;
    state='recognizing';status('正在识别录音，请等待；文字不会自动发送。');sync();
    const abort=new AbortController();request=abort;
    const timeout=setTimeout(()=>abort.abort(),120000);
    try{
      const response=await fetch('/api/speech/transcribe?mode='+encodeURIComponent(selectedMode),{
        method:'POST',headers:{'Content-Type':blob.type||'audio/webm'},body:blob,signal:abort.signal,
      });
      const result=await response.json();
      if(!response.ok){const error=new Error('speech');error.code=result?.error;throw error;}
      if(typeof result.text!=='string'||!result.text.trim()||result.text.length>2000||
         result.mode!==selectedMode||result.language!=='zh'||
         (selectedMode==='dysarthric'&&result.adapted!==true)){
        const error=new Error('speech');error.code='invalid_speech_response';throw error;
      }
      if(token!==generation||paused()||mode()!==selectedMode)return;
      $('#speechTranscript').value=result.text;
      $('#speechEngine').textContent=selectedMode==='dysarthric'?'中文构音适配模型 · 原始转写':'通用中文模型 · 原始转写';
      $('#speechReview').hidden=false;
      status('请核对或修改转写，再放入输入框；点击发送后才会理解需求。');
    }catch(error){
      if(token===generation&&!paused())status(error.name==='AbortError'?messages.speech_timeout:messages[error.code]||'语音服务暂不可用，请检查连接后重新录音。');
    }finally{
      clearTimeout(timeout);
      if(token===generation){request=null;captured=null;state='idle';sync();}
    }
  }
  function finish(upload=true){
    if(state!=='recording'||!recorder)return;
    recorder.submitWhenStopped=upload;
    state='stopping';clearTimeout(limit);limit=null;
    try{recorder.stop();sync();}catch{cancel();status('录音已中断，请重新录音。');}
  }
  function start(stream){
    if(paused()||busy()||!available()){releaseMic();return false;}
    cancel(false);
    const token=++generation,selectedMode=mode(),chunks=[];
    try{
      if(!window.MediaRecorder)throw new Error('unsupported');
      const types=['audio/webm;codecs=opus','audio/ogg;codecs=opus','audio/mp4'];
      const mimeType=types.find(type=>MediaRecorder.isTypeSupported?.(type));
      const current=new MediaRecorder(stream,mimeType?{mimeType}:{});
      recorder=current;state='recording';$('#speechReview').hidden=true;
      current.ondataavailable=event=>{if(token===generation&&event.data?.size)chunks.push(event.data);};
      current.onerror=()=>{
        if(token!==generation)return;
        cancel();status('录音设备发生错误，请重新开启麦克风。');
      };
      current.onstop=()=>{
        if(token!==generation)return;
        recorder=null;clearTimeout(limit);limit=null;
        const blob=new Blob(chunks,{type:current.mimeType||chunks[0]?.type||'audio/webm'});
        state='captured';captured={blob,token,selectedMode};releaseMic();sync();
        if(!blob.size){captured=null;state='idle';status('录音为空，请重新录音。');sync();return;}
        if(current.submitWhenStopped)recognize(blob,token,selectedMode);
        else status('录音已达时长上限，已停止。可点击“识别这段录音”或取消。');
      };
      window.speechSynthesis?.cancel();current.start();
      // Stop below the server's 60-second limit; reaching the limit does not upload automatically.
      limit=setTimeout(()=>finish(false),59000);
      status('正在录音，可以停顿；说完后点击“说完了，识别”。单次最多约一分钟。');sync();return true;
    }catch{
      cancel();status('当前浏览器无法录制音频，可切换浏览器语音或文字输入。');return false;
    }
  }
  async function refresh(){
    try{
      const response=await fetch('/api/speech/config');
      if(!response.ok)throw new Error('configuration');
      const result=await response.json();
      config={available:result.available===true,adapted_available:result.adapted_available===true};
      $('#speechModeGeneral').disabled=!config.available;
      $('#speechModeAdapted').disabled=!config.adapted_available;
      $('#speechConfigStatus').textContent=config.adapted_available?'中文构音适配模型已配置，识别效果需用本人录音验证。':config.available?'通用中文模型已配置；中文构音适配模型尚未训练或配置。':'语音服务未就绪；启动服务并配置中文模型后可重新检查。';
    }catch{
      config={available:false,adapted_available:false};
      $('#speechModeGeneral').disabled=true;$('#speechModeAdapted').disabled=true;
      $('#speechConfigStatus').textContent='语音服务暂未连接；浏览器语音和文字仍可使用。';
    }
    sync();
  }
  $('#speechRecord').onclick=()=>{
    if(state==='recording')finish();
    else if(state==='captured'&&captured)recognize(captured.blob,captured.token,captured.selectedMode);
    else startMic();
  };
  $('#speechCancel').onclick=()=>{cancel();status('已取消本次录音或识别，尚未发送需求。');};
  $('#speechDiscard').onclick=()=>{cancel();status('已丢弃转写，可以重新录音。');};
  $('#speechUse').onclick=()=>{
    if(paused()||busy())return;
    const text=$('#speechTranscript').value.trim();
    if(!text){status('请先输入或保留需要表达的内容。');return;}
    onUse(text);$('#speechReview').hidden=true;status('转写已放入输入框；确认无误后点击发送。');
  };
  $('#speechRefresh').onclick=refresh;
  sync();refresh();
  return {start,cancel,sync,finish,available,recording:()=>state==='recording'};
}
