import { Roll } from './roll.js';

const $ = id => document.getElementById(id);
const text = (id,s) => $(id).textContent = s;
const show = (id,yes) => $(id).hidden = !yes;
const val = id => $(id).value;
const paths = {
  folder:'M3 6h7l2 2h9v12H3z M3 11h18', plus:'M12 4v16M4 12h16', minus:'M4 12h16',
  settings:'M3 7h4m5 0h9M3 17h9m5 0h4M7 4h5v6H7zM12 14h5v6h-5z',
  download:'M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5', undo:'M8 5 3 10l5 5M3 10h12a5 5 0 0 1 0 10h-2',
  redo:'M16 5l5 5-5 5m5-5H9a5 5 0 0 0 0 10h2', save:'M4 4h13l3 3v13H4zM8 4v6h8V4M8 20v-6h8v6',
  history:'M3 5v6h6M3 11a9 9 0 1 1 1 6M12 7v5l3 2', start:'M5 5v14M19 5 8 12l11 7z',
  play:'M6 4 20 12 6 20z',pause:'M8 5v14M16 5v14',wave:'M3 10v4m4-8v12m5-15v18m5-14v10m4-7v4',
  loop:'M17 2l4 4-4 4M21 6H7a4 4 0 0 0-4 4v2m4 10-4-4 4-4m-4 4h14a4 4 0 0 0 4-4v-2',
  score:'M8 17V5l12-2v12M8 9l12-2M8 17a3 2 0 1 1-6 0 3 2 0 0 1 6 0M20 15a3 2 0 1 1-6 0 3 2 0 0 1 6 0',
  help:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M9 9a3 3 0 1 1 5 2c-2 1-2 2-2 3M12 17v.1',
  message:'M4 4h16v13H9l-5 4z',spark:'M10 4q1 8 8 9-7 1-8 9-1-8-8-9 7-1 8-9ZM19 2v6m-3-3h6',
  close:'M5 5l14 14M19 5 5 19'
};
const icon = name => '<svg aria-hidden="true" viewBox="0 0 24 24" fill="'+(name==='play'?'currentColor':'none')+'" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"><path d="'+paths[name]+'"/></svg>';
document.querySelectorAll('[data-ico]').forEach(b => b.insertAdjacentHTML('afterbegin',icon(b.dataset.ico)));
const esc = s => String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const styles = {anime:'动漫',classical:'古典',minimal:'极简',lyrical:'抒情',jazz:'爵士'};
const levels = {easy:'入门',medium:'中级',hard:'高级'};
const colors = {R:'#23877e',L:'#df8052',R2:'#736bb3',L2:'#bc668e'};
const names = {all:'全部',R:'右手',L:'左手',R2:'Ⅱ 右手',L2:'Ⅱ 左手'};
const hands = () => score.settings.mode==='duet' ? Object.keys(names) : ['all','R','L'];
const handOptions = all => hands().slice(all?0:1).map(h=>'<option value="'+h+'">'+names[h]+'</option>').join('');
const time = sec => [Math.floor(sec/60),Math.floor(sec%60)].map(x=>String(x).padStart(2,'0')).join(':');
const dateLabel = unix => new Date(unix*1000).toLocaleString('zh-CN',{dateStyle:'short',timeStyle:'short'});
const base = () => '/api/projects/'+doc.id;
const url = (type,height=720) => base()+'/export/'+type+'?rev='+doc.rev+'&height='+height;
let doc, score, config={}, changed=false, preview=null, version=null, alt=false, loading=false;
let stack=[], future=[], range=[0,16], loop=false, toastId, roll, cue=null, snapshot;
const original=new Audio();
original.preload='none';

