const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let state, editing = false;
const csrf = $('meta[name=csrf]').content;
function toast(message) { $('#toast').textContent = message; $('#toast').hidden = false; setTimeout(() => $('#toast').hidden = true, 7000); }
async function api(path, data = {}) {
  const form = data instanceof FormData;
  const response = await fetch(path, {method:'POST', headers:{'X-CSRF-Token':csrf,...(!form?{'Content-Type':'application/json'}:{})},body:form?data:JSON.stringify(data)});
  if(response.status===401){location.href='/login';throw Error('ログインしてください。');}
  const result = await response.json().catch(()=>({error:'通信に失敗しました。処理結果を確認してください。'}));
  if(!response.ok) throw Error(result.error || '操作を完了できません。');
  return result;
}
async function task(button, fn) { if(button)button.disabled=true; try{await fn();await refresh();}catch(e){toast(e.message);}finally{if(button)button.disabled=false;} }
function changeView(name) { document.querySelectorAll('.view').forEach(e=>e.hidden=e.id!==name);document.querySelectorAll('.nav').forEach(e=>e.classList.toggle('active',e.dataset.view===name)); }
document.querySelectorAll('[data-view]').forEach(b=>b.addEventListener('click',()=>changeView(b.dataset.view)));
function empty(){return '<div class="empty"><div class="empty-icon">▤</div><h3>素材メールを待っています</h3><p>件名「【本日の投稿】」の画像と文章が、ここに届きます。<br>接続設定を済ませて、メールを確認してください。</p></div>';}
function jobHtml(j){
 const badge=k=>`<span class="badge">${k==='feed'?'通常投稿':'ストーリー'}：${esc(state.labels[j[k+'_state']]||j[k+'_state'])}</span>`;
 let controls=`<button data-action="edit" data-id="${j.id}">内容を編集</button><button data-action="publish" data-id="${j.id}">${state.settings.mode==='test'?'模擬投稿する':'投稿する'}</button>`;
 if(j.approval_needed)controls+=`<button data-action="approve" data-id="${j.id}">内容を承認</button>`;
 if(j.conflict)controls+=`<button data-action="keep" data-id="${j.id}">現在の素材を採用して競合を解消</button>`;
 for(const k of ['feed','story'])if(['unknown','needs_user','simulated','cancelled'].includes(j[k+'_state'])) controls+=`<button data-action="resolve" data-kind="${k}" data-id="${j.id}">${k==='feed'?'通常投稿':'ストーリー'}の結果を確認</button>`;
 controls+=`<button data-action="cancel" data-id="${j.id}">キャンセル</button>`;
 return `<article class="job"><div class="job-header"><strong>${esc(j.day)} <small>#${j.id}</small></strong><div>${badge('feed')} ${badge('story')}</div></div>${j.conflict?'<div class="notice">異なる内容の同日メールを検出しました。自動投稿を停止しています。現在の素材を確認してください。</div>':''}${j.approval_needed?'<div class="notice">投稿前の承認が必要です。</div>':''}<div class="job-body"><div class="previews"><figure><img src="/assets/${j.id}/feed?v=${esc(j.feed_path)}" alt="通常投稿用画像" loading="lazy"><figcaption>通常投稿</figcaption></figure><figure><img src="/assets/${j.id}/story?v=${esc(j.story_path)}" alt="ストーリー用画像" loading="lazy"><figcaption>ストーリー</figcaption></figure></div><div><p class="eyebrow">CAPTION</p><p class="caption">${esc(j.caption)}</p><small>${esc(j.content_id)}</small></div></div><div class="job-actions">${controls}</div></article>`;
}
function fillSettings(){const s=state.settings,f=$('#schedule-form');f.elements.start.value=s.start;f.elements.end.value=s.end;f.elements.interval.value=s.interval;$('#weekdays').innerHTML=['月','火','水','木','金','土','日'].map((v,i)=>`<label><input type="checkbox" value="${i}" ${s.weekdays.includes(i)?'checked':''}>${v}</label>`).join('');$('#mode-form').elements.mode.value=s.mode;}
async function refresh(){
 const r=await fetch('/api/state');if(r.status===401){location.href='/login';return;}state=await r.json();const s=state.settings;
 $('#today').textContent=state.today.replaceAll('-','.');$('#mode-badge').textContent=s.mode==='test'?'テストモード':'本番モード';$('#mode-notice').textContent=s.mode==='test'?'テストモードです。模擬投稿はInstagramに公開されません。':'本番モードです。投稿を実行するとInstagramに公開されます。';
 $('#auto-label').textContent=s.auto?'稼働中':'停止中';$('#auto-toggle').textContent=s.auto?'一時停止する':'開始する';$('#review-label').textContent=s.review?'ON':'OFF';$('#review-toggle').textContent=s.review?'確認なしに変更':'確認ありに変更';$('#window-label').textContent=s.start+' — '+s.end;
 const today=state.jobs.filter(j=>j.day===state.today);$('#today-jobs').innerHTML=today.map(jobHtml).join('')||empty();$('#all-jobs').innerHTML=state.jobs.map(jobHtml).join('')||empty();
 const alive=state.heartbeat && Date.now()-Date.parse(state.heartbeat)<30000;$('#worker-status').textContent=`実行PC：${state.pc} / ${alive?'ワーカー稼働中':'ワーカー停止・未確認'}`;$('#last-check').textContent='メール確認：'+(state.last_check?new Date(state.last_check).toLocaleString('ja-JP',{timeZone:'Asia/Tokyo'}):'未実行');
 $('#gmail-status').textContent=state.gmail_status || (state.gmail_ready?'パスワード登録済み・接続未確認':'未接続');$('#pc-name').textContent=state.pc;$('#ig-status').textContent=state.instagram_status;$('#flow-status').textContent=state.flow_ready?'操作設定ファイルあり（本番切替時に検証）':'操作設定は未登録です。本番投稿はまだ利用できません。';
 $('#events').innerHTML=state.events.map(e=>`<div class="event"><time>${esc(new Date(e.time).toLocaleString('ja-JP',{timeZone:'Asia/Tokyo'}))}</time><span class="${e.level==='error'?'error':''}">${esc(e.text)}${e.job_id?` <small>#${e.job_id}</small>`:''}</span></div>`).join('')||'<p>まだ履歴はありません。</p>';
 if(!editing)fillSettings();
}
$('#auto-toggle').onclick=e=>task(e.target,()=>api('/api/settings',{auto:!state.settings.auto}));
$('#review-toggle').onclick=e=>task(e.target,()=>api('/api/settings',{review:!state.settings.review}));
$('#fetch-publish').onclick=e=>task(e.target,async()=>{const r=await api('/api/fetch',{publish:true});toast(`${r.count}件の新しい素材を取得しました。投稿結果を確認してください。`);});
$('#fetch-only').onclick=e=>task(e.target,async()=>{const r=await api('/api/fetch');toast(`${r.count}件の新しい素材を取得しました。`);});
$('#import-form').onsubmit=e=>{e.preventDefault();task(e.submitter,async()=>{await api('/api/import',new FormData(e.target));toast('メールを取り込みました。');});};
$('#schedule-form').addEventListener('input',()=>editing=true);
$('#mode-form').addEventListener('input',()=>editing=true);
$('#schedule-form').onsubmit=e=>{e.preventDefault();const f=e.target;task(e.submitter,async()=>{await api('/api/settings',{start:f.elements.start.value,end:f.elements.end.value,interval:Number(f.elements.interval.value),weekdays:[...$('#weekdays').querySelectorAll('input:checked')].map(n=>Number(n.value))});editing=false;toast('設定を保存しました。');});};
$('#gmail-form').onsubmit=e=>{e.preventDefault();const f=e.target;task(e.submitter,async()=>{await api('/api/gmail',{password:f.elements.password.value});f.reset();toast('保存しました。「メールを確認」で接続を確認してください。');});};
$('#mode-form').onsubmit=e=>{e.preventDefault();const f=e.target;task(e.submitter,async()=>{await api('/api/settings',{mode:f.elements.mode.value,confirmation:f.elements.confirmation.value});f.elements.confirmation.value='';editing=false;toast('実行モードを更新しました。自動投稿は停止状態です。');});};
document.addEventListener('click',e=>{const b=e.target.closest('[data-action]');if(!b)return;const id=Number(b.dataset.id),action=b.dataset.action,j=state.jobs.find(j=>j.id===id);if(action==='edit'){const f=$('#edit-form');f.reset();f.elements.job_id.value=id;f.elements.caption.value=j.caption;$('#edit-dialog').showModal();return;}
 task(b,async()=>{let body={};if(action==='resolve'){const result=prompt('Instagramで公開状況を確認してください。公開済みなら「公開済み」、未公開を確認した場合は「未公開」と入力してください。');if(!['公開済み','未公開'].includes(result))return;body={kind:b.dataset.kind,result:result==='公開済み'?'published':'not_published',confirmed:true};}if(action==='keep'&&!confirm('画面に表示されている現在の素材を採用します。新しいメールの内容は採用しません。よろしいですか？'))return;await api(`/api/jobs/${id}/${action}`,body);toast('処理を完了しました。状態を確認してください。');});});
$('#close-edit').onclick=()=>$('#edit-dialog').close();
$('#edit-form').onsubmit=e=>{e.preventDefault();const f=e.target;task(e.submitter,async()=>{await api(`/api/jobs/${f.elements.job_id.value}/edit`,new FormData(f));$('#edit-dialog').close();toast('変更を保存しました。');});};
refresh().catch(e=>toast(e.message));setInterval(()=>{if(!document.hidden&&!$('#edit-dialog').open)refresh().catch(()=>{});},15000);
