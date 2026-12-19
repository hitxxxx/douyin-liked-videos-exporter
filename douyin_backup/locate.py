"""Find a real card in the user's Likes tab without toggling any like."""

import asyncio
from urllib.parse import urlsplit

HOME = "https://www.douyin.com/user/self"

# Only inspect rendered cards, not private page state. Recheck after centering
# because a virtual list can reuse the same DOM element for a different work.
SCAN = r"""
({target, mode}) => {
  const shown = el => el && el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden';
  const tabs = [...document.querySelectorAll('[role=tab]')];
  const tab = tabs.find(t => shown(t) && (t.textContent.trim().startsWith('喜欢') ||
      t.closest('[data-e2e="user-like-tab"]') || t.querySelector('[data-e2e="user-like-tab"]')));
  if (!tab || tab.getAttribute('aria-selected') === 'false') return {state:'inactive'};
  const linked = document.getElementById(tab.getAttribute('aria-controls') || '');
  const panels = [...document.querySelectorAll('[role=tabpanel]')].filter(shown);
  const likes = [...document.querySelectorAll('[data-e2e="user-like-list"]')].find(shown);
  const scope = likes || linked || (panels.length === 1 ? panels[0] : null);
  if (!shown(scope)) return {state:'inactive'};
  const identify = el => {
    if (el.closest('aside, nav, footer, [role=dialog]')) return '';
    if (el.matches('a[href]')) {
      let u;
      try { u = new URL(el.href); } catch { return ''; }
      if (u.hostname !== 'www.douyin.com' && u.hostname !== 'douyin.com') return '';
      const found = u.pathname.match(/^\/(?:video|note)\/([0-9]+)\/?$/);
      if (found) return found[1];
      if (u.searchParams.has('modal_id')) return u.searchParams.get('modal_id');
    }
    return el.getAttribute('data-aweme-id') || el.getAttribute('data-item-id') || '';
  };
  const cards = [...scope.querySelectorAll('a[href],[data-aweme-id],[data-item-id]')]
    .map(el=>[el,identify(el)]).filter(([el,id])=>/^[0-9]+$/.test(id) && shown(el));
  const match = cards.find(([,id]) => id === target);
  const rootFor = el => {
    for (let p=el?.parentElement; p && p!==document.body; p=p.parentElement) {
      if (p.scrollHeight>p.clientHeight+2 && /auto|scroll/.test(getComputedStyle(p).overflowY)) return p;
    }
    return document.scrollingElement;
  };
  if (match) {
    const anchor=match[0];
    const el=anchor.closest('li') || anchor;
    if (mode !== 'confirm') {
      el.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
      return {state:'candidate'};
    }
    const rect=el.getBoundingClientRect();
    const x=Math.max(0,rect.left)+(Math.min(rect.right,innerWidth)-Math.max(0,rect.left))/2;
    const y=Math.max(0,rect.top)+(Math.min(rect.bottom,innerHeight)-Math.max(0,rect.top))/2;
    const top=document.elementFromPoint(x,y);
    if (!rect.width || !rect.height || !top || !el.contains(top)) return {state:'covered'};
    const old=[el.style.outline, el.style.outlineOffset];
    el.style.outline='4px solid #ff315e'; el.style.outlineOffset='-4px';
    const until=Date.now()+18000;
    const timer=setInterval(()=>{
      if (identify(anchor)!==target || !el.contains(anchor) || !el.isConnected || Date.now()>until) {
        clearInterval(timer); [el.style.outline,el.style.outlineOffset]=old;
      }
    },250);
    return {state:'found'};
  }
  if (!cards.length) return {state:'loading'};
  const last=cards.at(-1);
  const scroller=rootFor(last?.[0] || scope);
  const pos=Math.round(scroller.scrollTop);
  if (mode==='scroll') {
    scroller.scrollBy({top:Math.max(200,scroller.clientHeight*0.85),behavior:'instant'});
  }
  return {state:'search', marker:[last?.[1] || '', cards.length, pos, scroller.scrollHeight].join(':')};
}
"""


async def find_card(page, target, report, *, limit=1800, delay=0.75, stalls=14):
    previous = None
    idle = 0
    inactive = 0
    steps = 0
    while steps < limit:
        url = urlsplit(page.url)
        if url.hostname != "www.douyin.com" or not url.path.startswith("/user/"):
            return "left"
        result = await page.evaluate(SCAN, {"target": target, "mode": "scroll"})
        if result["state"] in ("inactive", "loading"):
            inactive += 1
            if inactive >= 40:
                return "inactive"
            if inactive == 1:
                await report("等待喜欢列表加载，请确认登录并关闭遮挡网页的弹窗。")
            await asyncio.sleep(delay)
            continue
        elif result["state"] == "candidate":
            await asyncio.sleep(0.35)
            check = await page.evaluate(SCAN, {"target": target, "mode": "confirm"})
            if check["state"] in ("found", "covered"):
                return check["state"]
            if check["state"] != "search":
                return "inactive"
            steps += 1
        else:
            inactive = 0
            idle = idle + 1 if previous == result["marker"] else 0
            if idle >= stalls:
                return "stalled"
            previous = result["marker"]
            steps += 1
        if steps % 5 == 1:
            await report(f"正在喜欢列表中查找 · 已滚动 {steps} 次，可随时停止")
        await asyncio.sleep(delay)
    return "limit"


MESSAGES = {
    "found": "已定位，红框标出了目标作品。点击该卡片可在原列表中浏览。",
    "stalled": "列表已到底或加载停滞，没找到目标。请检查登录状态，也可直接打开作品。",
    "inactive": "未能确认「喜欢」标签处于选中状态，请关闭弹窗后重试。",
    "covered": "卡片被遮挡，未确认定位。请关闭抖音窗口中的弹窗后重试。",
    "left": "已离开抖音个人页，查找已停止。",
    "limit": "已达到单次滚动上限，未确认位置。可直接打开作品。",
}


class Navigator:
    def __init__(self, playwright, folder, channel):
        self.engine = playwright.chromium
        self.folder = folder
        self.channel = channel
        self.context = None
        self.page = None

    async def locate(self, target, report):
        if self.context is None:
            self.context = await self.engine.launch_persistent_context(
                str(self.folder.resolve()),
                channel=self.channel,
                headless=False,
                viewport={"width": 1366, "height": 850},
            )
            self.context.on("close", self.closed)
        if self.page is None or self.page.is_closed():
            self.page = next(
                (p for p in self.context.pages if p.url == "about:blank"), None
            )
            if self.page is None:
                self.page = await self.context.new_page()
        page = self.page
        await page.bring_to_front()
        if page.url.startswith(HOME):
            state = await page.evaluate(SCAN, {"target": target, "mode": "peek"})
            if state["state"] == "candidate":
                return await find_card(page, target, report)
        await report("正在打开个人页。请在抖音窗口登录并关闭弹窗，最多等待 3 分钟。")
        await page.goto(HOME, wait_until="domcontentloaded", timeout=45000)
        tab = page.get_by_role("tab", name="喜欢", exact=True).first
        await tab.click(timeout=180000)
        await page.wait_for_timeout(1300)
        return await find_card(page, target, report)

    def closed(self, *_):
        self.context = None
        self.page = None

    async def close(self):
        if self.context:
            await self.context.close()