function toast(msg) {
  let t=$('toast');
  (document.querySelector('dialog[open]')||document.body).append(t);
  text('toast',msg);show('toast',true);
  clearTimeout(toastId);toastId=setTimeout(()=>show('toast',false),5200);
}
async function task(title, fn){
  if(loading) return;
  loading=true;
  const busy=$('busy');
  (document.querySelector('dialog[open]')||document.body).append(busy);
  busy.querySelector('strong').textContent=title;
  show('busy',true);
  try { return await fn(); }
  catch(err){ toast(err.message||'无法完成，请确认本地服务正在运行。'); }
  finally { show('busy',false); loading=false; }
}
async function api(path,body,method,raw=false) {
  const options={headers:{'x-iori':'studio'},method:method||(body?'POST':'GET')};
  if(body instanceof FormData) options.body=body;
  else if(body) { options.headers['Content-Type']='application/json';options.body=JSON.stringify(body); }
  const res=await fetch(path,options);
  if(!res.ok){
    const problem=await res.json().catch(()=>({}));
    throw new Error(problem.detail||'操作失败，请检查输入或本地服务。');
  }
  return raw?res:res.json();
}
function sheet(title,html){
  text('heading',title);$('body').innerHTML=html;
  if(!$('sheet').open) $('sheet').showModal();
}
document.querySelectorAll('button.close').forEach(b=>b.onclick=()=>b.closest('dialog').close());
document.querySelectorAll('dialog').forEach(d=>d.oncancel=e=>{if(loading)e.preventDefault()});
function tab(id){
  for(const b of document.querySelectorAll('[data-tab]')){
    const yes=b.dataset.tab===id;b.classList.toggle('active',yes);show(b.dataset.tab,yes);
  }
}
document.querySelectorAll('[data-tab]').forEach(b=>b.onclick=()=>tab(b.dataset.tab));

