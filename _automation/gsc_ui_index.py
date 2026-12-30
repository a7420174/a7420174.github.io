#!/usr/bin/env python3
"""
[BI Playground] GSC 상단 "URL 검사" 입력창을 이용한 요청 색인 자동화.

딥링크(?id=)는 404 이므로 UI 입력창 방식을 사용한다.
절차(URL 1건당):
  1) 속성 홈으로 이동
  2) 상단 입력창(aria-label: "<property>에 있는 모든 URL 검사")에 URL 입력
  3) Enter → 검사 결과 화면 대기
  4) "요청 색인" 버튼 클릭 → 접수 확인
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from cdp_ws import WS, pages, browser_ws, open_tab, close_tab  # noqa: E402

CDP = "http://172.30.112.1:9223"
SITE = "https://a7420174.github.io/"
HOME = ("https://search.google.com/search-console?resource_id="
        + urllib.parse.quote(SITE, safe=""))

FIND_INPUT = r"""
(() => {
  const inp = [...document.querySelectorAll('input')].find(
    x => ((x.getAttribute('aria-label') || '') + ' ' + (x.placeholder || '')).includes('URL 검사'));
  if (!inp) return 'NO_INPUT';
  const r = inp.getBoundingClientRect();
  return JSON.stringify({x: r.x + r.width / 2, y: r.y + r.height / 2});
})()
"""

FIND_BTN = r"""
(() => {
  const labels = ['색인 생성 요청', '요청 색인', 'REQUEST INDEXING', 'Request indexing'];
  const all = [...document.querySelectorAll('button,[role=button],span,div')];
  for (const el of all) {
    const t = (el.innerText || '').trim();
    if (!t || t.length > 30) continue;
    if (!labels.some(l => t === l)) continue;
    let node = el;
    for (let i = 0; i < 4 && node; i++) {
      const tag = node.tagName, role = node.getAttribute && node.getAttribute('role');
      if (tag === 'BUTTON' || tag === 'A' || role === 'button') break;
      node = node.parentElement;
    }
    if (!node) continue;
    if (node.disabled || node.getAttribute('aria-disabled') === 'true') return 'DISABLED';
    const r = node.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    return JSON.stringify({x: r.x + r.width / 2, y: r.y + r.height / 2});
  }
  return 'NOTFOUND';
})()
"""

CONFIRM = r"""
(() => {
  const txt = document.body.innerText || '';
  if (/색인 생성 요청됨|우선순위 크롤링 대기열/.test(txt)) return '색인 생성 요청됨';
  if (/요청 제출 중|테스트 중/.test(txt)) return 'PENDING';
  return '';
})()
"""


def click_at(ws, x: float, y: float) -> None:
    for typ in ("mouseMoved", "mousePressed", "mouseReleased"):
        ws.call("Input.dispatchMouseEvent", {
            "type": typ, "x": x, "y": y, "button": "left", "clickCount": 1})
        time.sleep(0.05)


def gsc_tab() -> dict:
    tabs = json.loads(urllib.request.urlopen(CDP + "/json/list", timeout=15).read())
    for t in tabs:
        if t.get("type") == "page" and "search-console" in t.get("url", ""):
            return t
    raise SystemExit("GSC 탭이 없습니다. 먼저 로그인하세요.")


def request_one(ws, url: str) -> str:
    # 1) 홈으로
    ws.call("Page.navigate", {"url": HOME}, timeout=40)
    time.sleep(6)
    if "accounts.google.com" in (ws.evaluate("location.href") or ""):
        return "LOGIN_LOST"

    # 2) 입력창 클릭 후 타이핑
    raw = ws.evaluate(FIND_INPUT)
    if raw == "NO_INPUT":
        return "NO_INPUT"
    pos = json.loads(raw)
    # Angular input 은 이전에 입력된 검색어가 남아 있는 경우가 있다.
    # 값 비우기 → 클릭 → 입력 순으로 해야 전체 URL 이 정확히 들어간다.
    ws.evaluate("""
