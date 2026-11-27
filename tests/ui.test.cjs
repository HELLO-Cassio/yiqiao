const {chromium}=require('playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const root=path.resolve(__dirname,'..','.test-output'),out=path.join(root,'screenshots');fs.mkdirSync(out,{recursive:true});
const {spawn}=require('node:child_process');let server,browser;
async function startServer(){
 server=spawn(process.env.PYTHON||'python',['-u','start.py','--no-browser','--port','0'],{cwd:path.resolve(__dirname,'..'),stdio:['ignore','pipe','pipe']});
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
await q.route('**/api/agent/config',r=>r.fulfill({json:{available:true}}));let modelCalls=0;
await q.route('**/api/agent/turn',async r=>{modelCalls++;await new Promise(r=>setTimeout(r,100));await r.fulfill({json:{kind:'question',question:'想请谁帮你拿水？',options:['家人','身边的人']}})});
await q.goto(url);await q.waitForTimeout(250);await q.locator('#requestText').fill('我想喝水');await q.locator('#sendText').click();await q.waitForSelector('#dialog h2:text-is("想请谁帮你拿水？")');check('model question appears as real options',await q.locator('.option').count()===2&&modelCalls===1);await q.locator('#option1').click();await q.waitForTimeout(200);check('choice continues same model conversation',modelCalls===2);
await q.screenshot({path:path.join(out,'mobile-model.png'),fullPage:true});await c2.close();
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
fs.writeFileSync(path.join(root,'test-results.json'),JSON.stringify({status:'pass',mode,checks:results.length,results,errors},null,2));console.log(`UI PASS ${results.length}/${results.length}`);await b.close();
})().catch(e=>{console.error(e);process.exitCode=1}).finally(async()=>{await browser?.close();server?.kill();});