function protect() {
  if(preview){toast('请先采纳或放弃当前试听版。');return false}
  return !changed || confirm('当前仍有未保存的编辑。放弃这些编辑并继续？');
}
window.onbeforeunload=e=>{if(changed||preview){e.preventDefault();e.returnValue=true}};
function buttons(){
  const frozen=!!(preview||version);
  roll.readOnly=frozen;
  for(const id of ['prompt','note','revise','tempo','versions']) $(id).disabled=frozen;
  $('save').disabled=frozen||!changed;
  $('undo').disabled=frozen||!stack.length;
  $('redo').disabled=frozen||!future.length;
  text('state',version?'历史版本 v'+version:preview?(alt?'试听 A · 原版':'试听 B · 提案'):changed?'尚未保存':'v'+doc.rev+' · 已保存在本机');
  show('proposal',frozen);
  if(frozen){
    $('hearA').classList.toggle('active',alt);$('hearB').classList.toggle('active',!alt);
    text('accept',version?'恢复为新版':'采纳 B');
    text('reject',version?'返回':'放弃');
  }
  $('print').disabled=$('export').disabled=frozen;
  for(const b of $('suggestions').children) b.disabled=frozen;
  for(const id of ['first','last','all','hand']) $(id).disabled=frozen;
  for(const b of $('log').querySelectorAll('button')) b.disabled=frozen;
}
function setDoc(data,reset=false){
  stop();
  doc=data;score=structuredClone(data.score);changed=false;stack=[];future=[];preview=version=null;
  cue=null;alt=false;
  if(reset){
    loop=false; $('loop').classList.remove('active');roll.solo('all');
    original.removeAttribute('src');original.load();
    if(doc.audio) original.src=base()+'/audio';
    $('prompt').value='';
    $('hand').innerHTML=handOptions(true);
    tab('assistant');
  }
  roll.focus(null);roll.load(score);
  if(reset) roll.seek(0);
  show('orig',doc.audio);
  setRange(...(reset?[0,Math.min(16,roll.barLength)]:range));
  drawHands();inspect(null);refresh();renderLog();renderInfo();buttons();
}
function drawHands(){
  $('hands').innerHTML=hands().map(h=>'<button data-hand="'+h+'" class="'+(roll.hand===h?'active':'')+'">'+
    (colors[h]?'<i style="--dot:'+colors[h]+'"></i>':'')+names[h]+'</button>').join('');
  for(const b of $('hands').children) b.onclick=()=>{original.pause();roll.solo(b.dataset.hand);drawHands()};
}
function refresh(){
  const cfg=score.settings;
  text('title',score.title);document.title=score.title+' · Iori Studio';
  text('meta',[cfg.mode==='duet'?'四手联弹':'钢琴独奏',styles[cfg.style],levels[cfg.difficulty],
    Math.ceil(roll.duration/4)+' 小节',roll.notes.length.toLocaleString()+' 音符'].join('   /   '));
  $('tempo').value=roll.bpm;
  text('total',time(roll.duration/roll.bps));overview();
  const issues=preview&&!alt?preview.issues:doc.issues;
  text('count',changed?'·':issues.length);
  $('checks').innerHTML=changed?'<p>保存版本后将重新检查乐谱。</p>':
    '<strong>'+(issues.length?'建议复核 '+issues.length+' 处':'当前规则未发现异常')+'</strong><p class="muted">按实际持键检查跨度、碰撞和大跳。踏板延音不计作持键，实际手感仍需试弹。</p>'+
    issues.slice(0,200).map(i=>'<div class="entry"><button class="link" data-at="'+Number(i.t)+'">第 '+(1+Math.floor(i.t/4))+' 小节 · '+esc(names[i.hand]||i.hand)+'</button><p>'+esc(i.message)+'</p></div>').join('');
  $('checks').querySelectorAll('button').forEach(b=>b.onclick=()=>{original.pause();roll.seek(+b.dataset.at)});
}
function renderInfo(){
  const s=score.settings;
  const values=[['拍号','4/4'],['初始旋律',score.lead+' 个音符'],['最大手距',s.span+' 半音'],['织体密度',s.density],['力度',s.energy],['延音踏板',s.pedal?'开':'关']];
  $('info').innerHTML='<strong>改编设置</strong><dl>'+values.map(([k,v])=>'<dt>'+k+'</dt><dd>'+esc(v)+'</dd>').join('')+'</dl>'+
    '<p>'+esc(score.prompt||'按面板参数改编')+'</p><p class="muted">'+esc(score.summary)+'</p><p class="muted">'+esc(score.trace.join(' · '))+'</p>'+
    '<strong>参考作品</strong>'+(score.references.map(r=>'<div class="entry">'+esc(r.name)+'<p class="muted">'+r.density.toFixed(1)+' 音符/拍 · 分解型起音 '+Math.round(r.arpeggio*100)+'%</p></div>').join('')||'<p class="muted">未使用外部参考谱</p>')+
    '<p class="muted">固定节拍下的旋律与和声估计可能有误。请通过原曲对照和逐音编辑复核。</p>';
}
function renderLog(){
  const items=score.comments.slice().reverse();
  text('logcount',items.length+' 条');
  $('log').innerHTML=items.map((m,i)=>'<div class="entry"><button class="link" data-i="'+i+'">第 '+(Math.floor(m.start/4)+1)+'–'+Math.ceil(m.end/4)+' 小节 · '+names[m.hand]+' · v'+m.rev+'</button><p>'+esc(m.text)+'</p></div>').join('')||
    '<p class="muted">还没有留言。选中乐段后写下听感，或让助手先做一版供你比较。</p>';
  for(const b of $('log').querySelectorAll('button'))b.onclick=()=>{
    original.pause();const m=items[+b.dataset.i];setRange(m.start,m.end);roll.seek(m.start);$('hand').value=m.hand;$('prompt').value=m.text;
  };
}
function setRange(start,end){
  const max=roll.barLength;
  start=Math.max(0,Math.min(start,max-.25));end=Math.max(start+.25,Math.min(end,max));
  range=[start,end];roll.setLoop(start,end,loop);
  $('first').max=$('last').max=max/4;$('first').value=Math.floor(start/4)+1;$('last').value=Math.ceil(end/4);
  text('region',time(start/roll.bps)+' – '+time(end/roll.bps)+'　·　'+(end-start)+' 拍');
  overview();
}
function overview(){
  if(!roll||!doc)return;
  const canvas=$('overview'), w=canvas.clientWidth,h=canvas.clientHeight;
  const scale=window.devicePixelRatio||1;
  canvas.width=w*scale;canvas.height=h*scale;
  snapshot=document.createElement('canvas');snapshot.width=canvas.width;snapshot.height=canvas.height;
  const g=snapshot.getContext('2d');g.scale(scale,scale);
  const factor=w/roll.barLength;
  g.fillStyle='#f3f4ef';g.fillRect(0,4,w,h-8);
  g.fillStyle='#e1eee7';g.fillRect(range[0]*factor,4,(range[1]-range[0])*factor,h-8);
  const pp=roll.notes.map(n=>n.p), lo=Math.min(...pp), hi=Math.max(...pp);
  for(const n of roll.notes){
    g.fillStyle=colors[n.hand];g.globalAlpha=.45+n.v/245;
    g.fillRect(n.t*factor,8+(hi-n.p)/(hi-lo||1)*(h-19),Math.max(1,n.d*factor-1.5),3);
  }
  cursor(roll.beat);
}
function cursor(beat){
  if(!snapshot)return;
  const c=$('overview'), g=c.getContext('2d'),x=beat/roll.barLength*c.width;
  g.clearRect(0,0,c.width,c.height);g.drawImage(snapshot,0,0);
  g.fillStyle='#163d37';g.fillRect(x,0,2*devicePixelRatio,c.height);g.fillRect(x-3,0,8,5);
}
new ResizeObserver(overview).observe($('overview'));
$('overview').onclick=e=>{original.pause();roll.seek(e.offsetX/e.currentTarget.clientWidth*roll.barLength)};
function tick(beat,playing){
  if(!roll)return;cursor(beat);text('time',time(beat/roll.bps));
  if($('play').dataset.playing!==String(playing)){
    $('play').innerHTML=icon(playing?'pause':'play');$('play').dataset.playing=playing;
  }
}
function stop(){original.pause();roll?.pause()}
function play(){original.pause();if(roll.playing)roll.pause();else roll.play()}
$('play').onclick=play;
$('rewind').onclick=()=>{stop();roll.seek(loop?range[0]:0)};
$('loop').onclick=()=>{loop=!loop;$('loop').classList.toggle('active',loop);setRange(...range)};
$('orig').onclick=async()=>{
  if(!original.paused){original.pause();return}
  roll.pause();
  try{
    if(loop&&(roll.beat<range[0]||roll.beat>=range[1]))roll.seek(range[0]);
    original.currentTime=roll.beat/(score.sourceBpm||doc.score.bpm)*60+score.offset;
    await original.play();
  }catch{toast('浏览器无法试听此原始格式。可先转为 WAV 或 MP3。')}
};
original.onplay=()=>$('orig').classList.add('active');
original.onpause=()=>$('orig').classList.remove('active');
original.ontimeupdate=()=>{
  if(original.paused||!doc)return;
  let t=Math.max(0,(original.currentTime-score.offset)*(score.sourceBpm||doc.score.bpm)/60);
  if(loop&&(t<range[0]-.05||t>=range[1])){t=range[0];original.currentTime=t*60/(score.sourceBpm||doc.score.bpm)+score.offset}
  roll.seek(t);
};
$('minus').onclick=()=>roll.zoom(.8);$('plus').onclick=()=>roll.zoom(1.25);
$('all').onclick=()=>setRange(0,roll.barLength);
$('first').onchange=$('last').onchange=()=>{
  original.pause();const a=Math.max(1,Math.round(+val('first'))),b=Math.max(a,Math.round(+val('last')));
  setRange((a-1)*4,b*4);roll.seek(range[0]);
};
for(const b of $('suggestions').children)b.onclick=()=>$('prompt').value=b.textContent;
function inspect(n){
  const box=$('inspector');
  if(!n||preview||version){
    box.innerHTML='<span class="muted">'+(preview||version?'试听时暂时锁定音符编辑。':'点击音符编辑音高、时值、力度和声部。')+'</span>';
    return;
  }
  const pitch=['C','C♯','D','D♯','E','F','F♯','G','G♯','A','A♯','B'][n.p%12]+(Math.floor(n.p/12)-1);
  const field=(k,name,min,max,step=1)=>'<label>'+name+'<input type="number" data-k="'+k+'" min="'+min+'" max="'+max+'" step="'+step+'" value="'+n[k]+'"></label>';
  box.innerHTML='<b>'+pitch+'</b>'+field('p','音高',21,108)+field('d','时值 / 拍',.25,64,.25)+field('v','力度',1,127)+
    '<label>声部<select data-k="hand">'+handOptions(false)+'</select></label><button id="del" class="link">删除</button>';
  box.querySelector('select').value=n.hand;
  for(const f of box.querySelectorAll('[data-k]')) f.onchange=()=>{
    if(!f.checkValidity()||!f.value){inspect(n);return}
    const k=f.dataset.k,x=k==='hand'?f.value:+f.value;
    edit(score.notes.map(m=>m.id===n.id?{...m,[k]:x}:m));
  };
  $('del').onclick=()=>{if(score.notes.length>1){edit(score.notes.filter(m=>m.id!==n.id));inspect(null)}};
}
function swap(next,fromRoll=false){
  score=next;changed=true;if(!fromRoll)roll.load(score);refresh();buttons();setRange(...range);
}
function edit(notes,bpm=score.bpm,fromRoll=false){
  if(preview||version)return;
  stack.push(score);if(stack.length>40)stack.shift();future=[];
  swap({...score,notes,bpm,settings:{...score.settings,bpm}},fromRoll);
}
$('undo').onclick=()=>{if(stack.length){future.push(score);swap(stack.pop())}};
$('redo').onclick=()=>{if(future.length){stack.push(score);swap(future.pop())}};
$('tempo').onchange=()=>{
  const bpm=+val('tempo');
  if(bpm>=20&&bpm<=300&&roll.duration*60/bpm<=620)edit(score.notes,bpm);
  else{$('tempo').value=score.bpm;toast('速度需为 20–300 BPM，且总时长不能超过约 10 分钟。')}
};
document.addEventListener('keydown',e=>{
  if(!doc||loading||document.querySelector('dialog[open]')||e.target.matches('input,select,textarea,button'))return;
  if(e.code==='Space'){e.preventDefault();play()}
  if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='z'){e.preventDefault();$(e.shiftKey?'redo':'undo').click()}
});
async function save(label='手动校订',data={}){
  const saved=await api(base()+'/save',{base:doc.rev,label,...(changed?{notes:score.notes,bpm:score.bpm}:{}),...data});
  setDoc(saved);
}
$('save').onclick=()=>task('正在保存',()=>save());
function msg(){
  const s=val('prompt').trim();
  if(!s)throw new Error('请先填写修改要求或留言。');
  return {text:s,start:range[0],end:range[1],hand:val('hand')};
}
$('note').onclick=()=>task('记下你的想法',async()=>{
  await save('乐段留言',{message:msg()});$('prompt').value='';
});
function previewState(){
  stop();alt=false;roll.focus(null);roll.load({...score,notes:preview.notes});roll.seek(preview.start);
  inspect(null);refresh();buttons();text('reply',preview.reply);text('details',preview.trace.join(' · ')+'。A 为当前版，B 为候选版。');
  $('proposal').scrollIntoView({block:'nearest'});
}
$('revise').onclick=()=>task('正在修改选区并复核手距',async()=>{
  stop();const message=msg();
  if(changed) await save('修改前快照');
  const result=await api(base()+'/preview',{base:doc.rev,message,config});
  preview={...result,message,start:message.start};previewState();
});
function hear(a){
  alt=a;stop();
  roll.load(alt?score:{...score,notes:preview.notes,bpm:preview.bpm||score.bpm});
  roll.seek(preview.start);buttons();refresh();roll.play();
};
$('hearA').onclick=()=>hear(true);
$('hearB').onclick=()=>hear(false);
$('accept').onclick=()=>task('保存新版本',async()=>{
  if(version) await save('恢复 v'+version,{restore:version});
  else await save('采纳助手提案',{notes:preview.notes,message:preview.message});
  $('prompt').value='';
});
$('reject').onclick=()=>setDoc(doc);
$('versions').onclick=()=>{
  if(!protect())return;
  sheet('历史版本',doc.history.map(r=>'<button class="download" data-rev="'+r.rev+'"><span>v'+r.rev+' · '+esc(r.label)+
    '<small>'+dateLabel(r.created)+'</small></span>'+(r.rev===doc.rev?'当前':'试听')+'</button>').join(''));
  for(const b of $('body').children)b.onclick=()=>task('正在读取',async()=>{
    const v=+b.dataset.rev;
    if(v===doc.rev){$('sheet').close();return}
    const old=await api(base()+'?rev='+v);
    $('sheet').close();setDoc(doc);tab('assistant');
    version=v;preview={...old.score,issues:old.issues,start:roll.beat,reply:'试听 v'+v,trace:['恢复会创建新版本，原有历史仍保留。']};
    previewState();roll.load(old.score);refresh();
  });
};
$('library').onclick=()=>task('正在读取本机乐谱',async()=>{
  const list=await api('/api/projects');
  sheet('我的乐谱',list.map(p=>'<div class="row"><button class="download" data-id="'+p.id+'"><span style="white-space:normal;overflow-wrap:anywhere">'+esc(p.title)+'<small>v'+p.rev+' · '+dateLabel(p.updated)+'</small></span>打开</button>'+
    (p.id!==doc.id?'<button data-remove="'+p.id+'" data-rev="'+p.rev+'">删除</button>':'')+'</div>').join('')+
    '<p class="muted">项目与原始音频保存在本机，只有点击保存版本的编辑会写入历史。切到其他作品后可删除旧项目。</p>');
  $('body').querySelectorAll('[data-id]').forEach(b=>b.onclick=()=>{
    if(!protect())return;
    task('正在打开',async()=>{setDoc(await api('/api/projects/'+b.dataset.id),true);$('sheet').close()});
  });
  $('body').querySelectorAll('[data-remove]').forEach(b=>b.onclick=()=>{
    if(confirm('永久删除此本机项目的所有版本、留言和项目内的音频副本？')) task('正在删除',async()=>{
      await api('/api/projects/'+b.dataset.remove+'?rev='+b.dataset.rev,null,'DELETE');b.parentElement.remove();
    });
  });
});
$('new').onclick=()=>{
  if(!protect())return;
  stop();
  text('explain',config.url?'使用 '+config.model+' 规划改编。实际转谱与生成在本机完成。':'本地模式识别风格、难度与密度等关键词。也可在顶部接入自己的模型。');
  $('compose').showModal();
};
$('roll').addEventListener('pointerdown',()=>original.pause(),true);
const chosen=new Map();
function chips(){
  $('chosen').replaceChildren();
  for(const [id,name] of chosen){
    const b=document.createElement('button');b.type='button';b.textContent=name+' ×';b.className='active';
    b.onclick=()=>{chosen.delete(id);chips()};$('chosen').append(b);
  }
}
async function lookup(){
  const q=val('lookup').trim(), data=await api('/api/references?q='+encodeURIComponent(q));
  const box=$('matches');box.replaceChildren();
  if(!data.length)box.textContent=q?'没有符合条件的参考谱。':'还没有索引。用 python -m iori.references "本地乐谱目录" 建立后点搜索。也可直接在上方导入。';
  for(const m of data){
    const b=document.createElement('button');b.type='button';
    b.textContent='+ '+m.name+' · '+m.density.toFixed(1)+' 音符/拍';
    b.onclick=()=>{chosen.set(m.id,m.name);chips()};box.append(b);
  }
}
$('find').onclick=()=>task('搜索本地参考谱',lookup);
$('lookup').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();$('find').click()}};
$('corpus').ontoggle=()=>{if($('corpus').open)$('find').click()};
const fileHint=() => text('filename',$('source').files[0]?.name||'拖入一首歌，或点击选择文件');
$('source').onchange=fileHint;
$('drop').ondragover=e=>{e.preventDefault();$('drop').classList.add('drag')};
$('drop').ondragleave=()=>$('drop').classList.remove('drag');
$('drop').ondrop=e=>{
  e.preventDefault();$('drop').classList.remove('drag');
  if(e.dataTransfer.files.length!==1){toast('请一次导入一首歌。');return}
  $('source').files=e.dataTransfer.files;fileHint();
};
$('density').oninput=()=>text('den',val('density'));$('energy').oninput=()=>text('eng',val('energy'));
async function generate(demo){
  if(!$('create').reportValidity())return;
  if(!demo&&!$('source').files.length){toast('请选择歌曲，或使用原创示例。');return}
  const settings={bpm:+val('bpm')||null,style:val('style'),mode:val('mode'),difficulty:val('difficulty'),
    density:+val('density'),energy:+val('energy'),span:+val('span'),pedal:$('pedal').checked};
  const form=new FormData();
  if(!demo)form.set('source',$('source').files[0]);
  for(const f of $('refs').files)form.append('refs',f);
  form.set('options',JSON.stringify({title:val('name'),prompt:val('brief'),indexed:[...chosen.keys()],config,settings}));
  const data=await api('/api/projects',form);
  $('compose').close();setDoc(data,true);$('source').value='';$('name').value='';$('brief').value='';$('refs').value='';chosen.clear();chips();fileHint();
}
$('create').onsubmit=e=>{e.preventDefault();task('分析旋律、和声与演奏手距',()=>generate(false))};
$('demo').onclick=()=>task('正在改编原创小品',()=>generate(true));
$('model').onclick=()=>{
  $('url').value=config.url||'';$('llm').value=config.model||'';$('key').value=config.key||'';$('provider').showModal();
};
$('url').oninput=()=>$('key').value='';
function applyConfig(next){
  config=next;
  $('model').innerHTML=icon('settings')+(config.url?'模型已配置':'本地模式');
  $('provider').close();$('settings').reset();
}
$('settings').onsubmit=e=>{
  e.preventDefault();const url=val('url').trim(),model=val('llm').trim(),key=val('key').trim();
  if(url&&!model){toast('请填写模型名称。');return}
  applyConfig(url?{url,model,key}:{});
};
$('offline').onclick=()=>applyConfig({});
$('provider').onclose=()=>$('settings').reset();
function exportReady(){
  if(changed){toast('请先保存当前版本，再预览或导出。');return false}
  stop();return true;
}
$('print').onclick=()=>{if(exportReady())window.open(url('pdf'),'_blank','noopener')};
$('export').onclick=()=>{
  if(!exportReady())return;
  const formats=[['pdf','钢琴总谱','A4 矢量 PDF · 含双人声部'],['mid','MIDI','按手分轨 · 含演奏力度'],['mp3','MP3','钢琴试听 · 立体声'],['musicxml','MusicXML','继续编辑或排版'],['mp4','HD 视频','720p · 琴键与落音可视化',720],['mp4','Full HD 视频','1080p · 琴键与落音可视化',1080],['json','工程快照','音符、参数与校订记录']];
  sheet('导出 · v'+doc.rev,formats.map(([fmt,name,hint,height])=>'<button class="download" data-fmt="'+fmt+'" data-height="'+(height||720)+'"><span>'+name+'<small>'+hint+'</small></span>'+icon('download')+'</button>').join(''));
  for(const b of $('body').children)b.onclick=()=>task('正在本机制作 '+b.dataset.fmt.toUpperCase(),async()=>{
    const {fmt,height}=b.dataset;
    const res=await api(url(fmt,height),null,'GET',true);
    const link=document.createElement('a');link.href=URL.createObjectURL(await res.blob());
    link.download=score.title.replace(/[<>:"/\\|?*]/g,'-')+'-v'+doc.rev+(fmt==='mp4'?'-'+height+'p':'')+'.'+fmt;
    link.click();setTimeout(()=>URL.revokeObjectURL(link.href),60000);
  });
};
$('tips').onclick=()=>sheet('校订指南','<p>空格播放或暂停。点击上方全曲缩略图定位，点击左侧琴键试听。开启循环可反复听选区。</p><p>双击空白添加，拖动音符改变起点和音高，拖动右边缘改变时值。选中后可用方向键移动，Shift + 上下键移动八度。单听声部时新增的音符归入该声部。</p><p>Shift 拖动选择乐段。Ctrl + 滚轮横向缩放，Alt + 滚轮调整行高，Shift + 滚轮左右移动。</p><p>先保存手动校订，再导出。生成试听版会为未保存的手动修改先建快照。检查通过也需试弹。</p>');
roll=new Roll($('roll'),{select:inspect,change:notes=>edit(notes,score.bpm,true),time:tick,range:(a,b)=>{setRange(...(preview?range:[a,b]));tab('assistant')}});
task('正在打开乐谱',async()=>{
  const items=await api('/api/projects');
  const data=items.length?await api('/api/projects/'+items[0].id):await api('/api/projects',new FormData());
  setDoc(data,true);
});
