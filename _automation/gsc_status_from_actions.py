#!/usr/bin/env python3
"""
[BI Playground] GitHub Actions 로그에서 GSC 색인 상태를 읽어 보고.

로컬 자격증명(oauth_creds.json)이 없어도 동작한다:
  gsc-sync.yml 이 Secret 으로 GSC API 를 호출해 남긴 로그를 GitHub API 로 읽는다.

필요: GitHub token (git credential 또는 GH_TOKEN 환경변수)
사용:
    python3 _automation/gsc_status_from_actions.py [--full]
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile

REPO = "a7420174/a7420174.github.io"
WORKFLOW = "gsc-sync.yml"
GITWIN = "/mnt/c/Program Files/Git/cmd/git.exe"
REPO_WIN = "C:/Users/Kim JaeHyun/a7420174.github.io"


def github_token() -> str:
    tok = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if tok:
        return tok.strip()
    # Windows git credential manager 에서 조회
    try:
        out = subprocess.run(
            [GITWIN, "credential", "fill"],
            input="protocol=https\nhost=github.com\n\n",
            capture_output=True, text=True, timeout=20)
        for line in out.stdout.splitlines():
            if line.startswith("password="):
                return line.split("=", 1)[1].strip()
    except Exception:
        pass
    raise SystemExit("[ERROR] GitHub token 을 찾지 못했습니다 (GH_TOKEN 또는 git credential).")


def api(url: str, tok: str) -> bytes:
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {tok}",
        "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def latest_run(tok: str) -> dict | None:
    import urllib.parse
    url = (f"https://api.github.com/repos/{REPO}/actions/workflows/"
           f"{urllib.parse.quote(WORKFLOW)}/runs?per_page=5")
    runs = json.loads(api(url, tok)).get("workflow_runs", [])
    for r in runs:
        if r.get("conclusion") == "success":
            return r
    return runs[0] if runs else None


def parse_logs(raw: bytes) -> dict:
    """Actions 로그 zip 에서 sitemap 제출 결과와 색인 표본을 추출."""
    out = {"sitemap_submit": [], "index": [], "auth": "", "lines": []}
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
    except Exception as e:
        out["lines"].append(f"(로그 압축 해제 실패: {e})")
        return out
    for name in z.namelist():
        if not name.endswith(".txt"):
            continue
        try:
            text = z.read(name).decode("utf-8", "replace")
        except Exception:
            continue
        for line in text.splitlines():
            body = line.split("Z ", 1)[-1].strip()
            if not body:
                continue
            if "[ OK ] sitemap" in body or "sitemap 제출 완료" in body:
                out["sitemap_submit"].append(body)
            elif "[FAIL]" in body and "sitemap" in body:
                out["sitemap_submit"].append("실패: " + body)
            elif body.startswith("[info] 인증") or "인증:" in body:
                out["auth"] = body
            elif "색인 허용" in body:
                out["index"].append(body)
            elif re.search(r"(INDEXING_ALLOWED|INDEXING_STATE_UNSPECIFIED|NEUTRAL|BLOCKED|ERROR)[^h]*https?://", body):
                out["index"].append(body)
                m = re.search(r"(INDEXING_ALLOWED|INDEXING_STATE_UNSPECIFIED|NEUTRAL|BLOCKED|ERROR)[^h]*(https?://\S+)", body)
                if m:
                    out.setdefault("urls", []).append({"state": m.group(1), "url": m.group(2)})
    # 중복 제거 (여러 step 파일에 같은 줄이 반복됨)
    for k in ("sitemap_submit", "index"):
        seen, uniq = set(), []
        for x in out[k]:
            if x not in seen:
                seen.add(x)
                uniq.append(x)
        out[k] = uniq
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true", help="로그 원문 일부 출력")
    args = ap.parse_args()

    tok = github_token()
    run = latest_run(tok)
    if not run:
        print("[ERROR] gsc-sync 실행 이력을 찾지 못했습니다.")
        return 1

    print("=" * 68)
    print(f"GSC 색인 상태 (GitHub Actions 최신 실행 기준)")
    print("=" * 68)
    print(f"  실행: {run['created_at']}  결론: {run.get('conclusion')}")
    print(f"  링크: {run['html_url']}")

    raw = api(f"https://api.github.com/repos/{REPO}/actions/runs/{run['id']}/logs", tok)
    info = parse_logs(raw)

    if info["auth"]:
        print(f"  인증: {info['auth']}")

    print("\n[sitemap]")
    for line in info["sitemap_submit"] or ["(기록 없음)"]:
        print("  " + line)

    print("\n[색인 상태]")
    urls = info.get("urls", [])
    if urls:
        import urllib.parse as _u
        for it in urls:
            mark = "OK  " if it["state"] == "INDEXING_ALLOWED" else "MISS"
            path = _u.unquote(it["url"].replace("https://a7420174.github.io/", ""))
            print(f"  [{mark}] {path[:58]}")
    for line in [x for x in info["index"] if "색인 허용" in x] or ["(요약 없음)"]:
        print("  " + line)

    if args.full and info["lines"]:
        print("\n[기타 로그]")
        for line in info["lines"][:30]:
            print("  " + line)

    print("\n※ 이 값은 위 실행 시점의 것이며, 로컬 GSC API 직접 조회가 아닙니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