(() => {
  const i=[...document.querySelectorAll('input')].find(x=>((x.getAttribute('aria-label')||'')).includes('URL 검사'));
  if (!i) return 0;
  const setter=Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value').set;
  setter.call(i,'');
  i.dispatchEvent(new Event('input',{bubbles:true}));
  // 클릭 좌표가 빗나가면 포커스가 잡히지 않아 insertText 가 유실된다(2026-12-23 수정).
  i.focus();
  return 1;
})()
""")
    time.sleep(0.5)
    click_at(ws, pos["x"], pos["y"])
    time.sleep(0.8)
    ws.call("Input.insertText", {"text": url})
    time.sleep(1.2)
    if not (ws.evaluate("""
(()=>{const i=[...document.querySelectorAll('input')].find(
  x=>((x.getAttribute('aria-label')||'')+' '+(x.placeholder||'')).includes('URL 검사'));
  return i ? (i.value||'').trim().length : -1;})()
""") or 0) > 0:
        ws.evaluate("""(()=>{const i=[...document.querySelectorAll('input')].find(
  x=>((x.getAttribute('aria-label')||'')+' '+(x.placeholder||'')).includes('URL 검사'));
  if (i) i.focus(); return 1;})()""")
        ws.call("Input.insertText", {"text": url})
        time.sleep(1.2)

    # Enter 전달: DOM KeyboardEvent 를 먼저 시도한다(2026-12-23 재수정).
    # CDP Enter 를 먼저 보내면 Angular 가 입력창을 비워버려서, 뒤따르는 DOM Enter 가
    # 빈 문자열에 걸려 아무 일도 일어나지 않는다(TIMEOUT_NO_BUTTON 의 원인).
    dom_enter = """
(() => {
  const i = [...document.querySelectorAll('input')].find(
    x => ((x.getAttribute('aria-label') || '') + ' ' + (x.placeholder || '')).includes('URL 검사'));
  if (!i) return 0;
  if (!(i.value || '').trim()) return 2;
  i.focus();
  for (const t of ['keydown','keypress','keyup']) {
    i.dispatchEvent(new KeyboardEvent(t, {key:'Enter', code:'Enter',
      keyCode:13, which:13, bubbles:true, cancelable:true}));
  }
  return 1;
})()
"""
    ws.evaluate(dom_enter)
    time.sleep(4)
    if "search-console/inspect" not in (ws.evaluate("location.href") or ""):
        # 값이 살아있는 상태에서 CDP Enter 를 보조 수단으로 사용
        ws.call("Input.dispatchKeyEvent", {
            "type": "keyDown", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13})
        ws.call("Input.dispatchKeyEvent", {
            "type": "keyUp", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13})
        time.sleep(3)
    if "search-console/inspect" not in (ws.evaluate("location.href") or ""):
        ws.call("Input.insertText", {"text": url})
        time.sleep(1.0)
        ws.evaluate(dom_enter)
        time.sleep(4)
    time.sleep(6)

    # 3) 요청 색인 버튼 대기
    deadline = time.time() + 70
    while time.time() < deadline:
        raw = ws.evaluate(FIND_BTN)
        if raw == "DISABLED":
            return "DISABLED"
        if raw and raw != "NOTFOUND":
            pos = json.loads(raw)
            clicked = ws.evaluate("""
