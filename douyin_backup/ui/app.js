'use strict';
const $ = id => document.getElementById(id);
const size = 20;
let result = null, page = 0, selected = '', busy = '', lastQuery = '', revision = 0;
let timer, ordered = [], cachedCount=0, totalCount=0, missing=[];
const images = new IntersectionObserver(entries => {
  for (const entry of entries) {
    if (!entry.isIntersecting) continue;
    const img = entry.target.querySelector('img');
    images.unobserve(entry.target);
    call('cover',img.dataset.key).then(data => {
      if (!img.isConnected) return;
      if (!data.src) {img.parentNode.querySelector('small').textContent='封面不可用';return;}
      img.onload = () => {img.hidden=false;img.parentNode.classList.add('loaded');};
      img.src = data.src;
    });
  }
}, {rootMargin:'190px'});
function toast(text) {
  clearTimeout(timer);
  $('toast').textContent = text;
  $('toast').hidden = false;
  timer = setTimeout(() => $('toast').hidden = true, 2400);
}
async function call(method, value = '') {
  try { return await window.localApp(method, value); }
  catch { return {error:'本地程序连接已断开，请关闭并重新启动。'}; }
}
async function init() {
  const data = await call('init');
  if (data.error) {
    $('count').textContent = '读取失败';
    $('error').textContent = data.error;
    return;
  }
  $('count').textContent = data.count
    ? '本地已收录 ' + data.count.toLocaleString() + ' 条' + (data.missing ? '（缺时间 ' + data.missing + ' 条）' : '')
    : '暂无记录，请先同步';
  $('syncLabel').textContent=data.paused?'继续同步':'一键同步';
  $('update').title='增量检查喜欢，继续补齐历史资料。已缓存 '+data.covers+' 张封面。';
  cachedCount=data.cached || 0;
  totalCount=data.count;
  $('cached').textContent='已有资料 · '+cachedCount.toLocaleString();
  $('cached').disabled=!cachedCount;
  $('cached').title='浏览已经保存在本机的作品资料';
}
function setBusy(kind) {
  busy = kind;
  $('update').disabled = !!busy;
  $('fill').disabled = !!busy || !missing.length;
  document.querySelectorAll('.locate,.url').forEach(b => b.disabled = !!busy);
}
window.showStatus = async ({text,done,progress}) => {
  $('status').hidden = false;
  $('msg').textContent = text;
  $('stop').hidden = !!done || !busy;
  $('stop').disabled=false;
  $('stop').textContent = busy==='sync'?'暂停同步':busy==='fill'?'暂停补充':'停止查找';
  $('meter').hidden=!!done || busy!=='sync';
  if (progress?.[1]) {
    $('meter').max=progress[1]; $('meter').value=progress[0];
  } else $('meter').removeAttribute('value');
  $('dismiss').hidden = !done;
  if (done) {
    const updated = ['fill','sync'].includes(busy);
    setBusy('');
    if (updated) {
      await init();
      if (result) await query(lastQuery,true);
    }
  }
};
// The desktop browser dismisses native confirm() prompts automatically.
function confirmAction(kind, count) {
  const dialog = $('confirmTask');
  if (dialog.open) return false;
  const sync = kind === 'sync';
  const resume = sync && $('syncLabel').textContent === '继续同步';
  $('taskTitle').textContent = sync ? (resume ? '继续同步喜欢列表？' : '同步整个喜欢列表？') : '补充当前搜索结果？';
  $('taskScope').textContent = sync
    ? '将打开专用抖音窗口，检查新增点赞，并补充历史文案和封面。范围包括当前筛选之外的作品，请确认登录的是自己的账号。'
    : '只补充当前搜索结果中缺少封面的 '+count+' 条作品，可能包括其他页的结果。';
  $('taskPrivacy').textContent = sync
    ? '抖音及其图片服务会收到请求。资料只保存在本机。可随时暂停，继续时从列表顶部查找，跳过已有封面。'
    : '抖音官方分享页和图片服务会收到请求。资料只保存在本机，不下载视频，可随时暂停。';
  $('startTask').textContent = sync ? (resume ? '继续同步' : '开始同步') : '开始补充';
  return new Promise(resolve => {
    // Escape closes the dialog without choosing a button, even after a prior approval.
    dialog.returnValue = '';
    dialog.addEventListener('close', () => resolve(dialog.returnValue === 'start'), {once:true});
    dialog.showModal();
  });
}
$('cancelTask').onclick = () => $('confirmTask').close('cancel');
$('startTask').onclick = () => $('confirmTask').close('start');
async function run(kind, id = '') {
  if (busy) return;
  if ((kind === 'sync' || kind === 'fill') && !(await confirmAction(kind, id.length))) return;
  if (busy) return;
  setBusy(kind);
  window.showStatus({text:kind === 'fill'?'准备补充作品资料…':kind === 'sync' ? '正在准备同步，请在抖音窗口确认已登录…' : '正在启动定位窗口…'});
  const data = await call(kind,id);
  if (data.error) window.showStatus({text:data.error,done:true});
}
function highlight(id) {
  selected = id;
  document.querySelectorAll('article').forEach(el => el.classList.toggle('active', el.dataset.id === id));
  const index = ordered.findIndex(r=>r.id === selected);
  $('browse').hidden = index < 0;
  $('position').textContent = (index+1)+' / '+ordered.length;
  $('backOne').disabled = index <= 0;
  $('forwardOne').disabled = index >= ordered.length-1;
}
function move(delta) {
  const index = ordered.findIndex(r=>r.id === selected)+delta;
  if (!ordered[index]) return;
  page = Math.floor(index/size);
  selected = ordered[index].id;
  render();
  document.querySelector('article.active').scrollIntoView({block:'center'});
}
$('backOne').onclick = ()=>move(-1);
$('forwardOne').onclick = ()=>move(1);
$('openActive').onclick = async () => {
  const response = await call('open',selected);
  if (response.error) toast(response.error);
};
function render() {
  if (!result) return;
  let rows = result.rows.filter(r => $('kind').value === 'all' || ($('kind').value === 'note') === r.note);
  if ($('coverage').value==='ready') rows=rows.filter(r=>r.caption || r.author || r.cover);
  if ($('coverage').value==='pending') rows=rows.filter(r=>!r.cover);
  if ($('sort').value === 'like') rows.sort((a,b)=>b.order-a.order);
  if ($('sort').value === 'old') rows.reverse();
  ordered = rows;
  const pages = Math.ceil(rows.length/size);
  page=Math.max(0,Math.min(page,pages-1));
  missing=rows.filter(r=>!r.cover).slice(0,120).map(r=>r.id);
  $('fill').disabled = !!busy || !missing.length;
  $('fillText').textContent = missing.length?'补充资料 · '+missing.length:rows.length?'封面已齐':'暂无待补';
  const cached = rows.filter(r=>r.cover).length;
  $('coverageText').textContent = '当前结果有 '+cached+' 张本地封面'+(result.keywords?' · 关键词检索范围为已缓存的 '+cachedCount+' 条资料及全部作品 ID':' · 仅在确认补充或同步后联网获取资料');
  $('range').textContent = !result.start ? (result.keywords?'搜索结果':$('coverage').value==='ready'?'已有资料':'全部作品') :
    result.start === result.end ? result.start : result.start+' 至 '+result.end;
  $('found').textContent = rows.length.toLocaleString()+' 条';
  images.disconnect();
  $('list').replaceChildren();
  if (!rows.length) {
    const p = document.createElement('p');
    p.className = 'empty';
    p.textContent = result.keywords && cachedCount<totalCount ? '本地未找到匹配文案。还有部分作品没有资料，试试去掉关键词，先按时间筛选并补充。' : '没有符合条件的作品。试试扩大时间范围，或调整作品类型。';
    $('list').append(p);
  }
  for (const row of rows.slice(page*size, (page+1)*size)) {
    const el = $('entry').content.firstElementChild.cloneNode(true);
    const get = s=>el.querySelector(s);
    el.dataset.id = row.id;
    el.onclick = e => {if (!e.target.closest('button')) highlight(row.id);};
    if (row.id === selected) el.classList.add('active');
    get('use').setAttribute('href',row.note?'#note':'#play');
    get('small').textContent = row.cover?'加载中':'暂无封面';
    get('.type').classList.toggle('note',row.note);
    get('.mediaKind').textContent = row.note?'图文':'视频';
    const caption=get('.caption');
    caption.textContent=row.caption || (row.author || row.cover?'原作品没有文案':'尚未获取作品资料');
    if (!row.caption) {caption.classList.add('muted');caption.disabled=true;caption.title='';}
    caption.onclick=()=>{
      caption.classList.toggle('expanded');
      caption.setAttribute('aria-expanded',String(caption.classList.contains('expanded')));
      highlight(row.id);
    };
    get('.author').textContent=row.author?'@'+row.author:'';
    if (row.cover) {
      const img=get('img');
      img.dataset.key=row.id;
      img.onerror=()=>{get('small').textContent='封面不可用';};
    images.observe(get('.type'));
    }
    if (row.seconds && !row.note) {
      const secs=row.seconds;
      get('.duration').hidden=false;
      get('.duration').textContent=[...(secs>=3600?[Math.floor(secs/3600)]:[]),Math.floor(secs/60)%60,secs%60].map(n=>String(n).padStart(2,'0')).join(':');
    }
    get('strong').textContent = row.date.slice(0,10) || '无发布时间';
    get('.time').textContent = row.date.slice(11);
    get('.url').textContent = row.url;
    get('.copy').onclick = async () => {
      try {await navigator.clipboard.writeText(row.url); toast('链接已复制');}
      catch {prompt('请复制作品链接',row.url);}
    };
    get('.type').onclick=get('.direct').onclick = async () => {
      highlight(row.id);
      const resp = await call('open',row.id);
      if (resp.error) toast(resp.error);
    };
    get('.locate').disabled = get('.url').disabled = !!busy;
    get('.locate').onclick = get('.url').onclick = () => {highlight(row.id); run('locate',row.id);};
    $('list').append(el);
  }
  highlight(selected);
  $('pages').textContent = (page+1)+' / '+pages;
  $('pages').parentElement.hidden = pages <= 1;
  $('prev').disabled = page === 0;
  $('next').disabled = page+1 >= pages;
}
async function query(value, keep=false, coverage='all') {
  const seq = ++revision;
  $('error').textContent = '';
  const data = await call('query',value);
  if (revision !== seq) return;
  if (data.error) {
    $('error').textContent = data.error;
    $('results').hidden = true;
    return;
  }
  lastQuery = value;
  result = data;
  $('q').value = value;
  $('from').value = data.start; $('to').value = data.end;
  document.body.classList.add('showing');
  $('results').hidden = false;
  if (!keep) {
    page=0;
    $('kind').value = 'all';
    $('coverage').value = coverage;
  }
  if (!busy) selected = '';
  render();
  if (!keep) window.scrollTo(0,0);
}
$('home').onclick = () => {
  revision++; result = null;
  $('error').textContent = $('q').value = '';
  document.body.classList.remove('showing');
  $('results').hidden = true;
  $('list').replaceChildren();
  $('q').focus();
};
$('form').onsubmit = event => {event.preventDefault();query($('q').value.trim() || '全部作品');};
$('quick').onclick = e => {
  if (e.target.id==='cached') query('全部作品',false,'ready');
  else if (e.target.tagName==='BUTTON') query(e.target.textContent);
};
$('dates').onclick = () => $('calendarDialog').showModal();
$('cancelDates').onclick = () => $('calendarDialog').close();
$('choose').onsubmit = e => {
  e.preventDefault();
  $('calendarDialog').close();
  query(($('from').value+' 至 '+$('to').value+' '+(result?.keywords || '')).trim());
};
$('stop').onclick = async () => {
  $('stop').disabled=true;
  $('msg').textContent='正在停止，请稍候…';
  await call('cancel');
};
$('dismiss').onclick = () => $('status').hidden = true;
$('update').onclick = () => run('sync');
$('fill').onclick=()=>{if (missing.length) run('fill',missing);};
$('coverage').onchange = $('kind').onchange = $('sort').onchange = () => {page=0;render();};
$('prev').onclick = () => {page--;render();window.scrollTo(0,0);};
$('next').onclick = () => {page++;render();window.scrollTo(0,0);};
init();
