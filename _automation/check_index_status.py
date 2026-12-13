#!/usr/bin/env python3
"""
[BI Playground] 색인 상태 점검 — GSC API 로 sitemap 처리 여부 + 색인 수를 확인.

자격증명 (아래 순서로 탐색):
  1) 환경변수 GOOGLE_SA_JSON / GOOGLE_INDEXING_SA_JSON (authorized_user 또는 service_account JSON)
  2) GOOGLE_OAUTH_CLIENT_ID + _SECRET + _REFRESH_TOKEN
  3) ~/.openclaw/workspace/writer/.openclaw/tmp/oauth_creds.json
  4) repo 루트의 .gsc_creds.json (git 에 커밋 금지)

사용:
    python3 _automation/check_index_status.py [--full] [--recent 10]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

SITE = "https://a7420174.github.io/"
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)

CRED_PATHS = [
    os.path.expanduser("~/.openclaw/workspace/writer/.openclaw/tmp/oauth_creds.json"),
    os.path.join(REPO, ".gsc_creds.json"),
]


def _load_creds() -> dict:
    for env in ("GOOGLE_SA_JSON", "GOOGLE_INDEXING_SA_JSON"):
        raw = os.environ.get(env, "").strip()
        if raw:
            return json.loads(raw)
    cid = os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "").strip()
    csec = os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
    rt = os.environ.get("GOOGLE_OAUTH_REFRESH_TOKEN", "").strip()
    if cid and csec and rt:
        return {"type": "authorized_user", "client_id": cid,
                "client_secret": csec, "refresh_token": rt}
    for p in CRED_PATHS:
        if os.path.exists(p):
            return json.load(open(p, encoding="utf-8"))
    raise SystemExit(
        "[ERROR] GSC 자격증명을 찾지 못했습니다.\n"
        "  GOOGLE_SA_JSON / GOOGLE_OAUTH_* 환경변수 또는\n"
        f"  {CRED_PATHS[0]} / {CRED_PATHS[1]} 중 하나가 필요합니다.")


def token(scope: str) -> str:
    c = _load_creds()
    if c.get("type") == "service_account":
        try:
            from google.oauth2 import service_account
            from google.auth.transport.requests import Request
            creds = service_account.Credentials.from_service_account_info(c, scopes=[scope])
            creds.refresh(Request())
            return creds.token
        except ImportError:
            raise SystemExit("[ERROR] 서비스 계정 인증에는 google-auth 가 필요합니다: "
                             "pip install google-auth")
    data = urllib.parse.urlencode({
        "refresh_token": c["refresh_token"],
        "client_id": c["client_id"],
        "client_secret": c["client_secret"],
        "grant_type": "refresh_token",
        "scope": scope,
    }).encode()
    req = urllib.request.Request(
        "https://oauth2.googleapis.com/token", data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())["access_token"]


def api_get(url: str, tok: str):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {tok}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, {"error": e.read().decode()[:200]}


def inspect(tok: str, url: str) -> dict:
    body = json.dumps({"inspectionUrl": url, "siteUrl": SITE,
                       "languageCode": "ko-KR"}).encode()
    req = urllib.request.Request(
        "https://searchconsole.googleapis.com/v1/urlInspection/index:inspect",
        data=body, headers={"Authorization": f"Bearer {tok}",
                            "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())["inspectionResult"]["indexStatusResult"]
    except Exception as e:
        return {"coverageState": f"ERR {str(e)[:80]}", "verdict": ""}


def collect_urls() -> list[str]:
    urls: list[str] = []
    for sm in ("sitemap-posts.xml", "sitemap-pages.xml"):
        try:
            raw = urllib.request.urlopen(SITE + sm, timeout=20).read().decode()
        except Exception:
            continue
        urls += re.findall(r"<loc>(.*?)</loc>", raw)
    return urls


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--recent", type=int, default=10)
    args = ap.parse_args()

    tw = token("https://www.googleapis.com/auth/webmasters")
    now = dt.datetime.now()
    print("=" * 70)
    print(f"BI Playground 색인 점검 — {now:%Y-%m-%d %H:%M} KST")
    print("=" * 70)

    url = ("https://www.googleapis.com/webmasters/v3/sites/"
           + urllib.parse.quote(SITE, safe="") + "/sitemaps")
    st, body = api_get(url, tw)
    sms = body.get("sitemap", []) if st == 200 else []
    if st != 200:
        print(f"[ERROR] sitemap 목록 조회 실패 HTTP {st}")

    print("\n[sitemap 상태]")
    fresh = False
    for s in sms:
        ld = s.get("lastDownloaded") or "없음"
        print(f"  {s['path']}")
        print(f"    마지막 다운로드: {ld}")
        print(f"    대기중: {s.get('isPending')} | 오류 {s.get('errors')} | 경고 {s.get('warnings')}")
        if s.get("contents"):
            print(f"    contents: {s['contents']}")
        if ld != "없음":
            try:
                dl = dt.datetime.fromisoformat(ld.replace("Z", "+00:00"))
                if (dt.datetime.now(dt.timezone.utc) - dl).days <= 2:
                    fresh = True
            except ValueError:
                pass
    print(f"\n  → {'sitemap 재수집 확인' if fresh else '2024년 이후 sitemap 재수집 없음'}")

    urls = collect_urls()
    targets = urls if args.full else urls[:args.recent]
    print(f"\n[색인 상태] 전체 {len(urls)}개 중 {len(targets)}개 조회")
    rows = []
    for i, u in enumerate(targets, 1):
        r = inspect(tw, u)
        cov = r.get("coverageState", "")
        rows.append({"url": u, "coverage": cov, "verdict": r.get("verdict", ""),
                     "lastCrawl": r.get("lastCrawlTime", "")})
        mark = "OK  " if ("색인이 생성" in cov or r.get("verdict") == "PASS") else "MISS"
        print(f"  [{mark}] {urllib.parse.unquote(u.replace(SITE, ''))[:56]}")
        print(f"        {cov}")

    indexed = sum(1 for r in rows
                  if "색인이 생성" in r["coverage"] or r["verdict"] == "PASS")
    print(f"\n  -> 색인됨 {indexed} / 조회 {len(rows)}")

    out = os.path.join(os.path.expanduser("~"), ".openclaw", "workspace", "writer",
                       ".openclaw", "tmp", "index_daily.json")
    try:
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            json.dump({"checkedAt": now.isoformat(), "sitemaps": sms,
                       "results": rows}, f, ensure_ascii=False, indent=2)
        print(f"  (상세 저장: {out})")
    except Exception as e:
        print(f"  (상세 저장 실패: {e})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