(() => {
  const els = [...document.querySelectorAll('div[role=button],button')]
    .filter(x => (x.innerText||'').trim() === '색인 생성 요청');
  if (!els.length) return 'NO';
  els[0].scrollIntoView({block:'center'});
  els[0].click();
  return 'CLICKED';
})()
""")
            if clicked != 'CLICKED':
                click_at(ws, pos["x"], pos["y"])
            # '요청 제출 중' / '테스트 중' 대화상자를 최대 150초 기다린다
            got_pending = False
            for _ in range(45):
                msg = ws.evaluate(CONFIRM)
                if msg == '색인 생성 요청됨':
                    # 다이얼로그 닫기
                    try:
                        ws.evaluate("(()=>{const b=[...document.querySelectorAll('button,span,div')].find(x=>(x.innerText||'').trim()==='닫기'); if(b) b.click(); return 1})()")
                    except Exception:
                        pass
                    return "OK"
                if msg == 'PENDING':
                    got_pending = True
                time.sleep(3)
            return "PENDING_NO_CONFIRM" if got_pending else "NO_DIALOG"
        time.sleep(2)
    return "TIMEOUT_NO_BUTTON"


def already_requested() -> set[str]:
    """이미 한 번이라도 색인 요청한 URL 집합.

    근거: 과거 실행이 남긴 index_urls_YYYYMMDD.txt 와 index_requested_state.json.
    사용자 지시(2026-12-30): 한 번 요청한 URL 은 다시 요청하지 않는다.
    """
    import glob
    seen: set[str] = set()
    for path in glob.glob(os.path.join(HERE, "index_urls_*.txt")):
        try:
            for line in open(path, encoding="utf-8"):
                u = line.strip()
                if u:
                    seen.add(u)
        except Exception:
            pass
    state = os.path.join(HERE, "index_requested_state.json")
    if os.path.exists(state):
        try:
            seen |= set(json.load(open(state, encoding="utf-8")).keys())
        except Exception:
            pass
    return seen


def record_requested(urls: list[str], out_state: str) -> None:
    import datetime as _dt
    state = {}
    if os.path.exists(out_state):
        try:
            state = json.load(open(out_state, encoding="utf-8"))
        except Exception:
            state = {}
    now = _dt.datetime.now().astimezone().isoformat(timespec="seconds")
    for u in urls:
        state.setdefault(u, now)
    with open(out_state, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2, sort_keys=True)


def main() -> int:
    f = sys.argv[1] if len(sys.argv) > 1 else "all_urls.txt"
    start, limit = 0, 999
    force = "--force" in sys.argv
    for i, a in enumerate(sys.argv):
        if a == "--start":
            start = int(sys.argv[i + 1])
        if a == "--limit":
            limit = int(sys.argv[i + 1])

    urls = [l.strip() for l in open(f, encoding="utf-8") if l.strip()]
    urls = urls[start:start + limit]

    # 이미 요청한 URL 은 건너뛴다 (--force 이면 예외).
    if not force:
        done = already_requested()
        keep, skipped = [], []
        for u in urls:
            (skipped if u in done else keep).append(u)
        if skipped:
            print(f"[skip] 이미 요청한 URL {len(skipped)}건 — 재요청 안 함", flush=True)
            for u in skipped:
                print("   ", urllib.parse.unquote(u.replace(SITE, ""))[:60], flush=True)
        urls = keep
        if not urls:
            print("새로 요청할 URL 이 없습니다. (모두 이미 요청됨 — Google 크롤 대기)", flush=True)
            return 0
    out = os.path.join(HERE, "index_request_results.json")
    results = []
    if start > 0 and os.path.exists(out):
        try:
            results = json.load(open(out, encoding="utf-8"))
        except Exception:
            results = []

    ws = WS("/devtools/page/" + gsc_tab()["id"])
    ws.call("Runtime.enable")
    ws.call("Page.enable")
    try:
        for n, u in enumerate(urls, 1):
            short = urllib.parse.unquote(u.replace(SITE, ""))[:52] or "/"
            print(f"[{start + n}/{start + len(urls)}] {short}", flush=True)
            try:
                res = request_one(ws, u)
            except Exception as e:
                res = "ERROR: " + str(e)[:90]
            print(f"    -> {res}", flush=True)
            results.append({"url": u, "result": res})
            with open(out, "w", encoding="utf-8") as fh:
                json.dump(results, fh, ensure_ascii=False, indent=2)
            if res == "LOGIN_LOST":
                print("로그인 세션 만료 - 중단", flush=True)
                break
            time.sleep(2)
    finally:
        ws.close()

    ok = sum(1 for r in results if r["result"].startswith("OK"))
    ok_urls = [r["url"] for r in results if r["result"].startswith("OK")]
    if ok_urls:
        record_requested(ok_urls, os.path.join(HERE, "index_requested_state.json"))
    print(f"\n요약: 성공 {ok} / 시도 {len(results)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
