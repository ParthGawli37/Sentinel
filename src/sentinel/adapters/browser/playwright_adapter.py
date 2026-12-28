"""A single Playwright browser session, driven one action at a time.

Elements are given short IDs (``e1``, ``e2``...) by tagging the DOM with a
``data-sentinel-id`` attribute, so the model can say "click e4" instead of writing
selectors. IDs are refreshed after every action.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Protocol, cast
from urllib.parse import urlsplit

from playwright.sync_api import (
    Browser,
    BrowserContext,
    ConsoleMessage,
    Dialog,
    Download,
    Frame,
    Locator,
    Page,
    Playwright,
    Request,
    Response,
    sync_playwright,
)
from playwright.sync_api import Error as PlaywrightError
from pydantic import BaseModel, Field

from sentinel.adapters.browser.quiet_keys import no_ctrl_c
from sentinel.core.marks import NOTHING_MOVED
from sentinel.policy.risk import assess

# Icon fonts (Material Icons and the like) write an icon as a word: "expand_more". A person
# sees an arrow, so the word is no part of the button's name (ADR-061).
_ICONS_JS = r"""
  const isIcon = (n) => {
    const t = (n.textContent || '').trim();
    if (!/^[a-z0-9_]{2,40}$/.test(t)) return false;
    if (/(?:^|\s)(?:material-(?:icons|symbols)|mat-icon)/i.test(n.getAttribute('class') || '')) {
      return true;
    }
    const font = window.getComputedStyle(n).fontFamily.split(',')[0];
    return /\b(?:icons?|symbols)\b/i.test(font);
  };
  // What a person reads in `root`: no icon words, no hidden text, cells apart. With
  // `inView`, only what is on the screen now.
  const readable = (root, inView, skip) => {
    const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const known = new Map();
    let out = '', row = null, cell = null, seen = 0;
    for (let node = walk.nextNode(); node && seen < 20000; node = walk.nextNode(), seen++) {
      const p = node.parentElement, t = node.nodeValue.replace(/\s+/g, ' ');
      if (!p || !t.trim() || /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE|OPTION)$/.test(p.tagName)) continue;
      if (!known.has(p)) {
        known.set(p, !(skip && p.closest(skip)) && !isIcon(p) &&
                     p.checkVisibility({visibilityProperty: true}));
      }
      if (!known.get(p)) continue;
      if (inView) {
        const r = p.getBoundingClientRect();
        if (r.bottom <= 0 || r.top >= window.innerHeight) continue;
      }
      const c = p.closest('td, th, [role=cell], [role=gridcell], [role=columnheader]');
      const w = p.closest('tr, [role=row]');
      if (w !== row) out += '\n';
      else if (c !== cell) out += ' | ';
      else if (out && window.getComputedStyle(p).display !== 'inline') out += ' ';
      row = w; cell = c;
      out += t;
    }
    return out.split('\n').map(l => l.replace(/\s+/g, ' ').trim()).filter(l => l).join('\n');
  };
  // The words of one element; its plain text when it has no icon in it.
  const wordsOf = (el) => {
    const icons = [el, ...el.querySelectorAll('*')].slice(0, 60).some(isIcon);
    return icons ? readable(el, false, '') : (el.innerText || '');
  };
