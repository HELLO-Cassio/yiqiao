import assert from 'node:assert/strict';
import test from 'node:test';
import { tree, validateReply, confirmedPlan, agentMessages, binaryEye, solveRidge, predictGaze } from '../frontend/core.mjs';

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
test('open eyes alone and natural blinks never select; deliberate arming then either choice works',()=>{
  let state={};for(const now of [0,1000,4000,10000])state=binaryEye(state,'open',now,1);
  assert.equal(state.pick,null);
  state=binaryEye(state,'closed',11000,1);state=binaryEye(state,'open',11150,1);
  assert.equal(state.phase,'prepare');
  state=binaryEye(state,'closed',12000,1);state=binaryEye(state,'open',13000,1);
  assert.equal(state.phase,'ready');state=binaryEye(state,'closed',13100,1);state=binaryEye(state,'closed',14400,1);
  assert.equal(state.pick,1);
  state=binaryEye(state,'open',15000,2);assert.equal(state.phase,'prepare');
  state=binaryEye(state,'closed',16000,2);state=binaryEye(state,'open',17000,2);state=binaryEye(state,'open',17100,2);state=binaryEye(state,'open',19200,2);
  assert.equal(state.pick,0);
  state=binaryEye(state,'lost',20000,2);assert.equal(state.phase,'prepare');
});
test('gaze regression estimates held-out coordinates and rejects insufficient samples',()=>{
  const samples=Array.from({length:60},(_,i)=>{const x=(i%10)/9,y=Math.floor(i/10)/5;return{features:[1,x,y],target:[.1+.7*x,.2+.6*y]};});
  const model={x:solveRidge(samples,0),y:solveRidge(samples,1)};
  const point=predictGaze(model,[1,.35,.65]);
  assert.ok(Math.abs(point.x-.345)<.001);assert.ok(Math.abs(point.y-.59)<.001);
  assert.throws(()=>solveRidge(samples.slice(0,2),0));assert.equal(predictGaze(null,[1,0,0]),null);
});
