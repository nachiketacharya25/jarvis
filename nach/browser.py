"""Browser session: one Playwright Chromium per NACH process, isolated persistent profile, started on first use.

The model never sees selectors. A snapshot tags every visible interactive element with `data-nach-ref="eN"` and
returns a compact list; tools act on refs. The last snapshot is cached so tools can judge risk synchronously
("Buy now" button, password field) before anything is clicked or typed.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
from pathlib import Path
from typing import Any

log = logging.getLogger("nach.browser")

SNAPSHOT_JS = r"""
(max) => {
  const sel = 'a[href],button,input:not([type=hidden]),textarea,select,[role=button],[role=link],[role=tab],' +
              '[role=menuitem],[role=checkbox],[role=radio],[role=option],[role=searchbox],[role=textbox],' +
              '[contenteditable=""],[contenteditable=true],summary';
  document.querySelectorAll('[data-nach-ref]').forEach(e => e.removeAttribute('data-nach-ref'));
  const out = []; let n = 0;
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect(), st = getComputedStyle(el);
    if (r.width < 1 || r.height < 1 || st.visibility === 'hidden' || st.display === 'none' || el.disabled) continue;
    const ref = 'e' + (++n);
    el.setAttribute('data-nach-ref', ref);
    let label = el.getAttribute('aria-label') || '';
    if (!label && el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) label = l.innerText; }
    label = (label || el.innerText || el.value || el.getAttribute('placeholder') || el.getAttribute('title') ||
             el.getAttribute('alt') || el.getAttribute('name') || '').trim().replace(/\s+/g, ' ').slice(0, 80);
    out.push({ref, tag: el.tagName.toLowerCase(), role: el.getAttribute('role') || '', type: (el.getAttribute('type') || '').toLowerCase(),
              name: (el.getAttribute('name') || '').toLowerCase(), autocomplete: (el.getAttribute('autocomplete') || '').toLowerCase(),
              label, href: el.href ? String(el.href).slice(0, 200) : '', inview: r.top < innerHeight && r.bottom > 0});
    if (out.length >= max) break;
  }
  const text = (document.body ? document.body.innerText : '').replace(/\n{3,}/g, '\n\n');
  return {url: location.href, title: document.title, elements: out, text};
}
"""


class BrowserSession:
    def __init__(self, cfg: dict, home: Path, workspace: Path, bus=None):
        c = {"headless": False, "profile": str(home / "browser-profile"), "max_elements": 150,
             "viewport": [1280, 900], **cfg.get("browser", {})}
        self.cfg, self.workspace, self.bus = c, workspace, bus
        self._pw = self._ctx = self._page = None
        self._lock = asyncio.Lock()
        self.last: dict[str, Any] = {}                # last snapshot
        self.history: list[dict] = []                 # (action, url) trail for this session

    @property
    def started(self) -> bool:
        return self._ctx is not None

    async def page(self):
        async with self._lock:
            if self._page is None or self._page.is_closed():
                if self._ctx is None:
                    from playwright.async_api import async_playwright
                    self._pw = await async_playwright().start()
                    w, h = self.cfg["viewport"]
                    downloads = self.workspace / "downloads"
                    downloads.mkdir(parents=True, exist_ok=True)
                    self._ctx = await self._pw.chromium.launch_persistent_context(
                        self.cfg["profile"], headless=self.cfg["headless"], viewport={"width": w, "height": h},
                        accept_downloads=True, downloads_path=str(downloads))
                pages = [p for p in self._ctx.pages if not p.is_closed()]
                self._page = pages[0] if pages else await self._ctx.new_page()
            return self._page

    async def snapshot(self) -> dict:
        page = await self.page()
        snap = await page.evaluate(SNAPSHOT_JS, self.cfg["max_elements"])
        snap["refs"] = {e["ref"]: e for e in snap["elements"]}
        snap["hash"] = state_hash(snap)
        self.last = snap
        return snap

    def element(self, ref: str) -> dict | None:
        return self.last.get("refs", {}).get(ref)

    def record(self, action: str, detail: str = "") -> None:
        self.history.append({"action": action, "detail": detail[:200], "url": self.last.get("url", "")})
        del self.history[:-100]

    async def close(self) -> None:
        try:
            if self._ctx:
                await self._ctx.close()
            if self._pw:
                await self._pw.stop()
        except Exception as e:      # closing must never take a shutdown down
            log.warning("browser close: %s", e)
        self._pw = self._ctx = self._page = None


def state_hash(snap: dict) -> str:
    """What counts as 'the page changed': URL, visible text, and the set of interactive elements."""
    sig = snap["url"] + "\n" + snap["text"][:30000] + "\n" + "|".join(f"{e['tag']}:{e['label']}" for e in snap["elements"])
    return hashlib.sha1(sig.encode()).hexdigest()