"""

# The part of the page that is not menu, top bar or footer: what the page is about.
_MENU = "nav, aside, header, footer, [role=navigation], [role=banner], [role=menubar]"

_MAIN_TEXT_JS = (
    "(args) => {"
    + _ICONS_JS
    + """
  if (!document.body) return '';
  const main = document.querySelector('main, [role=main]');
  const root = main && (main.innerText || '').trim() ? main : document.body;
  const skip = root === document.body ? args.menu : '';
  let text = readable(root, args.inView, skip);
  // Messages and dialogs are often drawn outside the main part: they come first.
  const extra = [];
  for (const el of document.querySelectorAll('[role=alert], [role=status], [role=dialog],' +
      ' [role=alertdialog], dialog[open], [class*=toast], [class*=snackbar]')) {
    if (root === main && !main.contains(el)) {
      const t = readable(el, false, '');
      if (t && !extra.some(x => x.includes(t))) extra.push(t);
    }
  }
  if (extra.length) text = extra.join('\\n') + '\\n' + text;
  return text.slice(0, 60000);
}"""
)

# Scroll the part a person would scroll: an open dialog, else the page or the large panel
# its content is in, never the side menu. Says how far it moved and how much is left.
_SCROLL_JS = """(args) => {
  const page = document.scrollingElement || document.documentElement;
  const can = (e) => {
    if (e.scrollHeight <= e.clientHeight + 4) return false;
    return e === page || /auto|scroll|overlay/.test(window.getComputedStyle(e).overflowY);
  };
  const area = (e) => {
    if (e === page) return window.innerWidth * window.innerHeight;
    const r = e.getBoundingClientRect();
    const w = Math.min(r.right, window.innerWidth) - Math.max(r.left, 0);
    const h = Math.min(r.bottom, window.innerHeight) - Math.max(r.top, 0);
    return w > 0 && h > 0 ? w * h : 0;
  };
  const all = [page, ...document.querySelectorAll('body *')].filter(can)
    .filter(e => e === page || !e.closest(args.menu));
  const popup = Array.from(document.querySelectorAll('[role=dialog], [aria-modal=true],' +
    ' dialog[open], [role=listbox]')).filter(p => p.getBoundingClientRect().height > 0).pop();
  const inside = popup
    ? all.filter(e => popup.contains(e) || (e !== page && e.contains(popup))) : [];
  // Whatever still has room in that direction comes first: a page can hold a panel.
  const room = (e) => args.dy > 0 ? e.scrollHeight - e.clientHeight - e.scrollTop : e.scrollTop;
  const pick = (inside.length ? inside : all).sort((a, b) =>
    (room(b) > 2) - (room(a) > 2) || area(b) - area(a))[0];
  if (!pick) return {moved: 0, left: 0};
  const before = pick.scrollTop;
  pick.scrollBy({top: args.dy, behavior: 'instant'});
  return {moved: Math.round(pick.scrollTop - before), left: Math.round(Math.max(0, room(pick)))};
}"""

_TAG_ELEMENTS_JS = r"""(args) => {
//ICONS
  const start = args.start, limit = args.limit, menu = args.menu;
  const sel = 'a[href], button, input, select, textarea, summary, [role=button], [role=link],' +
              ' [role=tab], [role=slider], [role=option], [role=menuitem],' +
              ' [role=menuitemcheckbox], [role=menuitemradio], [role=combobox],' +
              ' [role=checkbox], [role=radio], [role=switch], [role=treeitem], [cmdk-item],' +
              ' [onclick], [ondblclick], [draggable=true], [contenteditable=true],' +
              ' .ui-slider-handle, mat-option, .mat-mdc-option, .ng-option,' +
              ' .select2-results__option, [class*=__option], .ant-select-item-option,' +
              ' .dropdown-item, .MuiMenuItem-root, .MuiListItemButton-root, .v-list-item,' +
              ' .p-dropdown-item, .el-select-dropdown__item';
  // Open popups (dropdowns, menus, dialogs) are often drawn in a "portal" at the end of
  // the page while the rest is hidden: list what is in them first.
  const popupSel = '[data-radix-popper-content-wrapper], [role=listbox], [role=menu],' +
                   ' [role=dialog], [role=alertdialog], [aria-modal=true], dialog[open],' +
                   ' [cmdk-root], .dropdown-menu.show, .modal.show, .modal.in,' +
                   ' .cdk-overlay-pane, .MuiPopover-root, .MuiDialog-root, .MuiMenu-root,' +
                   ' .ant-select-dropdown, .ant-dropdown, .ant-modal-wrap, .swal2-popup,' +
                   ' .select2-dropdown, .ng-dropdown-panel, [class*=-menu-list],' +
                   ' .v-overlay--active, .p-dialog, .p-overlay, .el-popper,' +
                   ' .oxd-dialog-container-default';
  for (const old of document.querySelectorAll('[data-sentinel-id]')) {
    old.removeAttribute('data-sentinel-id');
  }
  const out = [];
  const unnamed = {};
  let n = start;
  const seen = new Set();
  const vw = window.innerWidth, vh = window.innerHeight;
  const box = (el) => el.getBoundingClientRect();
  const shown = (el, inPopup) => {
    const r = box(el);
    const style = window.getComputedStyle(el);
    if (r.width === 0 || r.height === 0 || style.visibility === 'hidden') return false;
    // closed menus and drawers: hidden from assistive tech, inert, or off to the side.
    // An open popup is trusted: some apps mark their own dialog aria-hidden.
    if (!inPopup && el.closest('[aria-hidden="true"], [inert]')) return false;
    return !(r.right <= 0 || r.left >= document.documentElement.scrollWidth);
  };
  const pointer = (el) => {
    const c = window.getComputedStyle(el).cursor;
    return c === 'pointer';
  };
  // Elements a person can click although nothing in the markup says so: the app listens
  // for clicks in script and shows a hand cursor. Only the outermost one of a run of such
  // elements (the row, not the text inside it), and not inside a real control.
  const looksClickable = (el) => {
    if (!pointer(el) || el.matches('html, body, label') || el.closest(sel)) return false;
    if (el.parentElement && pointer(el.parentElement)) return false;
    if (el.querySelector(sel)) return false;
    return (el.innerText || el.getAttribute('aria-label') || el.title || '').trim() !== '';
  };
  // Icon-only controls: name them by their icon (fa-trash -> "trash icon") or picture.
  const iconName = (el) => {
    const nodes = [el, ...Array.from(el.querySelectorAll('*')).slice(0, 8)];
    for (const k of nodes) {
      const t = k.getAttribute('aria-label') || k.getAttribute('title') || k.getAttribute('alt');
      if (t && t.trim()) return t.trim();
      if (k.tagName.toLowerCase() === 'title' && k.textContent.trim()) return k.textContent.trim();
    }
    for (const k of nodes) {
      if (isIcon(k)) return k.textContent.trim().replace(/_/g, ' ') + ' icon';
    }
    for (const k of nodes) {
      const cls = k.getAttribute('class') || '';
      const m = cls.match(
        /(?:^|\s)(?:fa[srlbd]?|uil|uit|bi|mdi|ti|ri|icon|glyphicon|lucide)-([a-z][a-z0-9-]*)/i);
      if (m && !/^(solid|regular|light|brands|lg|xs|sm|fw|button|btn)$/i.test(m[1])) {
        return m[1].replace(/-/g, ' ') + ' icon';
      }
      const src = k.tagName === 'IMG' ? (k.getAttribute('src') || '') : '';
      if (src) return src.split('/').pop().split('?')[0].replace(/\.[a-z0-9]+$/i, '') + ' image';
    }
    return '';
  };
  // Words around an icon-only control ("multiply icon" next to the tag "node").
  const nearText = (el) => {
    let up = el.parentElement;
    for (let i = 0; up && i < 3; i++, up = up.parentElement) {
      const t = wordsOf(up).trim().replace(/\s+/g, ' ');
      if (t) return t.slice(0, 40);
    }
    return '';
  };
  // Form libraries often put the field's label beside it instead of using <label for>:
  // the nearest label-like element before it in the same small group ("Username").
  const fieldLabel = (el) => {
    let up = el.parentElement;
    for (let i = 0; up && i < 3; i++, up = up.parentElement) {
      const labs = Array.from(up.querySelectorAll('label, [class*=label]'))
        .filter(l => !l.contains(el) && (l.compareDocumentPosition(el) & 4) &&
                     (l.innerText || '').trim());
      if (labs.length) {
        return labs[labs.length - 1].innerText.trim().replace(/\s+/g, ' ').slice(0, 40);
      }
      if (up.querySelectorAll('input, select, textarea').length > 1) break;
    }
    return '';
  };
  // Checkboxes, radios and file inputs that are hidden behind a styled <label> (star
  // ratings, toggle switches, "Choose file" buttons): the label is what a person clicks.
  const standIn = (el, root, popup) => {
    if (el.tagName !== 'INPUT' || !/^(checkbox|radio|file)$/i.test(el.type)) return null;
    const lab = (el.id && root.querySelector('label[for="' + CSS.escape(el.id) + '"]')) ||
                el.closest('label');
    return lab && shown(lab, popup) ? lab : null;
  };
  // Locators (ADR-030): how to find the element again in a later run.
  const cssPath = (e) => {
    const parts = [];
    let c = e;
    for (let i = 0; i < 6 && c && c.nodeType === 1 && c !== document.body; i++) {
      if (c.id && !/\d{3,}/.test(c.id)) { parts.unshift('#' + CSS.escape(c.id)); break; }
      let s = c.tagName.toLowerCase();
      const p = c.parentElement;
      if (p) {
        const same = Array.from(p.children).filter(x => x.tagName === c.tagName);
        if (same.length > 1) s += ':nth-of-type(' + (same.indexOf(c) + 1) + ')';
      }
      parts.unshift(s);
      c = p;
    }
    return parts.join(' > ');
  };
  const xPath = (e) => {
    const parts = [];
    let c = e;
    while (c && c.nodeType === 1) {
      let i = 1;
      for (let s = c.previousElementSibling; s; s = s.previousElementSibling) {
        if (s.tagName === c.tagName) i++;
      }
      parts.unshift(c.tagName.toLowerCase() + '[' + i + ']');
      c = c.parentElement;
    }
    return '/' + parts.join('/');
  };
  const add = (el, root, shadow, popup) => {
    if (n - start >= limit || seen.has(el)) return;
    seen.add(el);
    let target = el;
    if (!shown(el, popup)) {
      target = standIn(el, root, popup);
      if (target === null || seen.has(target)) return;
      seen.add(target);
    }
    n += 1;
    const id = 'e' + n;
    target.setAttribute('data-sentinel-id', id);
    const tag = el.tagName;
    const forLabel = el.id
      ? root.querySelector('label[for="' + CSS.escape(el.id) + '"]') : null;
    const ownText = (tag === 'SELECT' || tag === 'TEXTAREA') ? '' : wordsOf(el);
    const isChoice = tag === 'INPUT' && /^(checkbox|radio)$/i.test(el.type);
    const fieldName = fieldLabel(el);
    let label = [
      el.getAttribute('aria-label'), forLabel && forLabel.innerText,
      tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' ? fieldName : '', ownText,
      el.getAttribute('placeholder'),
      isChoice || /^password$/i.test(el.type) ? el.id : el.value, el.getAttribute('name'),
      el.getAttribute('title'), el.id
    ].map(v => (v || '').trim().replace(/\s+/g, ' ')).find(v => v) || '';
    // A custom dropdown showing its value ("-- Select --") under a field label.
    if (fieldName && ownText.trim() && !label.includes(fieldName) &&
        !el.matches('a, button, [role=button], [role=option], [role=menuitem]')) {
      label = fieldName + ': ' + label;
    }
    if (!label) {
      const icon = iconName(target);
      const near = icon ? nearText(target) : '';
      label = icon && near && near !== icon ? icon + " (next to '" + near + "')" : icon;
    }
    if (!label) {
      // Nothing to read at all (a bare SVG): its class and its place, "icon button 2".
      const cls = (target.getAttribute('class') || '').trim().split(/\s+/)[0] || '';
      if (cls) {
        const base = cls.replace(/[-_]+/g, ' ');
        unnamed[base] = (unnamed[base] || 0) + 1;
        label = base + ' ' + unnamed[base];
      }
    }
    const options = el.tagName === 'SELECT'
      ? Array.from(el.options).slice(0, 15).map(o => o.label || o.value) : [];
    out.push({
      id, tag: el.tagName.toLowerCase(),
      type: el.getAttribute('type') || el.getAttribute('role') ||
            (el.matches(sel) ? '' : 'clickable'),
      label: label.slice(0, 80), href: el.getAttribute('href') || '',
      hint: (el.id || el.getAttribute('data-test') || el.getAttribute('data-testid') || '')
        .slice(0, 60),
      options, shadow, popup, stand_in: target !== el, menu: !!el.closest(menu),
      disabled: !!(el.disabled || el.getAttribute('aria-disabled') === 'true' ||
                   (el.hasAttribute('data-disabled') &&
                    el.getAttribute('data-disabled') !== 'false')),
      loc: {
        testid: el.getAttribute('data-testid') || el.getAttribute('data-test') ||
                el.getAttribute('data-qa') || el.getAttribute('data-cy') || '',
        id: el.id || '', name: el.getAttribute('name') || '',
        role: (el.getAttribute('role') || el.tagName.toLowerCase()) + ':' + label.slice(0, 80),
        text: ownText.trim().replace(/\s+/g, ' ').slice(0, 60),
        css: shadow ? '' : cssPath(target), xpath: shadow ? '' : xPath(target)
      }
    });
  };
  // One pass over the page: script-only clickables, and floating panels (fixed or
  // absolute, stacked above the page) that are not the site's own top bar or side menu.
  const all = Array.from(document.body ? document.body.querySelectorAll('*') : []).slice(0, 5000);
  const clickables = [];
  const floating = [];
  let backdrop = null;
  for (const el of all) {
    if (looksClickable(el)) clickables.push(el);
    const st = window.getComputedStyle(el);
    if (st.position !== 'fixed' && st.position !== 'absolute') continue;
    const z = parseInt(st.zIndex, 10);
    if (!(z >= 10) || st.display === 'none' || st.visibility === 'hidden') continue;
    const r = box(el);
    if (r.width === 0 || r.height === 0) continue;
    const covers = r.width >= vw * 0.9 && r.height >= vh * 0.9;
    if (covers && (backdrop === null || z >= backdrop.z)) backdrop = {el, z};
    floating.push({el, z, r, covers});
  }
  // The site's own top bar, bottom bar or side menu, also when it spans only the part
  // of the window beside the side menu.
  const isBar = (r) => (r.width >= vw * 0.5 && r.height < vh * 0.25 &&
                        (r.top <= 2 || r.bottom >= vh - 2)) ||
                       (r.height >= vh * 0.9 && r.width < vw * 0.35 &&
                        (r.left <= 1 || r.right >= vw - 1));
  const layers = Array.from(document.querySelectorAll(popupSel));
  // A panel holds a choice (two or more things to click); a lone floating button (a chat
  // bubble, "back to top") is not a popup.
  const choices = (el) => el.querySelectorAll(sel).length +
                          clickables.filter(c => el.contains(c)).length;
  for (const f of floating) {
    if (choices(f.el) < 2) continue;
    // A real popup hides the rest of the page from assistive tech: a bar it hid is not one.
    if (f.el.closest('[aria-hidden="true"], [inert]')) continue;
    if (backdrop ? f.z >= backdrop.z : !isBar(f.r) && !f.covers) layers.push(f.el);
  }
  layers.sort((a, b) => {
    const za = parseInt(window.getComputedStyle(a).zIndex, 10) || 0;
    const zb = parseInt(window.getComputedStyle(b).zIndex, 10) || 0;
    return zb - za;
  });
  const inLayer = (el) => layers.some(l => l.contains(el));
  for (const layer of layers) {
    if (!shown(layer, true) && !layer.querySelector(sel)) continue;
    const items = Array.from(layer.querySelectorAll(sel)).concat(
      clickables.filter(c => layer.contains(c)));
    items.sort((a, b) => (a.compareDocumentPosition(b) & 2 ? 1 : -1));
    for (const el of items) add(el, document, false, true);
  }
  const byPlace = (a, b) => (a.compareDocumentPosition(b) & 2 ? 1 : -1);
  const visit = (root, shadow) => {
    const items = Array.from(root.querySelectorAll(sel));
    if (root === document) items.push(...clickables);
    items.sort(byPlace);
    // A menu longer than the list may hold must not push the page's own buttons out.
    if (items.length > limit) {
      items.sort((a, b) => !!a.closest(menu) - !!b.closest(menu));
    }
    for (const el of items) add(el, root, shadow, root === document && inLayer(el));
    for (const host of root.querySelectorAll('*')) {
      if (host.shadowRoot) visit(host.shadowRoot, true);
    }
  };
  visit(document, false);
  return out;
}
""".replace("//ICONS", _ICONS_JS)


class Element(BaseModel):
    id: str
    tag: str
    type: str = ""
    label: str = ""
    href: str = ""
    options: list[str] = Field(default_factory=list[str])
    shadow: bool = False
    popup: bool = False  # inside an open dropdown, menu or dialog
    hint: str = ""  # the element's id or test id, to tell same-label elements apart
    frame: str = ""  # the embedded frame (iframe) it is in, by its title; "" for the page
    stand_in: bool = False  # a hidden input, reached through the label drawn for it
    loc: dict[str, str] = Field(default_factory=dict[str, str])  # locators (ADR-030)
    menu: bool = False  # in the site's own menu, top bar or footer
    disabled: bool = False  # greyed out: disabled, aria-disabled or data-disabled

    def describe(self) -> str:
        kind = f"{self.tag}[{self.type}]" if self.type else self.tag
        extra = f" -> {self.href}" if self.href else ""
        if self.options:
            extra += " options: " + ", ".join(repr(o) for o in self.options)
        if self.hint and self.hint.lower() != self.label.lower():
            extra += f" #{self.hint}"
        if self.shadow:
            extra += " (in shadow DOM)"
        if self.stand_in:
            extra += " (click its label)" if self.type != "file" else " (file picker)"
        if self.frame:
            extra += f" (in frame '{self.frame}')"
        if self.popup:
            extra += " (in open popup)"
        if self.disabled:
            extra += " (disabled: cannot be used now)"
        return f"{self.id}: {kind} '{self.label}'{extra}"


# What an element says about itself right now (ADR-024): its words, link, ids, classes,
# and those of its icons, plus the text of the dialog it sits in.
_ELEMENT_WORDS_JS = (
    "(el) => {"
    + _ICONS_JS
    + """
  const attrs = ['aria-label', 'title', 'value', 'name', 'id', 'href', 'class',
                 'data-test', 'data-testid', 'data-action', 'data-original-title'];
  const words = [wordsOf(el).slice(0, 200), (el.innerText || '').slice(0, 200)];
  const nodes = [el, ...Array.from(el.querySelectorAll('*')).slice(0, 10)];
  for (const n of nodes) {
    for (const a of attrs) {
      const v = n.getAttribute(a);
      if (v) words.push(String(v).slice(0, 200));
    }
    if (n.tagName && n.tagName.toLowerCase() === 'title') words.push(n.textContent || '');
  }
  const box = el.closest('[role=dialog], [role=alertdialog], dialog, .modal, .swal2-popup,' +
                         ' .oxd-dialog-container-default, .ant-modal, .MuiDialog-root');
  return {words, dialog: box ? (box.innerText || '').slice(0, 400) : ''};
}
"""
)


MAX_ELEMENTS = 150  # listed per page, frames included

_SET_RANGE_JS = """(el, value) => {
  const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
  set.call(el, value);
  el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true}));
  return el.value;
}"""


# Counts window.open calls, so a click that opens a window can wait for it to appear.
_COUNT_OPENS_JS = """(() => {
  const open = window.open;
  window.open = function (...args) {
    window.__sentinelOpens = (window.__sentinelOpens || 0) + 1;
    return open.apply(this, args);
  };
})();"""


# Why a click did not go through (ADR-035): disabled, hidden, covered, or the page not
# taking clicks there; and whether a person clicking at its place would hit it.
_WHY_BLOCKED_JS = r"""(el) => {
  const disabled = !!(el.disabled || el.getAttribute('aria-disabled') === 'true' ||
    (el.hasAttribute('data-disabled') && el.getAttribute('data-disabled') !== 'false') ||
    el.closest('fieldset[disabled], [aria-disabled="true"]'));
  const r = el.getBoundingClientRect();
  const st = window.getComputedStyle(el);
  const hidden = r.width === 0 || r.height === 0 || st.visibility === 'hidden' ||
                 parseFloat(st.opacity) === 0;
  const x = r.left + r.width / 2, y = r.top + r.height / 2;
  const inView = x >= 0 && y >= 0 && x <= window.innerWidth && y <= window.innerHeight;
  const top = inView ? document.elementFromPoint(x, y) : null;
  const hits = !!top && (top === el || el.contains(top));
  let cover = '';
  if (top && !hits) {
    const t = (top.innerText || top.getAttribute('aria-label') || '').trim().slice(0, 40);
    cover = top.tagName.toLowerCase() + (t ? " '" + t.replace(/\s+/g, ' ') + "'" : '');
  }
  const noPointer = st.pointerEvents === 'none';
  return {disabled, hidden, inView, hits, cover, noPointer, x, y};
}"""

# What is in the open popups now: things to click (not counting search boxes), whether
# one has a search box, and whether it says it is loading. null when none is open.
_POPUP_ITEMS_JS = r"""() => {
  const layers = document.querySelectorAll('[data-radix-popper-content-wrapper], [role=listbox],' +
    ' [role=menu], [role=dialog], [cmdk-root], .cdk-overlay-pane, .MuiPopover-root,' +
    ' .ant-select-dropdown, .select2-dropdown, .ng-dropdown-panel, .el-popper');
  if (!layers.length) return null;
  let n = 0, search = false, loading = false;
  for (const l of layers) {
    n += l.querySelectorAll('a[href], button, [role=option], [role=menuitem], [cmdk-item],' +
                            ' li, [role=button]').length;
    search = search || !!l.querySelector('input:not([type=hidden])');
    loading = loading || !!l.querySelector('[aria-busy=true], .animate-spin, [class*=skeleton],' +
                                           ' [class*=spinner], [class*=loading]') ||
              /\bloading\b/i.test((l.innerText || '').slice(0, 200));
  }
  return {n, search, loading};
}"""

_FOCUS_POPUP_SEARCH_JS = """() => {
  const a = document.activeElement;
  if (a && /^(INPUT|TEXTAREA)$/.test(a.tagName)) return;
  const layers = document.querySelectorAll('[data-radix-popper-content-wrapper], [role=listbox],' +
    ' [role=dialog], [cmdk-root], [role=menu], .cdk-overlay-pane, .MuiPopover-root,' +
    ' .ant-select-dropdown, .select2-dropdown, .ng-dropdown-panel, .el-popper');
  for (const l of layers) {
    const box = l.querySelector('input:not([type=hidden]):not([disabled]), [cmdk-input]');
    if (box) { box.focus(); return; }
  }
}"""

_MARK_PARENT_MENUS_JS = """(el) => {
  for (const old of document.querySelectorAll('[data-sentinel-hover]')) {
    old.removeAttribute('data-sentinel-hover');
  }
  const chain = [];
  for (let up = el.parentElement; up && up !== document.body; up = up.parentElement) {
    if (up.matches('li, [role=menuitem], [aria-haspopup], .dropdown, .dropdown-submenu')) {
      chain.push(up);
    }
  }
  chain.reverse().forEach((a, i) => a.setAttribute('data-sentinel-hover', String(i)));
  return chain.length;
}"""

# Text inside open shadow roots, which the page's own text leaves out.
_SHADOW_TEXT_JS = """() => {
  const out = [];
  const walk = (root) => {
    for (const host of root.querySelectorAll('*')) {
      if (!host.shadowRoot) continue;
      const t = Array.from(host.shadowRoot.childNodes)
        .filter(n => n.nodeName !== 'STYLE' && n.nodeName !== 'SCRIPT')
        .map(n => (n.innerText !== undefined ? n.innerText : n.textContent) || '')
        .join(' ').trim();
      if (t) out.push(t);
      walk(host.shadowRoot);
    }
  };
  walk(document);
  return out.join(' | ').slice(0, 1500);
}"""


def _opens(page: Page) -> int:
    if page.is_closed():
        return 0
    try:
        return int(page.evaluate("() => window.__sentinelOpens || 0"))
    except PlaywrightError:
        return 0


def _size(n: int) -> str:
    return (
        f"{n} bytes"
        if n < 1024
        else f"{n / 1024:.1f} KB"
        if n < 1024**2
        else f"{n / 1024**2:.1f} MB"
    )


def _covered_by(error: str) -> str:
    """What Playwright says lies over the element ("<div class="backdrop"> intercepts
    pointer events"), or "" when nothing does."""
    found = re.search(r"(<[^>]{1,120}>)[^<]{0,40}intercepts pointer events", error)
    return found.group(1) if found else ""


class StalePageError(Exception):
    """The agent acted on element IDs from a page that is no longer showing."""


class UnknownElementError(Exception):
    """The agent named an element ID that is not on the current page."""


class ClickBlockedError(Exception):
    """A click could not reach its element (an open popup covers the page, or it is
    disabled)."""


class PageLoadError(Exception):
    """An address did not load (an HTTP error with no page, or a network error)."""


# Analytics, ads, tag and monitoring hosts: a failure there (often an ad blocker or a
# test network) says nothing about the app under test.
NOISE_HOSTS = (
    "google-analytics.com",
    "googletagmanager.com",
    "googleadservices.com",
    "googlesyndication.com",
    "doubleclick.net",
    "connect.facebook.net",
    "hotjar.com",
    "hotjar.io",
    "clarity.ms",
    "segment.com",
    "segment.io",
    "mixpanel.com",
    "amplitude.com",
    "nr-data.net",
    "browser-intake-datadoghq.com",
    "sentry.io",
    "fullstory.com",
    "intercom.io",
)
# Requests the page cannot work without; a 5xx or a network failure on these is a
# problem. Images, fonts and styles are only reported.
VITAL_TYPES = ("document", "script", "xhr", "fetch")


def is_noise(url: str) -> bool:
    """Requests whose failure says nothing about the app (browsers ask for these, or they
    go to analytics, ads or monitoring services)."""
    path = url.split("?", 1)[0].lower()
    if path.endswith("/favicon.ico") or path.endswith("/apple-touch-icon.png"):
        return True
    host = urlsplit(url).hostname or ""
    return any(host == h or host.endswith("." + h) for h in NOISE_HOSTS)


def breaks_page(url: str, resource_type: str, status: int | None, failure: str = "") -> bool:
    """True when a failed request means the app itself is broken (ADR-022).

    Network failures and 5xx answers on documents, scripts and API calls count. A 4xx on
    an API call does not: negative tests expect 400/401/422 answers, so those are shown
    to the model but do not fail the step. Requests the browser itself abandons
    (``net::ERR_ABORTED``, e.g. when a new page opens) and noise hosts never count.
    """
    if is_noise(url) or resource_type not in VITAL_TYPES:
        return False
    if failure:
        return "ERR_ABORTED" not in failure
    return status is not None and status >= 500


def is_browser_notice(text: str) -> bool:
    """Console errors the browser itself writes about page policy, not app failures."""
    return text.startswith(("Permissions policy violation", "[Violation]", "[Deprecation]"))


class PageState(BaseModel):
    url: str
    title: str
    status: int | None = None
    text: str = ""
    main: str = ""  # what the page is about, as a person reads it: no menu, cells apart
    in_view: str = ""  # after a scroll: what is on the screen now
    elements: list[Element] = Field(default_factory=list[Element])
    console_errors: list[str] = Field(default_factory=list[str])
    failed_requests: list[str] = Field(default_factory=list[str])
    broken_requests: list[str] = Field(default_factory=list[str])  # breaks_page() ones
    api_calls: list[str] = Field(default_factory=list[str])  # the page's fetch/XHR calls
    dialogs: list[str] = Field(default_factory=list[str])
    windows: list[str] = Field(default_factory=list[str])  # every open window, this one marked
    downloads: list[str] = Field(default_factory=list[str])  # files the page downloaded
    action: str = ""

    def element(self, element_id: str) -> Element | None:
        return next((e for e in self.elements if e.id == element_id), None)

    def _not_chosen(self) -> str:
        """The picker in the top bar or menu that still says "Select company", when the
        server refused a request (400, 404 ...)."""
        problems = " ".join([*self.failed_requests, *self.console_errors, *self.api_calls])
        if not re.search(r"\b(?:400|403|404|409|422)\b", problems):
            return ""
        return next(
            (
                e.label for e in self.elements
                if e.menu and e.tag != "a"
                and re.search(r"\b(?:select|choose|pick)\s+(?:an?\s+|the\s+|your\s+)?[a-z]{3,}",
                              e.label, re.I)
            ),
            "",
        )  # fmt: skip

    def summary(self, max_text: int = 2500) -> str:
        """What the model reads. The page's own text comes before the list of elements, and
        the site's menu comes last: a long menu must never push the content out."""
        lines: list[str] = []
        if self.action:
            lines.append(f"Done: {self.action}")
        lines += [f"Now on page: '{self.title}' at {self.url}"]
        if self.status is not None:
            lines.append(f"HTTP status: {self.status}")
        if self.console_errors:
            lines.append("Console errors: " + " | ".join(self.console_errors[:5]))
        if self.failed_requests:
            lines.append("Failed requests: " + " | ".join(self.failed_requests[:5]))
        if picker := self._not_chosen():
            lines.append(
                f"Note: the server refused a request, and nothing is chosen yet in '{picker}'. "
                "Choose one there first and try again. It is no bug unless it also happens with "
                "one chosen."
            )
        if self.api_calls:
            lines.append(
                "API calls the page made (the network log; this is what DevTools would "
                "show): " + " | ".join(self.api_calls[-8:])
            )
        if self.dialogs:
            lines.append("Dialogs shown: " + " | ".join(self.dialogs[:5]))
        if self.downloads:
            lines.append("Files downloaded: " + " | ".join(self.downloads[:5]))
        if len(self.windows) > 1:
            lines.append(
                "Open browser windows (browser_windows switches or closes them): "
                + " | ".join(self.windows)
            )
        if any(e.popup for e in self.elements):
            lines.append(
                "A dropdown, menu or dialog is open: its items are listed first, marked "
                "'(in open popup)'. Click one of them to choose it, type into its search box "
                "if it has one, or close it (its Close or Cancel button, or Escape). The page "
                "behind it may not take clicks while it is open."
            )
        if self.in_view:
            lines += ["On screen now, after scrolling:", self.in_view[:max_text]]
        else:
            text = self.main or self.text
            lines += ["Visible text:", text[:max_text]]
            if len(text) > max_text:
                lines.append(
                    f"[{len(text) - max_text} more characters further down: scroll to read them]"
                )
        lines.append("Interactive elements (IDs are valid for this page only):")
        own = [e for e in self.elements if e.popup or not e.menu]
        menu = [e for e in self.elements if not (e.popup or not e.menu)]
        lines.extend(f"  {e.describe()}" for e in own)
        if menu:
            lines.append("The site's menu and top bar:")
            lines.extend(f"  {e.describe()}" for e in menu)
        if not self.elements:
            lines.append("  (none)")
        return "\n".join(lines)


def default_channel() -> str:
    """Microsoft Edge is always present on Windows; elsewhere use bundled Chromium."""
    return "msedge" if sys.platform == "win32" else "chromium"


def _closed_by_click(exc: Exception) -> bool:
    """The click was carried out and the window closed because of it."""
    text = str(exc)
    return "has been closed" in text and "performing click action" in text


def _navigating(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "context was destroyed" in msg or "navigat" in msg or "target closed" in msg


# Visible error or status messages a form shows after a submit.
_MESSAGE_JS = """() => [...document.querySelectorAll(
  '[role=alert], [aria-live], .error, .alert, .toast, [class*=error], [class*=Error],'
  + ' [class*=invalid], [class*=snackbar], mat-error')]
  .filter(e => e.offsetParent !== null && e.innerText.trim()).map(e => e.innerText.trim())
  .join(' | ').slice(0, 300)"""


class CookieJar(Protocol):
    """Keeps the site's session cookies between runs (the OS keyring in the app)."""

    def load(self) -> list[dict[str, Any]]: ...
    def save(self, cookies: list[dict[str, Any]]) -> None: ...


class BrowserSession:
    """Lazily starts one browser and page; must be used from a single thread.

    With a ``cookies`` jar the site's cookies are put back when the browser starts and
    saved when it closes, so a login lasts from one run to the next."""

    def __init__(
        self,
        *,
        channel: str | None = None,
        headless: bool = True,
        cookies: CookieJar | None = None,
        downloads: Path | None = None,
    ) -> None:
        self.channel = channel or default_channel()
        self._downloads_dir = downloads
        self._downloads: list[str] = []
        self._saving = 0  # downloads that have started and are not on disk yet
        self.headless = headless
        self._cookies = cookies
        self._context: BrowserContext | None = None
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self._page: Page | None = None
        self._console: list[str] = []
        self._failed: list[str] = []
        self._broken: list[str] = []
        self._api: list[str] = []
        self._dialogs: list[str] = []
        self.dialog_action = "accept"
        self.risky_allowed = False  # set while a click allowed as risky runs (ADR-024)
        self.prompt_text = ""
        self._last: PageState | None = None
        self.reopened = False  # set when a closed window had to be opened again
        self._frames: dict[str, Frame] = {}  # element ID -> the iframe it is in
        self._frame_names: dict[str, Frame] = {}  # visible iframes by title
        self._watched: list[Page] = []  # windows whose events Sentinel listens to
        self._opened: list[Page] = []  # windows the site opened since the last look
        self._behind: list[Page] = []  # windows left for a newer one, to go back to
        self._window_note = ""
        self._acting: tuple[str, str, str] | None = None  # the element being acted on
        # Browser confirms ("Delete all history?") that came up when an element was clicked
        # and were dismissed as risky: the next click on it is judged by them (ADR-028).
        self._confirms: dict[tuple[str, str, str], str] = {}

    def element_words(self, element_id: str) -> tuple[list[str], str]:
        """What the element says right now, read from the live page: its words, link,
        ids and classes (and its icons'), and the text of the dialog it is in. Empty when
        it cannot be read (the click then reports the problem itself)."""
        if self._page is None or self._page.is_closed():
            return [], ""
        try:
            loc = self._locator(self._page, element_id)
            if loc.count() == 0:
                return [], ""
            raw: Any = loc.evaluate(_ELEMENT_WORDS_JS, timeout=2_000)
        except PlaywrightError:
            return [], ""
        return [str(w) for w in raw.get("words", [])], str(raw.get("dialog", ""))

    def confirm_text(self, element_id: str) -> str:
        """The risky browser confirm this element brought up last time it was clicked
        (dismissed then), or ""."""
        el = self._last.element(element_id) if self._last is not None else None
        return self._confirms.get(self._key(el), "") if el is not None else ""

    def _key(self, el: Element) -> tuple[str, str, str]:
        url = self._last.url if self._last is not None else ""
        return url.split("#", 1)[0], el.label, el.hint

    def _locator(self, page: Page, element_id: str) -> Locator:
        frame = self._frames.get(element_id)
        if frame is None or frame.is_detached():
            frame = page.main_frame
        return frame.locator(f"[data-sentinel-id='{element_id}']").first

    @property
    def last_state(self) -> PageState | None:
        """The page as the model last saw it (its element IDs refer to this)."""
        return self._last

    @property
    def current_url(self) -> str:
        return self._page.url if self._page is not None else ""

    def _ensure(self) -> Page:
        if self._page is not None and self._page.is_closed() and not self._back_to_window():
            self._reopen()
        if self._page is None:
            with no_ctrl_c():  # Ctrl+C stops Sentinel's work, not the browser (ADR-061)
                self._pw = sync_playwright().start()
                self._browser = _launch(self._pw, self.channel, self.headless)
            context = self._browser.new_context(viewport={"width": 1280, "height": 800})
            if self._cookies is not None:
                with contextlib.suppress(PlaywrightError, ValueError, TypeError):
                    context.add_cookies(self._cookies.load())  # type: ignore[arg-type]
            context.on("page", self._on_window)
            context.add_init_script(_COUNT_OPENS_JS)
            self._context = context
            self._page = self._new_page(context)
        return self._page

    def _on_window(self, page: Page) -> None:
        """The site opened a window or tab (window.open, a target=_blank link, a sign-in
        or approval popup): listen to it now, look at it on the next read."""
        self._watch(page)
        self._opened.append(page)

    def _watch(self, page: Page) -> None:
        if page in self._watched:
            return
        self._watched.append(page)
        page.on("console", self._on_console)
        page.on("pageerror", lambda e: self._console.append(str(e)))
        page.on("response", self._on_response)
        page.on("requestfailed", self._on_request_failed)
        page.on("dialog", self._on_dialog)
        page.on("download", self._on_download)

    def _on_download(self, download: Download) -> None:
        """Keep a file the site downloads, and say its name and size, as a tester checks."""
        folder = self._downloads_dir or Path(tempfile.gettempdir()) / "sentinel-downloads"
        name = Path(download.suggested_filename).name or "download"
        self._saving += 1
        try:
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / name
            download.save_as(path)
            said = f"'{name}' ({_size(path.stat().st_size)}) saved to {path}"
        except (PlaywrightError, OSError) as exc:
            said = f"'{name}' did not download ({exc.__class__.__name__})"
        finally:
            self._saving -= 1
        self._downloads.append(said)

    def _wait_for_download(self, page: Page, *, expected: bool, seconds: float = 10.0) -> None:
        """A file arrives a moment after the click that asked for it, later on a slow PC.
        Wait for one that has started, and for one the link says will come."""
        waited = 0.0
        while waited < seconds and not page.is_closed():
            if not self._saving and (self._downloads or not expected):
                return
            with contextlib.suppress(PlaywrightError):
                page.wait_for_timeout(100)
            waited += 0.1

    def _wait_for_window(self, page: Page, seconds: float = 10.0) -> None:
        """The click opened a window (window.open, a target=_blank link). The browser only
        reports it once its first page answers: wait for it, like a person would."""
        waited = 0.0
        while not self._opened and waited < seconds and not page.is_closed():
            page.wait_for_timeout(100)
            waited += 0.1

    def _follow_new_window(self) -> None:
        """Move to the newest window the site opened, as a person would; remember the
        one it came from."""
        fresh = [p for p in self._opened if not p.is_closed() and p is not self._page]
        self._opened.clear()
        if not fresh or self._page is None:
            return
        if not self._page.is_closed():
            self._behind.append(self._page)
        page = self._page = fresh[-1]
        with contextlib.suppress(PlaywrightError):
            page.wait_for_load_state("domcontentloaded", timeout=10_000)
        with contextlib.suppress(PlaywrightError):
            page.wait_for_load_state("load", timeout=5_000)
        self._window_note = (
            "A new browser window opened and Sentinel moved to it (like a person would). "
            "When it closes, Sentinel goes back to the window it came from."
        )

    def _back_to_window(self) -> bool:
        """The window on screen closed (it closed itself after a confirm, or was closed
        by browser_windows): go back to the one before it. False if none is left."""
        left = [p for p in self._behind if not p.is_closed()]
        if not left and self._context is not None:
            with contextlib.suppress(PlaywrightError):
                left = [p for p in self._context.pages if not p.is_closed()]
        if not left:
            return False
        self._page = left[-1]
        self._behind = left[:-1]
        self._window_note = "That window closed; Sentinel is back in the window before it."
        return True

    def window_list(self) -> list[Page]:
        if self._context is None:
            return []
        with contextlib.suppress(PlaywrightError):
            return [p for p in self._context.pages if not p.is_closed()]
        return []

    def _window_names(self, current: Page) -> list[str]:
        names: list[str] = []
        for i, p in enumerate(self.window_list(), 1):
            title = ""
            with contextlib.suppress(PlaywrightError):
                title = p.title()
            mark = " (this one)" if p is current else ""
            names.append(f"{i}. '{title or p.url}'{mark}")
        return names

    def switch_window(self, number: int) -> PageState:
        """Look at open window ``number`` (1 = the first one opened)."""
        current = self._ensure()
        pages = self.window_list()
        if not 1 <= number <= len(pages):
            raise UnknownElementError(f"There is no window {number}; {len(pages)} are open.")
        page = pages[number - 1]
        if page is not current:
            self._behind = [p for p in self._behind if p is not page] + [current]
            self._watch(page)
            self._page = page
            with contextlib.suppress(PlaywrightError):
                page.bring_to_front()
        return self._state(action=f"switched to window {number}")

    def close_window(self) -> PageState:
        """Close the window on screen and go back to the one before it."""
        page = self._ensure()
        if len(self.window_list()) <= 1:
            raise ClickBlockedError("This is the only window open; it stays open.")
        with contextlib.suppress(PlaywrightError):
            page.close()
        return self._state(action="closed the window")

    def _reopen(self) -> None:
        """The window was closed under us (closed by hand, or Ctrl+C reached the browser):
        start again and go back to the page the agent last saw."""
        back = self._last.url if self._last is not None else ""
        alive = self._browser is not None and self._browser.is_connected()
        if alive and self._context is not None:
            with contextlib.suppress(PlaywrightError):
                self._page = self._new_page(self._context)
        if not alive or self._page is None or self._page.is_closed():
            with contextlib.suppress(PlaywrightError, RuntimeError):
                if self._pw is not None:
                    self._pw.stop()
            self._pw = self._browser = self._context = self._page = None
            self._ensure()
        if back.startswith(("http://", "https://")) and self._page is not None:
            with contextlib.suppress(PlaywrightError):
                self._page.goto(back, wait_until="domcontentloaded", timeout=30_000)
        self._last = None
        self.reopened = True

    def _new_page(self, context: BrowserContext) -> Page:
        page = context.new_page()
        self._opened = [p for p in self._opened if p is not page]  # ours, not the site's
        self._watch(page)
        return page

    def _on_console(self, msg: ConsoleMessage) -> None:
        if (
            msg.type == "error"
            and not is_noise(str(msg.location.get("url", "")))
            and not is_browser_notice(msg.text)
        ):
            self._console.append(msg.text)

    def _on_response(self, resp: Response) -> None:
        kind = ""
        with contextlib.suppress(PlaywrightError):
            kind = resp.request.resource_type
        if resp.status >= 400 and not is_noise(resp.url):
            self._failed.append(f"{resp.status} {resp.url}")
            if breaks_page(resp.url, kind, resp.status):
                self._broken.append(f"{resp.status} {resp.url}")
        with contextlib.suppress(PlaywrightError):
            if resp.request.resource_type in ("xhr", "fetch") and len(self._api) < 40:
                self._api.append(f"{resp.request.method} {resp.status} {resp.url[:160]}")

    def _on_request_failed(self, request: Request) -> None:
        """No answer at all: connection refused, DNS, CORS, timeout."""
        with contextlib.suppress(PlaywrightError):
            failure = request.failure or "failed"
            url, kind = request.url, request.resource_type
            if is_noise(url) or "ERR_ABORTED" in failure:
                return
            self._failed.append(f"{failure} {url}")
            if breaks_page(url, kind, None, failure):
                self._broken.append(f"{failure} {url}")

    def _on_dialog(self, dialog: Dialog) -> None:
        risk = assess(dialog.message) if dialog.type == "confirm" else None
        if risk is not None and not self.risky_allowed:
            # "Delete this record?" after a click nobody allowed as risky: say no (ADR-024),
            # and remember it, so clicking the same element again asks a person (ADR-028).
            if self._acting is not None:
                self._confirms[self._acting] = dialog.message
            self._dialogs.append(
                f"confirm: '{dialog.message}' (dismissed: it {risk[1]}; a person must allow "
                "it. Click the same button again to ask them)"
            )
            dialog.dismiss()
            return
        self._dialogs.append(f"{dialog.type}: '{dialog.message}' ({self.dialog_action}ed)")
        if self.dialog_action == "accept":
            if dialog.type == "prompt":
                dialog.accept(self.prompt_text)
            else:
                dialog.accept()
        else:
            dialog.dismiss()

    def _state(
        self, status: int | None = None, action: str = "", *, scrolled: bool = False
    ) -> PageState:
        page = self._ensure()
        self._follow_new_window()
        page = self._ensure()
        if self._window_note:
            action = f"{action}. {self._window_note}" if action else self._window_note
            self._window_note = ""
        raw, text = self._read_page(page)
        state = PageState(
            url=page.url,
            title=page.title(),
            status=status,
            text=" ".join(text.split()),
            main=self._main_text(page),
            in_view=self._main_text(page, in_view=True) if scrolled else "",
            elements=[Element.model_validate(e) for e in raw],
            console_errors=list(self._console),
            failed_requests=list(self._failed),
            broken_requests=list(self._broken),
            api_calls=list(self._api),
            dialogs=list(self._dialogs),
            windows=self._window_names(page),
            downloads=list(self._downloads),
            action=action,
        )
        self._acting = None
        self._console.clear()
        self._failed.clear()
        self._broken.clear()
        self._api.clear()
        self._dialogs.clear()
        self._downloads.clear()
        self._last = state
        return state

    def _read_page(self, page: Page) -> tuple[list[dict[str, Any]], str]:
        """Tag elements and read the text. A click that starts a navigation can destroy
        the page mid-read: wait for the new page and read again. Pages drawn by script
        (single-page apps) can be empty for a moment after loading: wait for them."""
        raw: list[dict[str, Any]] = []
        text = ""
        for attempt in range(6):
            try:
                page.wait_for_load_state("domcontentloaded")
                raw = page.evaluate(
                    _TAG_ELEMENTS_JS, {"start": 0, "limit": MAX_ELEMENTS, "menu": _MENU}
                )
                raw += self._read_frames(page, len(raw))
                text = page.inner_text("body") if page.query_selector("body") else ""
                text += self._hidden_text(page)
            except PlaywrightError as exc:
                if attempt >= 2 or not _navigating(exc):
                    raise
                page.wait_for_timeout(500)
                continue
            if raw or attempt >= 5:
                break
            page.wait_for_timeout(500)
        return raw, text

    def _main_text(self, page: Page, *, in_view: bool = False) -> str:
        """The page's own text without the menu, plus what frames and shadow DOM hold."""
        with contextlib.suppress(PlaywrightError):
            got = str(page.evaluate(_MAIN_TEXT_JS, {"menu": _MENU, "inView": in_view}))
            return got if in_view else got + self._hidden_text(page)
        return ""

    def _hidden_text(self, page: Page) -> str:
        """Text the page's own text misses: inside shadow DOM and inside iframes."""
        extra = ""
        with contextlib.suppress(PlaywrightError):
            shadow = str(page.evaluate(_SHADOW_TEXT_JS))
            if shadow:
                extra += f" [shadow DOM] {shadow}"
        for name, frame in self._frame_names.items():
            with contextlib.suppress(PlaywrightError):
                inner = frame.inner_text("body", timeout=2_000)
                if inner.strip():
                    extra += f" [frame '{name}'] {inner[:800]}"
        return extra

    def _read_frames(self, page: Page, start: int) -> list[dict[str, Any]]:
        """Elements inside visible iframes (payment forms, embedded editors, chat
        widgets), numbered on from the page's own. Each frame is read on its own, so one
        that will not answer does not stop the rest."""
        self._frames = {}
        self._frame_names = {}
        found: list[dict[str, Any]] = []
        for frame in page.frames[1:]:
            room = MAX_ELEMENTS - start - len(found)
            if room <= 0:
                break
            try:
                holder = frame.frame_element()
                if not holder.is_visible():
                    continue
                name = (
                    holder.get_attribute("title")
                    or holder.get_attribute("name")
                    or holder.get_attribute("id")
                    or frame.url[:60]
                )
                self._frame_names[name] = frame
                items: list[dict[str, Any]] = frame.evaluate(
                    _TAG_ELEMENTS_JS,
                    {"start": start + len(found), "limit": room, "menu": _MENU},
                )
            except PlaywrightError:
                continue
            for item in items:
                item["frame"] = name
                self._frames[str(item["id"])] = frame
            found += items
        return found

    def goto(self, url: str) -> PageState:
        page = self._ensure()
        self._opened.clear()  # a window that opened earlier is not where this goes
        try:
            resp = page.goto(url, wait_until="domcontentloaded", timeout=30_000)
        except PlaywrightError as exc:
            reason = next((w for w in str(exc).split() if w.startswith("net::")), "")
            if not reason:
                raise
            # Leave the browser's own error page, so the next step starts on a real one.
            # The browser now shows its own error page (and page.url may not even say
            # so). Open the page the agent last saw in a fresh tab and close this one.
            back = self._last.url if self._last is not None else ""
            if back.startswith(("http://", "https://")) and self._context is not None:
                fresh = self._new_page(self._context)
                with contextlib.suppress(PlaywrightError):
                    fresh.goto(back, wait_until="domcontentloaded", timeout=30_000)
                with contextlib.suppress(PlaywrightError):
                    page.close()
                self._page = page = fresh
            raise PageLoadError(
                f"{url} did not load ({reason.removeprefix('net::')}): the address is wrong "
                "or the page does not exist. Use the links on the page instead of guessing "
                f"addresses. Now on: {page.url or 'a blank page'}."
            ) from exc
        # Let images and scripts finish so their errors are caught; don't hang on slow ads.
        with contextlib.suppress(PlaywrightError):
            page.wait_for_load_state("load", timeout=5_000)
        return self._state(resp.status if resp is not None else None, action=f"opened {url}")

    def _target(self, element_id: str) -> tuple[Page, Locator, str]:
        """Check the ID belongs to the page on screen; return (page, locator, description)."""
        page = self._ensure()
        last = self._last
        if last is None:
            raise StalePageError("No page has been read yet. Open a page first.")
        if page.url != last.url:
            raise StalePageError(
                f"The page changed to {page.url} since you last looked at {last.url}. "
                "Call browser_read and use the new element IDs."
            )
        el = last.element(element_id)
        if el is None:
            known = f"e1..e{len(last.elements)}" if last.elements else "none"
            raise UnknownElementError(
                f"{element_id} is not on the current page '{last.title}' ({last.url}). "
                f"Valid IDs here: {known}."
            )
        where = f"on '{last.title}'"
        self._acting = self._key(el)
        return page, self._locator(page, element_id), f"{el.describe()} {where}"

    def _settle(self, page: Page) -> None:
        """Give the page a moment to react. The window may have closed itself (an
        approval popup after its button): then there is nothing to wait for."""
        if page.is_closed():
            return
        try:
            page.wait_for_timeout(300)
        except PlaywrightError:
            if not page.is_closed():
                raise
        self._wait_for_popup_items(page)

    @staticmethod
    def _wait_for_popup_items(page: Page) -> None:
        """A dropdown that has just opened often loads its list afterwards (a society
        picker shows its search box first, then the societies from the server). While
        it says it is loading, or shows a search box with nothing under it, wait up to
        5 s for the list, then until it stops changing."""
        last = -1
        for _ in range(17):
            try:
                got = page.evaluate(_POPUP_ITEMS_JS)
            except PlaywrightError:
                return
            if not isinstance(got, dict):
                return  # no popup open
            info = cast(dict[str, Any], got)
            count = int(info.get("n") or 0)
            empty = (bool(info.get("loading")) and count <= 2) or (
                bool(info.get("search")) and count == 0
            )
            if not empty and count == last:
                return
            last = count
            try:
                page.wait_for_timeout(300)
            except PlaywrightError:
                return

    def click(self, element_id: str) -> PageState:
        page, loc, desc = self._target(element_id)
        before = page.url
        opens = _opens(page)
        new_tab = saves = False
        with contextlib.suppress(PlaywrightError):
            saves = bool(loc.evaluate("e => !!e.closest('a[download]')", timeout=2_000))
            new_tab = bool(
                loc.evaluate("e => (e.closest('a,form') || {}).target === '_blank'", timeout=2_000)
            )
        note = ""
        why = self._why_blocked(loc)
        if why.get("disabled"):
            raise ClickBlockedError(
                f"{element_id} is disabled (greyed out), so it cannot be clicked now. Often "
                "something else must be chosen or filled in first; if nothing is, record "
                "that it is disabled and move on."
            )
        try:
            loc.click(timeout=10_000)
        except PlaywrightError as exc:
            # The click went through and the page moved on (a login, a link): that is
            # success, not an error. Anything else is a real failure.
            if _closed_by_click(exc):
                pass  # a window whose button closes it was gone before the click was confirmed
            elif page.url == before and not _navigating(exc) and self._click_at_place(page, loc):
                note = " (clicked at its place on screen: it kept moving or ignored the first try)"
            elif (
                page.url == before
                and not _navigating(exc)
                and _covered_by(str(exc))
                and self._through_parent_menus(element_id, loc)
            ):
                note = " (after pointing at the menu it is in, as its sub-menu needs)"
            elif page.url == before and not _navigating(exc):
                el = self._last.element(element_id) if self._last is not None else None
                popup = self._last is not None and any(e.popup for e in self._last.elements)
                if popup and el is not None and not el.popup:
                    raise ClickBlockedError(
                        f"{element_id} cannot be clicked: a dropdown or menu is open over the "
                        "page. Click one of its items (marked '(in open popup)'), or press "
                        "Escape to close it first."
                    ) from exc
                cover = _covered_by(str(exc))
                if cover:
                    raise ClickBlockedError(
                        f"{element_id} cannot be clicked: {cover} lies on top of it (a popup, "
                        "banner or overlay). Deal with that first: pick from it, close it "
                        "with its own close or Cancel button, or press Escape."
                    ) from exc
                if "Timeout" in str(exc):
                    raise ClickBlockedError(
                        f"{element_id} could not be clicked: {self._blocked_reason(loc)}"
                    ) from exc
                raise
        self._settle(page)
        self._wait_for_download(page, expected=saves)
        if new_tab or _opens(page) > opens:
            self._wait_for_window(page)
        if page.url != before and not page.is_closed():
            with contextlib.suppress(PlaywrightError):
                page.wait_for_load_state("load", timeout=5_000)
        return self._state(action=f"clicked {desc}{note}")

    @staticmethod
    def _why_blocked(loc: Locator) -> dict[str, Any]:
        try:
            got = loc.evaluate(_WHY_BLOCKED_JS, timeout=2_000)
        except PlaywrightError:
            return {}
        return cast(dict[str, Any], got) if isinstance(got, dict) else {}

    def _click_at_place(self, page: Page, loc: Locator) -> bool:
        """The normal click waited for the element to stand still and take clicks, and
        it did not (an animated list, a popup that blocks the rest of the page). When a
        person clicking at its place would hit it, click there with the mouse."""
        why = self._why_blocked(loc)
        if not why or why.get("disabled") or why.get("hidden") or not why.get("hits"):
            return False
        try:
            page.mouse.click(float(why["x"]), float(why["y"]))
        except PlaywrightError:
            return False
        return True

    def _blocked_reason(self, loc: Locator) -> str:
        """In words, why the element did not take the click, and what to do."""
        why = self._why_blocked(loc)
        if not why:
            return "it did not respond within 10 s. Call browser_read and pick another element."
        if why.get("disabled"):
            return "it is disabled (greyed out). Something must be chosen or filled in first."
        if why.get("hidden"):
            return (
                "it is not visible now (closed, collapsed or still loading). Open what it is "
                "in first, or call browser_read to see the page now."
            )
        if not why.get("inView"):
            return "it is off the screen. Scroll to it (browser_scroll with this element) first."
        if why.get("cover"):
            return (
                f"{why['cover']} lies on top of it. Close or use that first (its own Close or "
                "Cancel button, or Escape)."
            )
        if why.get("noPointer"):
            return (
                "the page does not take clicks there right now, usually because a popup is "
                "open. Use the popup's items, or press Escape to close it."
            )
        return "it did not respond within 10 s. Call browser_read and pick another element."

    @staticmethod
    def _focus_popup_search(page: Page) -> None:
        """An open dropdown with a search box (a society picker): put the typing there."""
        with contextlib.suppress(PlaywrightError):
            page.evaluate(_FOCUS_POPUP_SEARCH_JS)

    def _through_parent_menus(self, element_id: str, loc: Locator) -> bool:
        """A sub-menu item only takes clicks while its parent menu is pointed at (a
        person moves the mouse through "Share >" to "Twitter"). Point at each parent menu
        item, outermost first, then click. False when there is none or it still fails."""
        try:
            count = int(loc.evaluate(_MARK_PARENT_MENUS_JS, timeout=2_000))
            if not count:
                return False
            frame = self._frames.get(element_id)
            where = frame if frame is not None and not frame.is_detached() else None
            for i in range(count):
                sel = f"[data-sentinel-hover='{i}']"
                target = where.locator(sel) if where is not None else self._ensure().locator(sel)
                target.first.hover(timeout=3_000)
            loc.click(timeout=3_000)
        except PlaywrightError:
            return False
        return True

    def wait_for_change(self, before_url: str, seconds: float = 15.0) -> PageState:
        """After a submit (a login): wait until the page moves on or shows a message.
        Single-page apps sign in in the background, so the address changes late."""
        page = self._ensure()
        waited = 0.0
        while waited < seconds:
            if page.url != before_url:
                with contextlib.suppress(PlaywrightError):
                    page.wait_for_load_state("load", timeout=5_000)
                break
            with contextlib.suppress(PlaywrightError):
                shown = page.evaluate(_MESSAGE_JS)
                if shown:
                    break
            page.wait_for_timeout(500)
            waited += 0.5
        return self._state(action=f"waited for the page after submitting ({page.url})")

    def double_click(self, element_id: str) -> PageState:
        page, loc, desc = self._target(element_id)
        loc.dblclick(timeout=10_000)
        self._settle(page)
        return self._state(action=f"double-clicked {desc}")

    def right_click(self, element_id: str | None = None) -> PageState:
        """Open the right-click (context) menu on an element, or on the middle of the
        page when none is named."""
        if element_id:
            page, loc, desc = self._target(element_id)
            loc.click(button="right", timeout=10_000)
        else:
            page = self._ensure()
            size = page.viewport_size or {"width": 1280, "height": 800}
            page.mouse.click(size["width"] / 2, size["height"] / 2, button="right")
            desc = "the middle of the page"
        self._settle(page)
        return self._state(action=f"right-clicked {desc}")

    def hover(self, element_id: str) -> PageState:
        page, loc, desc = self._target(element_id)
        loc.hover(timeout=10_000)
        self._settle(page)
        return self._state(action=f"hovered over {desc}")

    def fill(self, element_id: str, text: str, *, shown_as: str = "") -> PageState:
        """``shown_as`` names what was typed instead of showing it ("the saved password")."""
        page, loc, desc = self._target(element_id)
        shown = shown_as or repr(text)
        kind = ""
        with contextlib.suppress(PlaywrightError):
            kind = str(loc.get_attribute("type", timeout=2_000) or "").lower()
        if kind == "range" and not shown_as:
            # A slider: set it to the value as if dragged there, and let the page react.
            loc.evaluate(_SET_RANGE_JS, text, timeout=5_000)
            self._settle(page)
            return self._state(action=f"set {desc} to {text}")
        try:
            loc.fill(text, timeout=10_000)
        except PlaywrightError as exc:
            if "not an <input>" not in str(exc) or shown_as:
                raise
            # A custom dropdown or combobox button: open it and type, as a person would
            # (many of them search or jump as you type). Already open: just type, since
            # the open list holds the keyboard and may block clicks on the button.
            expanded = ""
            with contextlib.suppress(PlaywrightError):
                expanded = str(loc.get_attribute("aria-expanded", timeout=2_000) or "")
            if expanded != "true":
                try:
                    loc.click(timeout=5_000)
                except PlaywrightError:
                    if not self._click_at_place(page, loc):
                        raise
                self._settle(page)
            self._focus_popup_search(page)
            page.keyboard.type(text, delay=30)
            self._settle(page)
            return self._state(
                action=f"{desc} is not a text box: clicked it and typed {shown} on the "
                "keyboard. If a list opened, click the matching item (in open popup)"
            )
        return self._state(action=f"typed {shown} into {desc}")

    def select(self, element_id: str, option: str) -> PageState:
        page, loc, desc = self._target(element_id)
        try:
            loc.select_option(label=option, timeout=5_000)
        except PlaywrightError:
            loc.select_option(value=option, timeout=5_000)
        self._settle(page)
        return self._state(action=f"selected {option!r} in {desc}")

    def drag(self, source_id: str, target_id: str | None, dx: int = 0, dy: int = 0) -> PageState:
        page, src, desc = self._target(source_id)
        if target_id:
            _, dst, tdesc = self._target(target_id)
            src.drag_to(dst, timeout=10_000)
            action = f"dragged {desc} onto {tdesc}"
        else:
            box = src.bounding_box()
            if box is None:
                raise UnknownElementError(f"{source_id} has no position on screen.")
            x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
            page.mouse.move(x, y)
            page.mouse.down()
            page.mouse.move(x + dx, y + dy, steps=10)
            page.mouse.up()
            action = f"dragged {desc} by ({dx}, {dy}) pixels"
        self._settle(page)
        return self._state(action=action)

    def scroll(self, element_id: str | None = None, dy: int = 600) -> PageState:
        page = self._ensure()
        if element_id:
            page, loc, desc = self._target(element_id)
            loc.scroll_into_view_if_needed(timeout=10_000)
            action = f"scrolled to {desc}"
            self._settle(page)
            return self._state(action=action, scrolled=True)
        got = cast(dict[str, int], page.evaluate(_SCROLL_JS, {"dy": dy, "menu": _MENU}))
        self._settle(page)
        way, end = ("down", "end") if dy > 0 else ("up", "top")
        if not got["moved"]:
            return self._state(
                action=f"{NOTHING_MOVED}: this is already the {end} of the page, so you have "
                "seen all of it in that direction. Do not scroll again; go on with the next step"
            )
        left = f"{got['left']} more to go" if got["left"] > 2 else f"this is the {end} of the page"
        return self._state(
            action=f"scrolled {way} {abs(got['moved'])} pixels; {left}", scrolled=True
        )

    def upload(self, element_id: str, files: list[Path]) -> PageState:
        page, loc, desc = self._target(element_id)
        is_input = bool(loc.evaluate("e => e.tagName === 'INPUT'", timeout=5_000))
        if is_input:
            loc.set_input_files([str(f) for f in files], timeout=10_000)
        else:  # the styled label of a hidden file input ("Select Image File")
            control = loc.evaluate_handle(
                "e => e.control || e.querySelector('input[type=file]')", timeout=5_000
            ).as_element()
            if control is None:
                raise UnknownElementError(f"{element_id} is not a file picker.")
            control.set_input_files([str(f) for f in files], timeout=10_000)
        self._settle(page)
        names = ", ".join(f.name for f in files)
        return self._state(action=f"chose file(s) {names} in {desc}")

    def press(self, key: str) -> PageState:
        page = self._ensure()
        page.keyboard.press(key)
        self._settle(page)
        return self._state(action=f"pressed {key}")

    def read(self) -> PageState:
        return self._state()

    def screenshot(self, full_page: bool = False) -> bytes:
        return self._ensure().screenshot(full_page=full_page, type="png")

    def close(self) -> None:
        if self._cookies is not None and self._context is not None:
            with contextlib.suppress(PlaywrightError):
                self._cookies.save([dict(c) for c in self._context.cookies()])
        self._context = None
        # A browser that is already gone must not turn the end of a run into an error.
        with contextlib.suppress(Exception, asyncio.CancelledError):
            if self._browser is not None and self._browser.is_connected():
                self._browser.close()
        with contextlib.suppress(Exception, asyncio.CancelledError):
            if self._pw is not None:
                self._pw.stop()
        self._pw = self._browser = self._page = None
        self._last = None


def print_pdf(html_path: str, pdf_path: str, channel: str | None = None) -> None:
    """Print an HTML file to PDF with headless Chromium (ADR-003)."""
    with sync_playwright() as pw:
        browser = _launch(pw, channel or default_channel(), headless=True)
        page = browser.new_page()
        page.goto(Path(html_path).resolve().as_uri(), wait_until="load")
        page.pdf(
            path=pdf_path,
            format="A4",
            print_background=True,
            margin={"top": "15mm", "bottom": "15mm", "left": "12mm", "right": "12mm"},
        )
        browser.close()


WATCH_SLOW_MO = 250  # ms between actions when a person watches the browser


def _launch(pw: Playwright, channel: str, headless: bool) -> Browser:
    slow = 0 if headless else WATCH_SLOW_MO  # slow enough to follow, fast enough to wait for
    if channel == "chromium":
        return pw.chromium.launch(headless=headless, slow_mo=slow)
    return pw.chromium.launch(headless=headless, channel=channel, slow_mo=slow)
