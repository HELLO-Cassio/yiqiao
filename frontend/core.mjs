const question = (text, options, next) => ({ kind:'question', question:text, options, next });
const plan = (summary, tool, text, delaySeconds) => ({ kind:'plan', summary, tool, text, ...(delaySeconds ? {delaySeconds} : {}) });
export const tree = {
  root: question('你现在更想做什么？', ['表达生活需要','让手机帮我做事'], ['daily','digital']),
  daily: question('更接近哪一类？', ['喝水、吃饭或休息','交流或寻求帮助'], ['body','contact']),
  body: question('你现在更需要哪一种？', ['喝水或吃东西','休息一下'], ['food','rest']),
  food: question('具体是想喝水，还是吃东西？', ['我想喝水','我想吃点东西'], ['water','meal']),
  contact: question('你想怎样传达？', ['替我向身边的人说话','通过手机联系别人'], ['message','mobile']),
  message: question('想传达什么？', ['请帮我一下','我想和你聊一聊'], ['help','talk']),
  digital: question('需要设置提醒，还是操作其他手机功能？', ['设置一个提醒','联系别人 / 其他手机操作'], ['reminder','mobile']),
  reminder: question('想设置哪一种提醒？', ['1 分钟后提醒我休息','5 分钟后提醒我喝水'], ['restTimer','waterTimer']),
  water: plan('向身边的人表达：我想喝水，请帮我拿一杯水。','speak','我想喝水，请帮我拿一杯水。'),
  meal: plan('向身边的人表达：我想吃点东西。','speak','我想吃点东西。'),
  rest: plan('向身边的人表达：我想休息一下。','speak','我想休息一下。'),
  help: plan('向身边的人表达：请帮我一下。','speak','请帮我一下。'),
  talk: plan('向身边的人表达：我想和你聊一聊。','speak','我想和你聊一聊。'),
  restTimer: plan('在此页面保持开启期间，1 分钟后提醒休息。','reminder','该休息一下了。',60),
  waterTimer: plan('在此页面保持开启期间，5 分钟后提醒喝水。','reminder','该喝水了。',300),
  mobile: plan('将已明确的手机操作交给执行适配器；当前尚未连接手机执行器。','mobile','需要进一步连接手机执行器，不会假装已完成手机操作。'),
};
export function inferLocal(text) {
  if (/不|别|取消|停止/.test(text)) return 'root';
  const hits = [ [/喝水|口渴/, 'water'], [/吃|饿/, 'meal'], [/休息|累/, 'rest'], [/帮我|帮忙/, 'help'], [/联系|打电话|微信/, 'mobile'], [/提醒/, 'reminder'] ].filter(([regex])=>regex.test(text));
  return hits.length === 1 ? hits[0][1] : 'root';
}
export function validateReply(reply) {
  const text = (value,max) => typeof value === 'string' && value.trim().length > 0 && value.length <= max;
  if (reply?.kind === 'question' && text(reply.question,300) && Array.isArray(reply.options) && reply.options.length === 2 && reply.options.every(v=>text(v,100)) && reply.options[0] !== reply.options[1]) return {kind:'question',question:reply.question,options:[...reply.options]};
  if (reply?.kind === 'plan' && text(reply.summary,500) && text(reply.text,1000) && ['speak','reminder','mobile'].includes(reply.tool) && (reply.tool !== 'reminder' || Number.isInteger(reply.delaySeconds) && reply.delaySeconds >= 1 && reply.delaySeconds <= 86400)) return {kind:'plan',summary:reply.summary,tool:reply.tool,text:reply.text,...(reply.tool === 'reminder' ? {delaySeconds:reply.delaySeconds} : {})};
  throw new Error('代理输出不符合二选一或任务计划契约');
}
export function confirmedPlan(turn, selected, version) {
  if (!turn || turn.kind !== 'plan' || selected !== 0 || turn.version !== version) throw new Error('当前任务没有获得有效确认');
  return validateReply(turn);
}

export function agentMessages(history) {
  const messages=[];
  let size=0;
  for(let i=history.length-1;i>=0&&messages.length<24;i--){
    const message=history[i];
    if(size+message.content.length>16000)break;
    messages.unshift({...message});size+=message.content.length;
  }
  return messages;
}

// Each turn must be deliberately armed. Simply reading with open eyes cannot select.
export function binaryEye(state, eyes, now, version) {
  if (state.version !== version || eyes === 'lost') return {version,phase:'prepare',since:null,eye:null,pick:null};
  const next = {...state,pick:null};
  if (state.phase === 'prepare') {
    if (eyes === 'closed') next.since = state.since ?? now;
    if (eyes === 'open') { if (state.since !== null && now-state.since >= 700 && now-state.since <= 2500) {next.phase='ready';next.since=null;} else next.since=null; }
    return next;
  }
  if (state.phase === 'ready') {
    if (!['open','closed'].includes(eyes)) { next.eye=null;next.since=null;return next; }
    if (state.eye !== eyes) { next.eye=eyes; next.since=now; return next; }
    if (now-state.since >= (eyes === 'open' ? 2000 : 1200)) {next.pick=eyes === 'open' ? 0 : 1;next.phase='spent';}
  }
  return next;
}

export function solveRidge(samples, axis) {
  if (samples.length < 15) throw new Error('校准样本不足');
  // 特征长度可能不一致（视线模型加载前后帧混入），取多数长度并过滤，防止越界污染矩阵
  const tally = new Map();
  for (const s of samples) tally.set(s.features.length, (tally.get(s.features.length) ?? 0) + 1);
  const n = [...tally.entries()].sort((a, b) => b[1] - a[1])[0][0];
  samples = samples.filter(s => s.features.length === n);
  if (samples.length < 15) throw new Error('校准样本不足');
  const matrix = Array.from({length:n},(_,i)=>Array.from({length:n+1},(_,j)=>j===n ? samples.reduce((s,r)=>s+r.features[i]*r.target[axis],0) : samples.reduce((s,r)=>s+r.features[i]*r.features[j],0)+(i===j ? .00001 : 0)));
  for (let i=0;i<n;i++) {
    let pivot=i;for(let j=i+1;j<n;j++) if(Math.abs(matrix[j][i])>Math.abs(matrix[pivot][i])) pivot=j;
    [matrix[i],matrix[pivot]]=[matrix[pivot],matrix[i]];
    if(Math.abs(matrix[i][i])<1e-10) throw new Error('无法建立视线映射');
    const d=matrix[i][i]; for(let k=i;k<=n;k++)matrix[i][k]/=d;
    for(let j=0;j<n;j++)if(j!==i){const f=matrix[j][i];for(let k=i;k<=n;k++)matrix[j][k]-=f*matrix[i][k];}
  }
  return matrix.map(row=>row[n]);
}
export function predictGaze(model, features) {
  if (!model || !features?.every(Number.isFinite) || model.x.length > features.length) return null;
  const x=model.x.reduce((s,w,i)=>s+w*features[i],0), y=model.y.reduce((s,w,i)=>s+w*features[i],0);
  return Number.isFinite(x)&&Number.isFinite(y) ? {x,y} : null;
}

