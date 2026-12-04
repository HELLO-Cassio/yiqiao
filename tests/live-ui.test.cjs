// Opt-in only: uses .env and makes a small number of real, billable model calls.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {spawn}=require('node:child_process');
if(!process.argv.includes('--run-live')){
 console.log('Skipped: pass --run-live to call the configured real model.');
 process.exit(0);
}
const cwd=path.resolve(__dirname,'..');
const out=path.join(cwd,'.test-output','live');
let server,browser;
const results=[],turns=[];
function check(name,value){assert.ok(value,name);results.push(name);}
async function startServer(){
 server=spawn(process.env.PYTHON||'python',['-u','start.py','--no-browser','--port','0'],{cwd,env:{...process.env,YIQIAO_SPEECH_AUTOSTART:'0'},stdio:['ignore','pipe','ignore']});
 return new Promise((resolve,reject)=>{
  const timer=setTimeout(()=>reject(new Error('Local server startup timed out')),10000);
  let output='';
  server.on('error',()=>{clearTimeout(timer);reject(new Error('Local server could not start'));});
  server.on('exit',()=>{clearTimeout(timer);reject(new Error('Local server exited'));});
  server.stdout.on('data',chunk=>{
   output+=chunk;
   const match=output.match(/http:\/\/127\.0\.0\.1:\d+/);
   if(match){clearTimeout(timer);resolve(match[0]);}
  });
 });
}
(async()=>{
 fs.mkdirSync(out,{recursive:true});
 const host=await startServer();
 browser=await chromium.launch({...(process.env.BROWSER_PATH?{executablePath:process.env.BROWSER_PATH}:process.platform==='win32'?{channel:'msedge'}:{}),headless:true});
 const context=await browser.newContext({viewport:{width:390,height:844},reducedMotion:'reduce'});
 // Only the model/API/UI are live. Audio playback and physical sensors are not tested.
 await context.addInitScript(()=>{
  window.spoken=[];
  window.speechSynthesis.speak=utterance=>window.spoken.push(utterance.text);
  window.speechSynthesis.cancel=()=>{};
 });
 const page=await context.newPage(),errors=[];
 page.on('pageerror',()=>errors.push('browser_script_error'));
 page.setDefaultTimeout(30000);
 const configResponse=page.waitForResponse(r=>r.url().endsWith('/api/agent/config'));
 await page.goto(host+'/index.html');
 check('real provider configuration available',(await (await configResponse).json()).available===true);
 await page.waitForFunction(()=>document.querySelector('#agentStatus').textContent.includes('模型已配置'));
 await page.locator('#settingsOpen').click();
 await page.locator('#readAloud').uncheck();
 await page.keyboard.press('Escape');
 async function turn(label,action){
  const started=Date.now();
  const pending=page.waitForResponse(r=>r.url().endsWith('/api/agent/turn')&&r.request().method()==='POST');
  await action();
  const response=await pending;
  const body=await response.json();
  check(label+' HTTP success',response.ok());
  check(label+' valid reply',['question','plan'].includes(body.kind));
  if(body.kind==='question')check(label+' binary choices',body.options.length===2&&body.options[0]!==body.options[1]);
  await page.waitForFunction(()=>!document.querySelector('#sendText').disabled);
  turns.push({label,milliseconds:Date.now()-started,reply:body});
  console.log('LIVE '+label+': '+body.kind+' ('+(Date.now()-started)+'ms)');
  return {body,payload:response.request().postDataJSON()};
 }
 async function submit(label,text){
  return turn(label,async()=>{await page.locator('#requestText').fill(text);await page.locator('#sendText').click();});
 }
 async function choose(label,index){
  await page.waitForTimeout(850);
  return turn(label,()=>page.locator('#option'+index).click());
 }
 let response=await submit('clarify','我想让你帮我设置一个提醒。');
 check('missing reminder details trigger clarification',response.body.kind==='question');
 response=await choose('binary-choice',0);
 response=await submit('reminder-plan','请在3秒后提醒我伸展手臂。');
 check('explicit reminder becomes an exact plan',response.body.kind==='plan'&&response.body.tool==='reminder'&&response.body.delaySeconds===3);
 check('no reminder created before confirmation',await page.locator('#sheetStage').textContent()==='执行前确认');
 response=await choose('reject-plan',1);
 check('plan rejection asks what to change',response.body.kind==='question');
 response=await submit('correct-reminder','改成5秒后提醒我伸展手臂。');
 check('correction updates the delay',response.body.kind==='plan'&&response.body.tool==='reminder'&&response.body.delaySeconds===5);
 await page.waitForTimeout(850);await page.locator('#option0').click();
 check('confirmed reminder created',(await page.locator('#dialog').textContent()).includes('已建立本页提醒'));
 await page.waitForFunction(()=>document.querySelector('#notice').textContent.includes('提醒：'),{},{timeout:8000});
 check('confirmed reminder actually fires',(await page.locator('#notice').textContent()).includes('伸展'));
 await page.screenshot({path:path.join(out,'mobile-reminder.png'),fullPage:true});
 await page.locator('#option0').click();
 response=await submit('new-speak-task','请替我说：我想喝水。');
 check('new task excludes previous task history',response.payload.messages.length===1&&!JSON.stringify(response.payload.messages).includes('伸展'));
 check('new task uses speak',response.body.kind==='plan'&&response.body.tool==='speak'&&response.body.text.includes('喝水'));
 check('no task speech before confirmation',await page.evaluate(()=>window.spoken.length===0));
 await page.waitForTimeout(850);await page.locator('#option0').click();
 check('explicit speak works with automatic reading disabled',await page.evaluate(()=>window.spoken.some(text=>text.includes('喝水'))));
 response=await submit('mobile-boundary','请打开手机上的微信。');
 check('phone task stays a mobile plan',response.body.kind==='plan'&&response.body.tool==='mobile');
 await page.waitForTimeout(850);await page.locator('#option0').click();
 check('unconnected phone executor reports not executed',(await page.locator('#dialog').textContent()).includes('未执行'));
 await page.screenshot({path:path.join(out,'mobile-result.png'),fullPage:true});
 check('no browser script errors',errors.length===0);
 fs.writeFileSync(path.join(out,'results.json'),JSON.stringify({status:'pass',calls:turns.length,checks:results,turns},null,2));
 console.log('LIVE PASS '+results.length+'/'+results.length+'; real model calls: '+turns.length);
})().catch(error=>{
 // Never print requests, provider error bodies, credentials or environment variables.
 console.error('LIVE FAIL: '+(error.name==='AssertionError'?error.message:'interaction failed ('+error.name+')'));
 process.exitCode=1;
}).finally(async()=>{await browser?.close();server?.kill();});
