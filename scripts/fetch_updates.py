#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""자동 업데이트 수집기 (표준 라이브러리만 사용).

공개 집계 페이지를 예의 있게(순차 요청·간격·User-Agent·타임아웃·1회 재시도) 읽어
  * SHA-256 해시로 변경 여부를 감지하고
  * 구조화 스냅샷을 이전 실행과 비교해 '바뀐 행'만 data/latest_diff.json 에 기록한 뒤
  * (--no-build 가 아니면) scripts/build_site.py 를 실행해 dist/ 를 다시 빌드한다.

수집 대상 (공개 페이지, 로그인·결제 없음):
  1) https://ripkorea.com/statements/           — 학생총회 표결·일정·진행 현황 (R.I.P Korea)
  2) https://ripkorea.com/statements/records.json — 시국선언문 아카이브 목록 JSON
  3) https://desinger-leejunwon.github.io/campus-declaration-map-2026/ — 대학시국선언지도 갱신 시각

사용 예:
    python3 scripts/fetch_updates.py                # 1회 수집 → diff 기록 → 빌드
    python3 scripts/fetch_updates.py --dry-run      # 네트워크 없이 상태 파일만 확인
    python3 scripts/fetch_updates.py --no-build     # 수집·diff 만
    python3 scripts/fetch_updates.py --loop 6       # 6시간 간격 무한 반복 (로컬용)
    python3 scripts/fetch_updates.py --self-test    # 저장된 HTML 픽스처로 파서 점검
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from html import unescape
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
STATE_PATH = DATA_DIR / ".fetch_state.json"
DIFF_PATH = DATA_DIR / "latest_diff.json"
BUILD_SCRIPT = ROOT / "scripts" / "build_site.py"

KST = timezone(timedelta(hours=9))
USER_AGENT = "impeachment-dashboard-updater/1.0 (polite public-archive monitor; contact via repo)"
SOURCES = [
    ("ripkorea_statements", "https://ripkorea.com/statements/"),
    ("ripkorea_records", "https://ripkorea.com/statements/records.json"),
    ("declaration_map", "https://desinger-leejunwon.github.io/campus-declaration-map-2026/"),
]


