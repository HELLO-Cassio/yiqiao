const {chromium}=require('playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const root=path.resolve(__dirname,'..','.test-output'),out=path.join(root,'screenshots');fs.mkdirSync(out,{recursive:true});
const {spawn}=require('node:child_process');let server,browser;
async function startServer(){
 server=spawn(process.env.PYTHON||'python',['-u','start.py','--no-browser','--port','0'],{cwd:path.resolve(__dirname,'..'),env:{...process.env,YIQIAO_AGENT_API_KEY:'',YIQIAO_AGENT_BASE_URL:'',YIQIAO_AGENT_MODEL:'',YIQIAO_SPEECH_AUTOSTART:'0'},stdio:['ignore','pipe','pipe']});
 return new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(new Error('Server startup timeout')),10000);let buf='';
 server.on('error',e=>{clearTimeout(timer);reject(e)});server.on('exit',c=>{clearTimeout(timer);reject(new Error('Server stopped: '+c))});
 server.stdout.on('data',data=>{buf+=data;const m=buf.match(/http:\/\/127\.0\.0\.1:\d+/);if(m){clearTimeout(timer);resolve(m[0])}});
 });
}
(async()=>{const host=await startServer(),url=host+'/index.html',mode='standalone';const b=await chromium.launch({...(process.env.BROWSER_PATH?{executablePath:process.env.BROWSER_PATH}:process.platform==='win32'?{channel:'msedge'}:{}),headless:true});browser=b;let results=[];const context=await b.newContext({viewport:{width:1440,height:960},reducedMotion:'reduce'});await context.addInitScript(()=>{window.speechSynthesis.speak=()=>{};window.speechSynthesis.cancel=()=>{};});const p=await context.newPage();const errors=[];p.on('pageerror',e=>errors.push(e.message));
const check=(name,value)=>{assert.ok(value,name);results.push(name)};
await p.goto(url);await p.waitForSelector('#option0',{state:'attached'});await p.waitForTimeout(250);
check('initial choice sheet hidden',!(await p.locator('#choiceSheet').isVisible()));check('camera off symbol visible',await p.locator('#cameraPlaceholder').isVisible());check('four input routes present',await p.locator('#micToggle,#cameraToggle,#keyboardToggle,#showChoices').count()===4);
await p.screenshot({path:path.join(out,'desktop-idle.png'),fullPage:true});
await p.setViewportSize({width:390,height:844});await p.screenshot({path:path.join(out,'mobile-idle.png'),fullPage:true});
check('390px no overflow',await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
await p.locator('#showChoices').click();check('choices reveal on interaction',await p.locator('#choiceSheet').isVisible());
await p.screenshot({path:path.join(out,'mobile-choices.png'),fullPage:true});
await p.locator('#requestText').fill('我想喝水');await p.locator('#sendText').click();check('text enters confirmation before execution',(await p.locator('#dialog').textContent()).includes('是这个意思吗'));
await p.locator('#undo').click();check('undo restores earlier question',(await p.locator('#dialog h2').textContent()).includes('你现在更想'));
await p.locator('#hideChoices').click();check('sheet can collapse',!(await p.locator('#choiceSheet').isVisible()));await p.locator('#showChoices').click();check('sheet restores same task',(await p.locator('#dialog h2').textContent()).includes('你现在更想'));
await p.locator('#neither').click();check('none-of-these keeps a recovery path',(await p.locator('#notice').textContent()).includes('回到需求入口'));
await p.locator('#requestText').fill('请打开微信');await p.locator('#sendText').click();await p.locator('#option0').click();check('unconnected phone executor not claimed successful',(await p.locator('#dialog').textContent()).includes('未执行'));
await p.locator('#pauseSession').click();check('pause disables task execution',await p.locator('#option0').isDisabled());check('pause preserves draft',await p.locator('#requestText').inputValue()==='请打开微信');await p.locator('#pauseSession').click();
await p.locator('#settingsOpen').click();check('settings dialog opens',await p.locator('#settingsDialog').isVisible());await p.locator('#contrast').check();check('high contrast mode',await p.locator('html').getAttribute('class').then(t=>t.includes('high-contrast')));await p.locator('#contrast').uncheck();await p.keyboard.press('Escape');check('dialog escape does not pause session',!(await p.locator('body').getAttribute('class')||'').includes('paused-session'));
await p.reload();await p.locator('#showChoices').click();await p.setViewportSize({width:1440,height:960});await p.screenshot({path:path.join(out,'desktop-choices.png'),fullPage:true});
await p.setViewportSize({width:320,height:740});check('320px no overflow',await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
await p.setViewportSize({width:768,height:600});check('tablet no overflow',await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
// A synthetic permission-denied device, no real camera or microphone is accessed.
await p.addInitScript(()=>{Object.defineProperty(navigator.mediaDevices,'getUserMedia',{configurable:true,value:async()=>{throw new DOMException('denied','NotAllowedError')}})});await p.reload();await p.locator('#cameraToggle').click();await p.waitForTimeout(100);check('camera denial retains off symbol',await p.locator('#cameraPlaceholder').isVisible());await p.locator('#requestText').fill('我想喝水');await p.locator('#sendText').click();check('denial does not block text',(await p.locator('#dialog h2').textContent()).includes('是这个意思'));
check('no script errors',errors.length===0);
// Model API contract: fake model response, no paid API calls.
const c2=await b.newContext({viewport:{width:390,height:844}});await c2.addInitScript(()=>{window.speechSynthesis.speak=()=>{};window.speechSynthesis.cancel=()=>{}});const q=await c2.newPage();
await q.route('**/api/agent/config',r=>r.fulfill({json:{available:true}}));let modelCalls=0,modelRequests=[];
const modelQuestion={kind:'question',question:'想请谁帮你拿水？',options:['家人','身边的人']};
const modelPlan={kind:'plan',summary:'替我说：请帮我拿水',tool:'speak',text:'请帮我拿水'};
await q.route('**/api/agent/turn',async r=>{
 modelCalls++;modelRequests.push(r.request().postDataJSON());await new Promise(r=>setTimeout(r,100));
 await r.fulfill({json:modelCalls===4?{kind:'question',question:'无效问题',options:['只有一项']}:modelCalls===2||modelCalls===5?modelPlan:modelQuestion});
});
await q.goto(url);await q.waitForTimeout(250);await q.locator('#requestText').fill('我想喝水');await q.locator('#sendText').click();await q.waitForSelector('#dialog h2:text-is("想请谁帮你拿水？")');check('model question appears as real options',await q.locator('.option').count()===2&&modelCalls===1);await q.locator('#option1').click();await q.waitForTimeout(200);check('choice continues same model conversation',modelCalls===2);
await q.waitForSelector('#dialog h2:text-is("是这个意思吗？")');
check('agent receives visible question and selected answer',modelRequests[1].currentTurn.question===modelQuestion.question&&modelRequests[1].messages.at(-1).content==='身边的人');
check('model plan waits for user confirmation',await q.locator('#sheetStage').textContent()==='执行前确认');
check('agent response status survives rendering',await q.locator('#agentStatus').textContent()==='模型代理 · 已响应');
await q.screenshot({path:path.join(out,'mobile-model.png'),fullPage:true});
await q.waitForTimeout(850);await q.locator('#option1').click();await q.waitForSelector('#dialog h2:text-is("想请谁帮你拿水？")');
check('plan correction includes rejected plan',modelRequests[2].currentTurn.tool==='speak'&&modelRequests[2].messages.at(-1).content.includes('不要执行'));
await q.locator('#neither').click();await q.waitForFunction(()=>document.querySelector('#notice').textContent.includes('模型暂未返回有效结果'));
check('invalid model reply offers accessible retry choices',await q.locator('#option0').textContent().then(s=>s.includes('重试理解')));
check('neither includes the visible question',modelRequests[3].currentTurn.question===modelQuestion.question);
await q.waitForTimeout(850);await q.locator('#option0').click();await q.waitForSelector('#dialog h2:text-is("是这个意思吗？")');
check('retry resends same input without duplicated history',JSON.stringify(modelRequests[3])===JSON.stringify(modelRequests[4]));
await q.locator('#settingsOpen').click();await q.locator('#readAloud').uncheck();await q.keyboard.press('Escape');
await q.waitForTimeout(850);await q.locator('#option0').click();await q.waitForSelector('#dialog h2:text-is("这次需求的结果")');
check('confirmed model plan executes locally without another model call',modelCalls===5&&(await q.locator('#dialog').textContent()).includes('已提交本机朗读'));
await c2.close();
// Fake stream exercises camera/microphone independence, using a generated canvas track.
const c3=await b.newContext({viewport:{width:390,height:844}});await c3.addInitScript(()=>{
 window.speechSynthesis.speak=()=>{};window.speechSynthesis.cancel=()=>{};window.fakeTracks=[];
 class SR {start(){this.onstart?.()}abort(){this.onend?.()}}window.SpeechRecognition=SR;
 Object.defineProperty(navigator.mediaDevices,'getUserMedia',{configurable:true,value:async req=>{
  if(req.video){const canvas=document.createElement('canvas');canvas.width=640;canvas.height=480;const x=canvas.getContext('2d');x.fillStyle='#82977d';x.fillRect(0,0,640,480);x.fillStyle='#f2f5eb';x.font='26px sans-serif';x.fillText('TEST CAMERA',210,240);const st=canvas.captureStream(1);window.fakeTracks.push(...st.getTracks());return st;}
  let track={readyState:'live',onended:null,stop(){this.readyState='ended'}};window.fakeTracks.push(track);return {getTracks:()=>[track],getAudioTracks:()=>[track]};
 }});
});const f=await c3.newPage();f.on('pageerror',e=>errors.push(e.message));await f.goto(url);await f.locator('#cameraToggle').click();await f.waitForSelector('.camera-orbit.live');check('live video fills camera circle',await f.locator('#preview').isVisible());await f.locator('#micToggle').click();await f.waitForTimeout(100);check('camera and microphone can coexist',await f.locator('#cameraToggle').getAttribute('aria-pressed')==='true'&&await f.locator('#micToggle').getAttribute('aria-pressed')==='true');
await f.screenshot({path:path.join(out,'mobile-camera-test.png'),fullPage:true});await f.locator('#cameraToggle').click();check('camera off preserves microphone',await f.locator('#micToggle').getAttribute('aria-pressed')==='true'&&await f.locator('#cameraPlaceholder').isVisible());await f.locator('#pauseSession').click();check('pause releases every fake track',await f.evaluate(()=>window.fakeTracks.every(t=>t.readyState==='ended')));check('no media script errors',errors.length===0);await c3.close();
// Pausing an in-flight correction must never reactivate its previous plan.
const c4=await b.newContext({viewport:{width:390,height:844}});
await c4.addInitScript(()=>{window.speechSynthesis.speak=()=>{};window.speechSynthesis.cancel=()=>{}});
const r=await c4.newPage();r.on('pageerror',e=>errors.push(e.message));
await r.route('**/api/agent/config',route=>route.fulfill({json:{available:true}}));
let interruptedCalls=0,releaseStale;
const interruptedRequests=[],correctedPlan={...modelPlan,summary:'修改后的朗读任务',text:'我想休息'};
await r.route('**/api/agent/turn',async route=>{
 const call=++interruptedCalls;interruptedRequests.push(route.request().postDataJSON());
 if(call===2){await new Promise(resolve=>releaseStale=resolve);try{await route.fulfill({json:modelPlan})}catch{}return;}
 if(call===3||call===5){await route.fulfill({status:429,json:{error:'agent_rate_limited'}});return;}
 await route.fulfill({json:call===1?modelPlan:call===4?correctedPlan:modelQuestion});
});
await r.goto(url);await r.waitForFunction(()=>document.querySelector('#agentStatus').textContent.includes('模型已配置'));
await r.locator('#requestText').fill('替我说：请帮我拿水');await r.locator('#sendText').click();await r.waitForSelector('#dialog h2:text-is("是这个意思吗？")');
await r.waitForTimeout(850);await r.locator('#option1').click();await r.waitForFunction(()=>document.querySelector('#sendText').disabled);
await r.locator('#pauseSession').click();await r.locator('#pauseSession').click();
check('resuming interrupted correction offers retry instead of old plan',(await r.locator('#option0').textContent()).includes('重试理解'));
await r.waitForTimeout(850);await r.locator('#option0').click();await r.waitForFunction(()=>document.querySelector('#notice').textContent.includes('请求较多'));
check('rate limit has actionable feedback',(await r.locator('#notice').textContent()).includes('尚未执行'));
await r.screenshot({path:path.join(out,'mobile-agent-error.png'),fullPage:true});
await r.waitForTimeout(850);await r.locator('#option0').click();await r.waitForSelector('.result-card p:text-is("修改后的朗读任务")');
check('interruption and rate-limit retries keep exact input',JSON.stringify(interruptedRequests[1])===JSON.stringify(interruptedRequests[2])&&JSON.stringify(interruptedRequests[2])===JSON.stringify(interruptedRequests[3]));
releaseStale();await r.waitForTimeout(100);
check('late interrupted response cannot replace corrected plan',await r.locator('.result-card p').textContent()==='修改后的朗读任务');
await r.waitForTimeout(850);await r.locator('#option0').click();await r.waitForSelector('#dialog h2:text-is("这次需求的结果")');
await r.locator('#requestText').fill('另一个全新的需求');await r.locator('#sendText').click();await r.waitForFunction(()=>document.querySelector('#notice').textContent.includes('请求较多'));
check('direct input after result starts a fresh model task',interruptedRequests[4].messages.length===1&&interruptedRequests[4].messages[0].content==='另一个全新的需求');
await r.locator('#requestText').fill('补充这个新需求');await r.locator('#sendText').click();await r.waitForSelector('#dialog h2:text-is("想请谁帮你拿水？")');
check('editing a failed new task retains its initial input',interruptedRequests[5].messages.length===2&&interruptedRequests[5].messages[0].content==='另一个全新的需求');
await r.locator('#historyOpen').click();
check('new task keeps previous transcript available',(await r.locator('#history').textContent()).includes('修改后的朗读任务'));
check('interruption flow has no script errors',errors.length===0);await c4.close();
fs.writeFileSync(path.join(root,'test-results.json'),JSON.stringify({status:'pass',mode,checks:results.length,results,errors},null,2));console.log(`UI PASS ${results.length}/${results.length}`);await b.close();
})().catch(e=>{console.error(e);process.exitCode=1}).finally(async()=>{await browser?.close();server?.kill();});


