import assert from 'node:assert/strict';
import test from 'node:test';
import { tree, validateReply, confirmedPlan, agentMessages, eyeSide, irisFeatures, gazeDwell, solveRidge, predictGaze } from '../frontend/core.mjs';

test('model context stays within the server limits and retains the latest correction',()=>{
  const history=Array.from({length:30},(_,i)=>({role:i%2?'assistant':'user',content:String(i).padEnd(2000,'x')}));
  history.push({role:'user',content:'改成5秒后提醒我休息'});
  const messages=agentMessages(history);
  assert.ok(messages.length<=24);
  assert.ok(messages.reduce((n,m)=>n+m.content.length,0)<=16000);
  assert.equal(messages.at(-1).content,'改成5秒后提醒我休息');
  assert.equal(history.length,31);
});

test('local clarification tree has exactly two choices and reaches a confirmed plan',()=>{
  let current=tree.root;
  for(const key of ['root','daily','body','food']){current=tree[key];assert.equal(current.options.length,2);}
  const task=tree.water;
  assert.throws(()=>confirmedPlan({...task,version:4},0,5));
  assert.throws(()=>confirmedPlan({...task,version:4},1,4));
  assert.equal(confirmedPlan({...task,version:4},0,4).tool,'speak');
});
test('unknown tools, invalid counts and unbounded reminder values cannot execute',()=>{
  assert.throws(()=>validateReply({kind:'question',question:'选择',options:['一']}));
  assert.throws(()=>validateReply({kind:'plan',summary:'任意代码',text:'x',tool:'shell'}));
  assert.throws(()=>validateReply({kind:'plan',summary:'提醒',text:'休息',tool:'reminder',delaySeconds:Infinity}));
});
test('iris features use two normalized offsets per eye and reject missing landmarks',()=>{
  const face=Array(478);for(const [i,x,y] of [[33,.1,.2],[133,.3,.2],[468,.22,.21],[362,.5,.2],[263,.7,.2],[473,.58,.19]])face[i]={x,y};
  const f=irisFeatures(face);[1,.1,.05,-.1,-.05].forEach((v,i)=>assert.ok(Math.abs(v-f[i])<1e-8));
  face[33]=face[133];assert.equal(irisFeatures(face),null);assert.equal(irisFeatures([]),null);
});
test('dwell selects either button only after 1.5s; missing frames and changing target reset it',()=>{
  for (const index of [0,1]){
    let s={};for(let t=0;t<1500;t+=100){s=gazeDwell(s,index,t);assert.equal(s.pick,null);}
    assert.equal(gazeDwell(s,index,1500).pick,index);
    assert.equal(gazeDwell(s,1-index,1500).pick,null);
    assert.equal(gazeDwell(s,index,2200).pick,null);
    assert.equal(gazeDwell(gazeDwell(s,null,1450),index,1500).pick,null);
  }
});
test('gaze regression estimates held-out coordinates and rejects insufficient samples',()=>{
  const samples=Array.from({length:60},(_,i)=>{const x=(i%10)/9,y=Math.floor(i/10)/5;return{features:[1,x,y,x,y],target:[.1+.7*x,.2+.6*y]};});
  const model={x:solveRidge(samples,0),y:solveRidge(samples,1)};
  const point=predictGaze(model,[1,.35,.65,.35,.65]);
  assert.ok(Math.abs(point.x-.345)<.001);assert.ok(Math.abs(point.y-.59)<.001);
  assert.throws(()=>solveRidge(samples.slice(0,2),0));assert.equal(predictGaze(null,[1,0,0]),null);
});

test('unmirrored front-camera directions: left selects 1, right selects 2, neutral and disagreement do not choose',()=>{
  assert.equal(eyeSide([1,.06,.18,.05,.18]),0);
  assert.equal(eyeSide([1,-.06,-.18,-.05,-.18]),1);
  assert.equal(eyeSide([1,.01,0,-.01,0]),-1);
  for(const f of [null,[1,0,NaN,0,0],[1,.2,0,-.2,0]])assert.equal(eyeSide(f),null);
  let s={};for(let t=0;t<=600;t+=100){s=gazeDwell(s,1,t,650);assert.equal(s.pick,null);}
  assert.equal(gazeDwell(s,1,650,650).pick,1);
});