def now_kst() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST")


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def fetch(url: str, timeout: int = 25, retries: int = 1) -> tuple[int, bytes]:
    """한 URL 을 예의 있게 가져온다(HTTP 200 만 성공으로 간주)."""
    last_err: Exception | None = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/json;q=0.9,*/*;q=0.5",
            "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.5",
        })
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = getattr(resp, "status", 200)
                body = resp.read()
                if status != 200:
                    raise urllib.error.HTTPError(url, status, "non-200", resp.headers, None)
                return status, body
        except Exception as e:  # noqa: BLE001
            last_err = e
            if attempt < retries:
                time.sleep(3)
    raise RuntimeError(f"요청 실패 {url}: {last_err}")


# ---------------------------------------------------------------------------
# HTML 파서 (정규식 기반 — 외부 의존성 없음)
# ---------------------------------------------------------------------------
def _section(html: str, section_id: str) -> str:
    i = html.find(f'id="{section_id}"')
    if i < 0:
        return ""
    j = html.find("</section>", i)
    return html[i:j if j > 0 else len(html)]


def _clean(s: str | None) -> str | None:
    if s is None:
        return None
    s = unescape(re.sub(r"<[^>]+>", "", s)).strip()
    return s or None


def parse_statements_html(html_text: str) -> dict:
    totals = {
        "schools": None,
        "documents": None,
    }
    m = re.search(r"<strong>(\d[\d,]*)\s*</strong>\s*<span>개 대학</span>", html_text)
    if m:
        totals["schools"] = int(m.group(1).replace(",", ""))
    m = re.search(r"<strong>(\d[\d,]*)\s*</strong>\s*<span>편의 선언문</span>", html_text)
    if m:
        totals["documents"] = int(m.group(1).replace(",", ""))

    assemblies: dict[str, dict] = {}
    sec = _section(html_text, "assembly-results")
    pat = re.compile(
        r'<span class="ya-date">([^<]+)</span>\s*<span>([^<]+?)\s*(?:<small>([^<]+)</small>)?\s*</span>\s*</span>'
        r'.*?<b>([^<]+)</b>\s*</span>\s*<span class="ya-status">([^<]+)</span>',
        re.S,
    )
    for m in pat.finditer(sec):
        date, name, campus, rate, status = (unescape(x).strip() if x else None for x in m.groups())
        key = f"{name} {campus}".strip() if campus else name
        assemblies[key] = {"date": date, "name": name, "campus": campus, "rate": rate, "status": status}

    schedule: dict[str, dict] = {}
    sec = _section(html_text, "assembly-schedule")
    pat = re.compile(
        r'<span class="ya-date">([^<]+)</span>\s*<span>([^<]+?)\s*(?:<small>([^<]+)</small>)?\s*</span>\s*</span>'
        r'\s*<span class="ya-time">([^<]+)</span>',
        re.S,
    )
    for m in pat.finditer(sec):
        date, name, campus, tm = (unescape(x).strip() if x else None for x in m.groups())
        key = f"{name} {campus}".strip() if campus else name
        schedule[key] = {"date": date, "name": name, "campus": campus, "time": tm}

    progress: dict[str, dict] = {}
    sec = _section(html_text, "assembly-progress")
    pat = re.compile(
        r'<span class="ya-name"><span>([^<]+?)\s*(?:<small>([^<]+)</small>)?\s*</span></span>\s*'
        r'<span class="ya-progress">([^<]+)</span>',
        re.S,
    )
    for m in pat.finditer(sec):
        name, campus, status = (unescape(x).strip() if x else None for x in m.groups())
        key = f"{name} {campus}".strip() if campus else name
        progress[key] = {"name": name, "campus": campus, "status": status}

    return {
        "totals": totals,
        "assemblies": assemblies,
        "schedule": schedule,
        "progress": progress,
    }


def parse_records_json(text: str) -> dict:
    recs = json.loads(text)
    if not isinstance(recs, list):
        raise ValueError("records.json 이 배열이 아닙니다")
    schools = {r.get("school") for r in recs if isinstance(r, dict) and r.get("school")}
    dates: dict[str, int] = {}
    for r in recs:
        d = str(r.get("date") or "")[:10]
        dates[d] = dates.get(d, 0) + 1
    return {"records": len(recs), "schools": len(schools), "by_date": dict(sorted(dates.items()))}


def parse_map_html(html_text: str) -> dict:
    m = re.search(r"최종 데이터 업데이트[\s\S]{0,400}?(\d{4}년\s*\d{1,2}월\s*\d{1,2}일\s*\d{2}:\d{2})", html_text)
    updated = re.sub(r"\s+", " ", m.group(1)).strip() if m else None
    m2 = re.search(r"og\.png\?v=(\d+)", html_text)
    return {"updated": updated, "og_version": m2.group(1) if m2 else None}


# ---------------------------------------------------------------------------
# 스냅샷 비교
# ---------------------------------------------------------------------------
def diff_dict(old: dict, new: dict) -> dict:
    added, removed, changed = [], [], []
    for k in new:
        if k not in old:
            added.append({"key": k, "new": new[k]})
        elif old[k] != new[k]:
            changed.append({"key": k, "old": old[k], "new": new[k]})
    for k in old:
        if k not in new:
            removed.append({"key": k, "old": old[k]})
    return {"added": added, "removed": removed, "changed": changed}


def diff_scalar(old: Any, new: Any) -> dict | None:
    if old != new:
        return {"from": old, "to": new}
    return None


def build_diff(old_snap: dict, new_snap: dict) -> tuple[dict, list[str]]:
    changes: dict[str, Any] = {}
    review: list[str] = []

    so = (old_snap.get("ripkorea_statements") or {})
    sn = (new_snap.get("ripkorea_statements") or {})
    if sn:
        st_changes: dict[str, Any] = {}
        for name in ("assemblies", "schedule", "progress"):
            d = diff_dict(so.get(name) or {}, sn.get(name) or {})
            if d["added"] or d["removed"] or d["changed"]:
                st_changes[name] = d
                for a in d["added"]:
                    review.append(f"[{name}] 추가: {a['key']} → {json.dumps(a['new'], ensure_ascii=False)}")
                for c in d["changed"]:
                    review.append(f"[{name}] 변경: {c['key']} — {json.dumps(c['old'], ensure_ascii=False)} → {json.dumps(c['new'], ensure_ascii=False)}")
                for r in d["removed"]:
                    review.append(f"[{name}] 삭제: {r['key']}")
        t = diff_scalar(so.get("totals"), sn.get("totals"))
        if t:
            st_changes["totals"] = t
            review.append(f"[totals] {json.dumps(t['from'], ensure_ascii=False)} → {json.dumps(t['to'], ensure_ascii=False)}")
        if st_changes:
            changes["ripkorea_statements"] = st_changes

    ro, rn = old_snap.get("ripkorea_records") or {}, new_snap.get("ripkorea_records") or {}
    if rn:
        rc = {}
        for k in ("records", "schools"):
            d = diff_scalar(ro.get(k), rn.get(k))
            if d:
                rc[k] = d
                review.append(f"[records] {k}: {d['from']} → {d['to']}")
        bd = diff_dict({str(k): v for k, v in (ro.get("by_date") or {}).items()},
                       {str(k): v for k, v in (rn.get("by_date") or {}).items()})
        if bd["added"] or bd["changed"] or bd["removed"]:
            rc["by_date"] = bd
        if rc:
            changes["ripkorea_records"] = rc

    mo, mn = old_snap.get("declaration_map") or {}, new_snap.get("declaration_map") or {}
    if mn:
        mc = {}
        for k in ("updated", "og_version"):
            d = diff_scalar(mo.get(k), mn.get(k))
            if d:
                mc[k] = d
                review.append(f"[map] {k}: {d['from']} → {d['to']}")
        if mc:
            changes["declaration_map"] = mc

    return changes, review


def load_state() -> dict:
    if STATE_PATH.exists():
        try:
            return json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    return {}


def save_json(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def collect(interval: float, verbose: bool) -> tuple[dict, dict, list[dict]]:
    new_snapshot: dict[str, Any] = {}
    meta: dict[str, Any] = {}
    checks: list[dict] = []
    for i, (key, url) in enumerate(SOURCES):
        if i:
            time.sleep(interval)  # 예의상 순차 요청 간격
        try:
            status, body = fetch(url)
            digest = sha256_bytes(body)
            text = body.decode("utf-8", errors="replace")
            if key == "ripkorea_statements":
                parsed = parse_statements_html(text)
            elif key == "ripkorea_records":
                parsed = parse_records_json(text)
            else:
                parsed = parse_map_html(text)
            new_snapshot[key] = parsed
            meta[key] = {"url": url, "status": status, "sha256": digest, "bytes": len(body)}
            checks.append({"key": key, "url": url, "status": status, "sha256": digest, "ok": True})
            if verbose:
                print(f"[fetch] {key}: OK {len(body):,} bytes sha256={digest[:12]}…")
        except Exception as e:  # noqa: BLE001
            checks.append({"key": key, "url": url, "ok": False, "error": str(e)})
            print(f"[fetch] {key}: FAILED — {e}", file=sys.stderr)
    return new_snapshot, meta, checks


def run_build() -> int:
    if not BUILD_SCRIPT.exists():
        print(f"[build] 빌더가 없습니다: {BUILD_SCRIPT}", file=sys.stderr)
        return 1
    proc = subprocess.run([sys.executable, str(BUILD_SCRIPT)], cwd=str(ROOT))
    return proc.returncode


def self_test() -> int:
    """저장된 픽스처로 파서만 점검 (네트워크 없음)."""
    fx = Path("/workspace/work/ripkorea/statements.html")
    if not fx.exists():
        print("[self-test] 픽스처가 없습니다: /workspace/work/ripkorea/statements.html")
        return 1
    parsed = parse_statements_html(fx.read_text(encoding="utf-8"))
    print("[self-test] totals:", parsed["totals"])
    print("[self-test] assemblies:", len(parsed["assemblies"]), "| schedule:", len(parsed["schedule"]), "| progress:", len(parsed["progress"]))
    ok = parsed["totals"]["schools"] == 178 and parsed["totals"]["documents"] == 420 \
        and len(parsed["assemblies"]) == 29 and len(parsed["schedule"]) == 86 and len(parsed["progress"]) == 40
    print("[self-test]", "PASS" if ok else "FAIL")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="대학별 현황판 자동 업데이트 수집기")
    ap.add_argument("--dry-run", action="store_true", help="네트워크 요청 없이 상태만 출력")
    ap.add_argument("--no-build", action="store_true", help="수집·diff 후 빌드 생략")
    ap.add_argument("--loop", type=float, default=0, metavar="HOURS", help="지정 시간(시간) 간격으로 반복")
    ap.add_argument("--interval", type=float, default=2.5, metavar="SEC", help="요청 간 간격(초, 기본 2.5)")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--self-test", action="store_true", help="저장된 HTML 픽스처로 파서 점검")
    args = ap.parse_args()

    if args.self_test:
        return self_test()

    state = load_state()
    if args.dry_run:
        print(f"[dry-run] 상태 파일: {STATE_PATH} ({'있음' if state else '없음'})")
        if state:
            print("마지막 확인:", state.get("last_run"))
            for k, v in (state.get("sources") or {}).items():
                print(f"  - {k}: sha256={str(v.get('sha256'))[:12]}… checked={v.get('checked_at')}")
        print("dry-run 이므로 네트워크 요청과 빌드를 하지 않았습니다.")
        return 0

    exit_code = 0
    while True:
        started = now_kst()
        new_snap, meta, checks = collect(args.interval, args.verbose)
        old_snap = state.get("snapshot") or {}
        ok_count = sum(1 for c in checks if c.get("ok"))
        if ok_count == 0:
            print("[error] 모든 수집원 요청이 실패했습니다. 상태를 바꾸지 않고 종료합니다.", file=sys.stderr)
            return 1

        changed_sources = []
        for k, m in meta.items():
            old_sha = ((state.get("sources") or {}).get(k) or {}).get("sha256")
            if old_sha != m["sha256"]:
                changed_sources.append(k)

        baseline = not bool(old_snap)
        if baseline:
            changes, review = {}, []
        else:
            changes, review = build_diff(old_snap, new_snap)
        has_changes = bool(changed_sources) and not baseline

        diff_doc = {
            "generated_at": started,
            "baseline_created": baseline,
            "has_changes": has_changes,
            "changed_sources": changed_sources,
            "checks": checks,
            "review_needed": review,
            "changes": changes,
            "note": "변경된 행만 review_needed 에 나열됩니다. 전체 스냅샷은 data/.fetch_state.json 에 있습니다.",
        }
        save_json(DIFF_PATH, diff_doc)

        # 스냅샷은 성공한 수집원만 반영(실패 시 이전 값 유지)
        merged_snap = dict(old_snap)
        merged_snap.update(new_snap)
        merged_sources = dict(state.get("sources") or {})
        for k, m in meta.items():
            merged_sources[k] = {**m, "checked_at": started}
        save_json(STATE_PATH, {
            "last_run": started,
            "sources": merged_sources,
            "snapshot": merged_snap,
        })

        print("=" * 62)
        print(f"업데이트 확인 {started}")
        print(f"수집 성공 {ok_count}/{len(SOURCES)} · 기준선 생성={baseline} · 변경 소스={changed_sources or '없음'}")
        if review:
            print(f"검토 필요 항목 {len(review)}건:")
            for line in review[:40]:
                print("  -", line)
            if len(review) > 40:
                print(f"  … 외 {len(review) - 40}건 (data/latest_diff.json)")
        else:
            print("구조화 스냅샷에 변경된 행이 없습니다.")
        st = new_snap.get("ripkorea_statements") or {}
        if st.get("totals"):
            print(f"R.I.P Korea: {st['totals'].get('schools')}개 대학 · {st['totals'].get('documents')}편 · "
                  f"총회의결 {len(st.get('assemblies') or {})} · 예정 {len(st.get('schedule') or {})} · 진행 {len(st.get('progress') or {})}")
        mp = new_snap.get("declaration_map") or {}
        if mp.get("updated"):
            print(f"대학시국선언지도 갱신: {mp['updated']}")
        print(f"diff 기록: {DIFF_PATH}")

        if not args.no_build:
            rc = run_build()
            if rc != 0:
                print(f"[build] build_site.py 실패 (exit {rc})", file=sys.stderr)
                exit_code = rc
            else:
                print("[build] dist 재빌드 완료")

        if args.loop and args.loop > 0:
            print(f"[loop] {args.loop}시간 후 다시 확인합니다…")
            time.sleep(args.loop * 3600)
        else:
            break
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
