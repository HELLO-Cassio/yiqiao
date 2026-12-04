const {chromium}=require('playwright');
const assert=require('node:assert/strict'),path=require('node:path'),fs=require('node:fs');
const {spawn}=require('node:child_process');
let server,browser;
const checks=[];
const check=(name,value)=>{assert.ok(value,name);checks.push(name);};
async function startServer(){
 server=spawn(process.env.PYTHON||'python',['-u','start.py','--no-browser','--port','0'],{cwd:path.resolve(__dirname,'..'),env:{...process.env,YIQIAO_AGENT_API_KEY:'',YIQIAO_AGENT_BASE_URL:'',YIQIAO_AGENT_MODEL:'',YIQIAO_SPEECH_AUTOSTART:'0'},stdio:['ignore','pipe','ignore']});
 return new Promise((resolve,reject)=>{let text='';const timer=setTimeout(()=>reject(new Error('Server startup timeout')),10000);server.on('error',reject);server.stdout.on('data',chunk=>{text+=chunk;const match=text.match(/http:\/\/127\.0\.0\.1:\d+/);if(match){clearTimeout(timer);resolve(match[0]);}});});
}
(async()=>{
 const host=await startServer();
 browser=await chromium.launch({...(process.env.BROWSER_PATH?{executablePath:process.env.BROWSER_PATH}:process.platform==='win32'?{channel:'msedge'}:{}),headless:true});
 const context=await browser.newContext({viewport:{width:390,height:844},reducedMotion:'reduce'}),errors=[];
 await context.addInitScript(()=>{
  window.spoken=[];window.speechSynthesis.speak=utterance=>window.spoken.push(utterance.text);window.speechSynthesis.cancel=()=>{};
  window.recorders=[];window.tracks=[];
  Object.defineProperty(window,'SpeechRecognition',{configurable:true,value:undefined});
  Object.defineProperty(window,'webkitSpeechRecognition',{configurable:true,value:undefined});
  Object.defineProperty(navigator.mediaDevices,'getUserMedia',{configurable:true,value:async()=>{
   const track={readyState:'live',onended:null,stop(){this.readyState='ended';}};window.tracks.push(track);
   return {getTracks:()=>[track],getAudioTracks:()=>[track]};
  }});
  class Recorder{
   static isTypeSupported(type){return type==='audio/webm;codecs=opus';}
   constructor(stream,options={}){this.stream=stream;this.mimeType=options.mimeType||'audio/webm';this.state='inactive';window.recorders.push(this);}
   start(){this.state='recording';}
   stop(){this.state='inactive';setTimeout(()=>{this.ondataavailable?.({data:new Blob(['test-audio'],{type:this.mimeType})});this.onstop?.();},0);}
  }
  window.MediaRecorder=Recorder;
 });
 let adapted=false,replyAdapted=true,requestMode='success',release;
 const speechRequests=[],agentRequests=[];
 await context.route('**/api/agent/config',route=>route.fulfill({json:{available:true}}));
 await context.route('**/api/agent/turn',route=>{agentRequests.push(route.request().postDataJSON());return route.fulfill({json:{kind:'plan',summary:'表达原话',tool:'speak',text:'不要喝水'}});});
 await context.route('**/api/speech/config',route=>route.fulfill({json:{available:true,adapted_available:adapted,language:'zh'}}));
 await context.route('**/api/speech/transcribe?*',async route=>{
  speechRequests.push({url:route.request().url(),type:route.request().headers()['content-type'],body:route.request().postData()});
  const mode=new URL(route.request().url()).searchParams.get('mode');
  if(requestMode==='hold')await new Promise(resolve=>release=resolve);
  if(requestMode==='error'){await route.fulfill({status:503,json:{error:'adapted_model_missing'}});return;}
  try{await route.fulfill({json:{text:'我想喝水',mode,engine:'test-engine',language:'zh',adapted:mode==='dysarthric'&&replyAdapted,inference_ms:2,confidence:null}});}catch{}
 });
 const page=await context.newPage();page.on('pageerror',e=>errors.push(e.message));
 async function selectMode(mode){await page.locator('#settingsOpen').click();await page.locator('#speechMode').selectOption(mode);await page.keyboard.press('Escape');}
 async function record(){await page.locator('#speechRecord').click();await page.waitForFunction(()=>window.recorders.at(-1)?.state==='recording');}
 await page.goto(host+'/index.html');await page.waitForSelector('#speechMode',{state:'attached'});await page.waitForFunction(()=>!document.querySelector('#speechModeGeneral').disabled);
 check('browser mode stays the default',await page.locator('#speechMode').inputValue()==='browser'&&await page.locator('#speechPanel').isHidden());
 check('untrained adapted model is disabled',await page.locator('#speechModeAdapted').evaluate(el=>el.disabled));
 check('configuration states missing adaptation',(await page.locator('#speechConfigStatus').textContent()).includes('尚未训练或配置'));
 await selectMode('general');await page.locator('#requestText').fill('保留原来的草稿');await record();
 check('recording uses active audio track',await page.evaluate(()=>window.recorders.at(-1).stream.getAudioTracks()[0].readyState==='live'));
 await page.locator('#showChoices').click();
 check('automatic prompts do not speak into the recording',await page.evaluate(()=>window.spoken.length===0));
 await page.waitForTimeout(350);check('pauses do not submit audio',speechRequests.length===0);
 await page.locator('#speechRecord').click();await page.waitForSelector('#speechReview',{state:'visible'});
 check('raw audio is sent with explicit mode',speechRequests.length===1&&speechRequests[0].url.endsWith('mode=general')&&speechRequests[0].type.startsWith('audio/webm')&&speechRequests[0].body==='test-audio');
 check('audio tracks stop after finishing recording',await page.evaluate(()=>window.tracks.every(track=>track.readyState==='ended')));
 check('transcript does not overwrite draft or call agent',await page.locator('#requestText').inputValue()==='保留原来的草稿'&&agentRequests.length===0);
 await page.locator('#speechTranscript').fill('不要喝水');await page.locator('#speechUse').click();
 check('accepted transcript can be corrected before use',await page.locator('#requestText').inputValue()==='不要喝水'&&agentRequests.length===0);
 await page.locator('#sendText').click();await page.waitForSelector('#dialog h2:text-is("是这个意思吗？")');
 check('only explicit send enters the agent',agentRequests.length===1&&agentRequests[0].messages.at(-1).content==='不要喝水');
 await record();await page.locator('#speechCancel').click();await page.waitForTimeout(100);
 check('cancel while recording never uploads',speechRequests.length===1&&await page.evaluate(()=>window.tracks.every(track=>track.readyState==='ended')));
 requestMode='hold';await record();await page.locator('#speechRecord').click();await page.waitForFunction(()=>document.querySelector('#speechRecord').textContent.includes('正在识别'));
 await page.locator('#pauseSession').click();release();await page.waitForTimeout(150);
 check('pause ignores late transcription and preserves composer',await page.locator('#speechReview').isHidden()&&await page.locator('#requestText').inputValue()==='不要喝水');
 await page.locator('#pauseSession').click();
 adapted=true;await page.locator('#settingsOpen').click();await page.locator('#speechRefresh').click();await page.waitForFunction(()=>!document.querySelector('#speechModeAdapted').disabled);await page.locator('#speechMode').selectOption('dysarthric');await page.keyboard.press('Escape');
 requestMode='error';await record();await page.locator('#speechRecord').click();await page.waitForFunction(()=>document.querySelector('#speechStatus').textContent.includes('尚未训练或配置'));
 check('adaptation error does not fall back to general',speechRequests.length===3&&speechRequests.at(-1).url.endsWith('mode=dysarthric')&&await page.locator('#speechReview').isHidden());
 requestMode='success';replyAdapted=false;await record();await page.locator('#speechRecord').click();await page.waitForFunction(()=>document.querySelector('#speechStatus').textContent.includes('无法使用'));
 check('unadapted response cannot be presented as adapted',await page.locator('#speechReview').isHidden());
 replyAdapted=true;await record();await page.locator('#speechRecord').click();await page.waitForSelector('#speechReview',{state:'visible'});
 check('valid adapted transcription is labelled clearly',(await page.locator('#speechEngine').textContent()).includes('构音适配模型'));
 const out=path.resolve(__dirname,'..','.test-output','screenshots');fs.mkdirSync(out,{recursive:true});await page.locator('h1').click();await page.screenshot({path:path.join(out,'mobile-speech-review.png'),fullPage:true});
 await page.locator('#speechDiscard').click();await page.clock.install();await record();await page.clock.runFor(59100);
 check('capture limit stops without uploading',await page.locator('#speechRecord').textContent()==='识别这段录音'&&speechRequests.length===5);
 await page.locator('#speechCancel').click();
 check('speech panel has no mobile overflow',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 check('no speech integration script errors',errors.length===0);
 console.log('SPEECH UI PASS '+checks.length+'/'+checks.length);
})().catch(error=>{console.error(error);process.exitCode=1;}).finally(async()=>{await browser?.close();server?.kill();});
