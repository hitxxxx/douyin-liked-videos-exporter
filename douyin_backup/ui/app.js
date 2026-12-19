'use strict';
const $ = id => document.getElementById(id);
const size = 20;
let result = null, page = 0, selected = '', busy = '', lastQuery = '', revision = 0;
let timer, ordered = [];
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
    : '暂无记录，请先更新';
}
function setBusy(kind) {
  busy = kind;
  $('update').disabled = !!busy;
  document.querySelectorAll('.locate,.url').forEach(b => b.disabled = !!busy);
}
window.showStatus = async ({text,done}) => {
  $('status').hidden = false;
  $('msg').textContent = text;
  $('stop').hidden = done || busy !== 'locate';
  $('dismiss').hidden = !done;
  if (done) {
    const updated = busy === 'update';
    setBusy('');
    if (updated) {
      await init();
      if (result) await query(lastQuery);
    }
  }
};
async function run(kind, id = '') {
  if (busy) return;
  if (kind === 'update' && !confirm('将打开抖音网页，增量更新本地喜欢记录。首次使用可能需要完整读取列表。请等待任务完成后再关闭窗口。')) return;
  setBusy(kind);
  window.showStatus({text:kind === 'update' ? '正在更新，请在抖音窗口确认已登录…' : '正在启动定位窗口…'});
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
  if ($('sort').value === 'like') rows.sort((a,b)=>b.order-a.order);
  if ($('sort').value === 'old') rows.reverse();
  ordered = rows;
  const pages = Math.ceil(rows.length/size);
  $('range').textContent = !result.start ? '全部作品' :
    result.start === result.end ? result.start : result.start+' 至 '+result.end;
  $('found').textContent = rows.length.toLocaleString()+' 条';
  $('list').replaceChildren();
  if (!rows.length) {
    const p = document.createElement('p');
    p.className = 'empty';
    p.textContent = '没有符合条件的作品。试试扩大时间范围，或调整作品类型。';
    $('list').append(p);
  }
  for (const row of rows.slice(page*size, (page+1)*size)) {
    const el = $('entry').content.firstElementChild.cloneNode(true);
    const get = s=>el.querySelector(s);
    el.dataset.id = row.id;
    el.onclick = e => {if (!e.target.closest('button')) highlight(row.id);};
    if (row.id === selected) el.classList.add('active');
    get('use').setAttribute('href',row.note?'#note':'#play');
    get('small').textContent = row.note?'图文':'视频';
    get('.type').classList.toggle('note',row.note);
    get('strong').textContent = row.date.slice(0,10) || '无发布时间';
    get('.time').textContent = row.date.slice(11);
    get('.url').textContent = row.url;
    get('.copy').onclick = async () => {
      try {await navigator.clipboard.writeText(row.url); toast('链接已复制');}
      catch {prompt('请复制作品链接',row.url);}
    };
    get('.direct').onclick = async () => {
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
async function query(value) {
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
  page = 0;
  $('kind').value = 'all';
  if (!busy) selected = '';
  render();
  window.scrollTo(0,0);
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
$('quick').onclick = e => {if (e.target.tagName==='BUTTON') query(e.target.textContent);};
$('dates').onclick = () => $('calendarDialog').showModal();
$('cancelDates').onclick = () => $('calendarDialog').close();
$('choose').onsubmit = e => {
  e.preventDefault();
  $('calendarDialog').close();
  query($('from').value+' 至 '+$('to').value);
};
$('stop').onclick = () => call('cancel');
$('dismiss').onclick = () => $('status').hidden = true;
$('update').onclick = () => run('update');
$('kind').onchange = $('sort').onchange = () => {page=0;render();};
$('prev').onclick = () => {page--;render();window.scrollTo(0,0);};
$('next').onclick = () => {page++;render();window.scrollTo(0,0);};
init();
