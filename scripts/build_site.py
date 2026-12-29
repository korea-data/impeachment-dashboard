#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""조희대 대법원장 탄핵소추 관련 대학별 현황판 — 정적 사이트 빌더.

  data/universities.json   (기본 데이터: 총회의결·진행현황·예정 일정·설문·집계)
+ data/external_muse.json  (외부(Muse) 보강 기록 — 있으면 id 기준으로 자동 병합)
  → dist/index.html         (단일 파일 인터랙티브 대시보드, 외부 CDN 없음)
  → dist/tistory_embed.html (티스토리 붙여넣기용 경량 스니펫)
  → dist/tistory_post.md    (tistory/post_template.md 를 채운 게시글 초안)

사용 예:
    python3 scripts/build_site.py
    python3 scripts/build_site.py --dashboard-url https://내아이디.github.io/impeachment-dashboard/
    python3 scripts/build_site.py --out dist/preview.html --no-tistory

병합 규칙:
  * external_muse.json 의 id 가 data/universities.json 에 이미 있으면 새 행을 만들지 않고
    같은 id 레코드에 null 이 아닌 필드만 덮어쓴다(중복 행 방지).
  * 이미 존재하는 id 와 충돌하는 외부 기록은 호출자가 미리 비충돌 id(예: yonsei-petition)로
    바꾸어 두는 것이 원칙이며, 빌더는 충돌 시 조용히 중복 추가하지 않는다.
  * 빌더는 입력 JSON 파일을 절대 수정하지 않으므로 몇 번을 실행해도 결과는 같다(멱등).
"""
from __future__ import annotations

import argparse
import html
import json
import sys
from collections import Counter, defaultdict
from datetime import date as date_cls, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DATA_SEED = ROOT / "data" / "universities.json"
DATA_MUSE = ROOT / "data" / "external_muse.json"
DIST_DIR = ROOT / "dist"
TISTORY_TEMPLATE = ROOT / "tistory" / "post_template.md"

DEFAULT_DASHBOARD_URL = "https://YOUR-GITHUB-USERNAME.github.io/impeachment-dashboard/"
KST = timezone(timedelta(hours=9))

STAGES = ["총회의결", "의견취합", "시국선언", "연서명", "미진행"]
STAGE_CLASS = {"총회의결": "vote", "의견취합": "survey", "시국선언": "decl", "연서명": "sign", "미진행": "none"}
SOURCE_TYPE_LABEL = {"instagram": "공식 인스타그램", "news": "언론·방송", "survey": "설문", "aggregator": "집계·현황"}
SIDE_CLASS = {"비판·우려": "crit", "찬성·촉구": "pro", "기타·절차": "proc"}
WEEKDAY_KR = ["월", "화", "수", "목", "금", "토", "일"]


def esc(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as fp:
        return json.load(fp)


# ---------------------------------------------------------------------------
# 데이터 병합·정규화
# ---------------------------------------------------------------------------
def classify_side(rec: dict) -> str:
    """레코드의 입장 방향(중립적 분류). 데이터에 명시된 side 를 우선 사용."""
    if rec.get("side") in SIDE_CLASS:
        return rec["side"]
    label = rec.get("stance_label") or ""
    if any(k in label for k in ("탄핵 찬성", "파면 촉구", "찬성·파면", "공동행동")):
        return "찬성·촉구"
    if "규탄" in label or "반대 입장" in label or "입장문" in label:
        return "비판·우려"
    return "기타·절차"


def normalize(rec: dict, origin: str, last_checked: str) -> dict:
    r = dict(rec)
    r.setdefault("campus", None)
    r.setdefault("stage", None)
    r.setdefault("order_rank", None)
    r.setdefault("votes", None)
    r.setdefault("attendance", None)
    r.setdefault("sub_motions", [])
    r.setdefault("survey", None)
    r.setdefault("has_counter_movement", False)
    r.setdefault("counter_note", None)
    r.setdefault("notes", None)
    r.setdefault("sources", [])
    r.setdefault("last_checked", last_checked)
    r["_origin"] = origin
    r["side"] = classify_side(r)
    r["side_class"] = SIDE_CLASS.get(r["side"], "proc")
    r["stage_class"] = STAGE_CLASS.get(r["stage"], "none")
    return r


def merge_data(seed: dict, muse: list) -> tuple[list[dict], dict]:
    meta = seed.get("meta", {})
    last_checked = meta.get("last_checked", "")
    records: list[dict] = []
    by_id: dict[str, dict] = {}
    merged_from_muse = 0
    skipped_dupes = 0

    for rec in seed.get("universities", []):
        r = normalize(rec, "seed", last_checked)
        records.append(r)
        by_id[r["id"]] = r

    def sig(r: dict) -> tuple:
        return (r.get("name"), str(r.get("date"))[:10], r.get("stage"), r.get("stance_label"))

    existing_sigs = {sig(r) for r in records}
    seen_external_ids: set[str] = set()
    for m in muse or []:
        mid = m.get("id")
        if not mid or mid in seen_external_ids:
            skipped_dupes += 1
            continue
        seen_external_ids.add(mid)
        if mid in by_id:
            # 같은 id: 새 행을 추가하지 않고 비-null 필드만 보강 (중복 방지)
            tgt = by_id[mid]
            for k, v in m.items():
                if v is not None and k not in ("votes",):
                    tgt[k] = v
            tgt["_origin"] = "seed+muse"
            tgt["side"] = classify_side(tgt)
            tgt["side_class"] = SIDE_CLASS.get(tgt["side"], "proc")
            continue
        if sig(m) in existing_sigs:
            skipped_dupes += 1
            continue
        r = normalize(m, "muse", last_checked)
        records.append(r)
        by_id[r["id"]] = r
        existing_sigs.add(sig(r))
        merged_from_muse += 1

    # 공존(병존) 여부 계산 — 같은 학교(같은 이름 + 캠퍼스 호환)의 다른 방향 기록 존재 여부
    # 캠퍼스가 둘 다 적혀 있고 다르면(예: 전남대 광주캠퍼스 vs 여수캠퍼스) 별개로 본다.
    by_name: dict[str, list[dict]] = defaultdict(list)
    for r in records:
        by_name[r["name"]].append(r)

    def _campus_ok(a, b) -> bool:
        return a is None or b is None or a == b

    for i, r in enumerate(records):
        side = r["side"]
        coex = bool(r.get("has_counter_movement"))
        if not coex and side in ("찬성·촉구", "비판·우려"):
            other = "찬성·촉구" if side == "비판·우려" else "비판·우려"
            for o in by_name[r["name"]]:
                if o is r or o["side"] != other:
                    continue
                if _campus_ok(r.get("campus"), o.get("campus")):
                    coex = True
                    break
        r["coexists"] = coex
        r["_seq"] = i

    info = {
        "seed_count": len(seed.get("universities", [])),
        "muse_input": len(muse or []),
        "muse_merged": merged_from_muse,
        "muse_dupes_skipped": skipped_dupes,
        "merged_total": len(records),
    }
    return records, info


def compute_stats(records: list[dict], seed: dict, meta: dict) -> dict:
    stage_counts = Counter(r["stage"] for r in records)
    region_counts = Counter(r["region"] for r in records)
    pro_records = [r for r in records if r["side"] == "찬성·촉구"]
    pro_universities = sorted({r["name"] for r in pro_records})
    coexisting = sorted({r["name"] for r in records if r.get("coexists")})
    assemblies = [r for r in records if r["stage"] == "총회의결" and r.get("votes")]
    pcts = [a["votes"].get("for_pct") for a in assemblies if isinstance(a["votes"].get("for_pct"), (int, float))]
    first = min(assemblies, key=lambda r: r.get("order_rank") or 999) if assemblies else None
    last = max(assemblies, key=lambda r: r.get("order_rank") or 0) if assemblies else None
    scheduled = seed.get("scheduled_assemblies", [])
    sched_by_date = Counter(s["date"] for s in scheduled)
    return {
        "total_records": len(records),
        "assemblies": len(assemblies),
        "stage_counts": {s: stage_counts.get(s, 0) for s in STAGES},
        "region_counts": dict(region_counts),
        "pro_records": len(pro_records),
        "pro_universities": pro_universities,
        "coexisting_universities": coexisting,
        "avg_for_pct": round(sum(pcts) / len(pcts), 1) if pcts else None,
        "first_assembly": {"name": first["name"], "campus": first.get("campus"), "date": first["date"],
                           "id": first["id"]} if first else None,
        "last_assembly": {"name": last["name"], "campus": last.get("campus"), "date": last["date"],
                          "id": last["id"]} if last else None,
        "scheduled_total": len(scheduled),
        "scheduled_by_date": dict(sorted(sched_by_date.items())),
        "muse_merged": sum(1 for r in records if r["_origin"] in ("muse", "seed+muse")),
    }


# ---------------------------------------------------------------------------
# 공통 HTML 조각 (Python 렌더 = 초기 화면 / 검색엔진 대비)
# ---------------------------------------------------------------------------
def fmt_date(d: str) -> str:
    return (d or "").replace("-", ".")


def source_items(sources: list[dict]) -> str:
    out = []
    for s in sources:
        t = s.get("type", "news")
        out.append(
            f'<li><span class="stype t-{esc(t)}">{esc(SOURCE_TYPE_LABEL.get(t, t))}</span>'
            f'<a href="{esc(s.get("url"))}" target="_blank" rel="noopener noreferrer">{esc(s.get("label"))}</a></li>'
        )
    return "".join(out)


def votes_html(votes: dict) -> str:
    if not votes:
        return ""
    total = votes.get("total")
    parts = {k: votes.get(k) for k in ("for", "against", "abstain", "invalid")}
    known = {k: v for k, v in parts.items() if isinstance(v, int)}
    denom = total if isinstance(total, int) and total > 0 else (sum(known.values()) if known else 0)
    if denom <= 0:
        return ""
    segs = []
    for key, cls in (("for", "for"), ("against", "against"), ("abstain", "abstain"), ("invalid", "invalid")):
        v = parts.get(key)
        if isinstance(v, int):
            pct = v / denom * 100
            if pct > 0:
                segs.append(f'<span class="seg {cls}" style="width:{pct:.2f}%" title="{cls} {v}"></span>')
    known_sum = sum(known.values())
    rest = denom - known_sum
    if rest > 0:
        segs.append(f'<span class="seg unk" style="width:{rest / denom * 100:.2f}%" title="미확인 {rest}"></span>')
    pct_txt = votes.get("for_pct")
    pct_show = f"{pct_txt}%" if isinstance(pct_txt, (int, float)) else "미확인"
    quorum = votes.get("quorum")
    agenda = votes.get("agenda")
    legend = [
        f'<span><i class="d for"></i>찬성 <b>{parts["for"] if isinstance(parts["for"], int) else "—"}</b></span>',
        f'<span><i class="d against"></i>반대 <b>{parts["against"] if isinstance(parts["against"], int) else "—"}</b></span>',
        f'<span><i class="d abstain"></i>기권 <b>{parts["abstain"] if isinstance(parts["abstain"], int) else "—"}</b></span>',
        f'<span><i class="d invalid"></i>무효 <b>{parts["invalid"] if isinstance(parts["invalid"], int) else "—"}</b></span>',
        f'<span>정족수 <b>{quorum if isinstance(quorum, int) else "—"}</b></span>',
    ]
    aria = f'안건: {agenda or ""} — 총 {total if total else denom}표 중 찬성 {parts.get("for")}표 ({pct_show})'
    agenda_html = f'<div class="agenda"><span>안건</span> {esc(agenda)}</div>' if agenda else ""
    out = (
        f'<div class="votes" aria-label="{esc(aria)}">'
        f'<div class="vote-top"><span class="pct"><b>찬성 {esc(pct_show)}</b></span>'
        f'<span class="total">총 {esc(total if total is not None else denom)}표</span></div>'
        f'<div class="bar" role="img" aria-label="{esc(aria)}">{"".join(segs)}</div>'
        f'<div class="vlegend">{"".join(legend)}</div>'
        f'{agenda_html}'
        f'</div>'
    )
    return out


def attendance_line(rec: dict) -> str:
    bits = []
    if isinstance(rec.get("attendance"), int):
        bits.append(f'재석·참석 <b>{rec["attendance"]:,}명</b>')
    v = rec.get("votes") or {}
    if isinstance(v.get("quorum"), int):
        bits.append(f'개회 정족수 <b>{v["quorum"]:,}명</b>')
    return f'<div class="attendance">{" · ".join(bits)}</div>' if bits else ""


def submotions_html(rec: dict) -> str:
    subs = rec.get("sub_motions") or []
    if not subs:
        return ""
    items = []
    for s in subs:
        bits = []
        if isinstance(s.get("total"), int):
            bits.append(f'총 {s["total"]:,}표')
        if isinstance(s.get("for"), int):
            bits.append(f'찬성 {s["for"]:,}')
        if isinstance(s.get("against"), int):
            bits.append(f'반대 {s["against"]:,}')
        if isinstance(s.get("abstain"), int):
            bits.append(f'기권 {s["abstain"]:,}')
        if isinstance(s.get("invalid"), int):
            bits.append(f'무효 {s["invalid"]:,}')
        res = s.get("result")
        res_html = f'<b class="sm-res {("pass" if res == "가결" else "fail")}">{esc(res)}</b> ' if res else ""
        items.append(f'<li><span>{esc(s.get("agenda"))}</span><span class="sm-n">{res_html}{esc(" · ".join(bits))}</span></li>')
    return f'<div class="submotions"><div class="sm-title">별도 안건</div><ul>{"".join(items)}</ul></div>'


def survey_html(rec: dict) -> str:
    sv = rec.get("survey")
    if not sv:
        return ""
    bits = []
    if isinstance(sv.get("participants"), int):
        bits.append(f'참여 {sv["participants"]:,}명')
    summary = sv.get("summary") or ""
    url = sv.get("url")
    link = f' <a href="{esc(url)}" target="_blank" rel="noopener noreferrer">설문 링크 ↗</a>' if url else ""
    body = " · ".join(bits + ([summary] if summary else []))
    label = "설문·의견수렴" if any(k in (summary or "") for k in ("설문", "의견", "조사", "총의")) else "요약·참여 현황"
    return f'<div class="survey"><span class="k">{label}</span> {esc(body)}{link}</div>'


def card_html(rec: dict) -> str:
    sc = rec.get("stage_class", "none")
    side_cls = rec.get("side_class", "proc")
    badges = [f'<span class="badge stage-{sc}">{esc(rec.get("stage"))}</span>',
              f'<span class="badge side-{side_cls}">{esc(rec.get("side"))}</span>']
    if rec.get("order_rank"):
        badges.append(f'<span class="badge rank">총회의결 #{rec["order_rank"]}</span>')
    if rec.get("coexists"):
        badges.append('<span class="badge coex">양측 움직임 병존</span>')
    if rec.get("_origin") in ("muse", "seed+muse"):
        badges.append('<span class="badge muse">외부(Muse) 보강</span>')
    campus = f' <small>{esc(rec.get("campus"))}</small>' if rec.get("campus") else ""
    rank_cls = " card-coex" if rec.get("coexists") else ""
    parts = [
        f'<article class="card{rank_cls}" id="rec-{esc(rec["id"])}" data-id="{esc(rec["id"])}">',
        f'<div class="card-head"><div class="badges">{"".join(badges)}</div>'
        f'<time class="date">{esc(fmt_date(rec.get("date", "")))}</time></div>',
        f'<h3 class="name">{esc(rec.get("name"))}{campus}</h3>',
        f'<div class="meta-line">{esc(rec.get("region"))} · {esc(rec.get("side"))}</div>',
        f'<p class="stance">{esc(rec.get("stance_label"))}</p>',
        votes_html(rec.get("votes")) if rec.get("votes") else "",
        attendance_line(rec),
        survey_html(rec),
        f'<div class="counter-note"><b>병존 움직임</b> {esc(rec.get("counter_note"))}</div>' if rec.get("counter_note") else "",
        submotions_html(rec),
        f'<p class="notes">{esc(rec.get("notes"))}</p>' if rec.get("notes") else "",
        f'<details class="src"><summary>출처 {len(rec.get("sources") or [])}건 · 마지막 확인 {esc(rec.get("last_checked"))}</summary>'
        f'<ul>{source_items(rec.get("sources") or [])}</ul></details>',
        '</article>',
    ]
    return "".join(p for p in parts if p)


def kpi_html(stats: dict, seed: dict) -> str:
    ag = seed.get("aggregates", {})
    dm = ag.get("declaration_map", {})
    nat = (seed.get("surveys") or {}).get("national", {})
    first, last = stats.get("first_assembly"), stats.get("last_assembly")
    today = "2026-12-28"
    cards = [
        ("k1", f'{stats["assemblies"]}', "총회의결 대학",
         f'{fmt_date(first["date"])[5:10] if first else ""} {esc(first["name"]) if first else ""} → '
         f'{fmt_date(last["date"])[5:10] if last else ""} {esc(last["name"]) if last else ""} · 평균 찬성률 {stats["avg_for_pct"]}%'),
        ("k2", f'{stats["stage_counts"]["의견취합"]}', "의견취합·설문 진행", 
         f'전국 대학생 총의조사 응답 {nat.get("participants", 0):,}명 중 {nat.get("oppose_impeachment_pct", "")}%가 탄핵소추 반대(조사 주최 측 집계)'),
        ("k3", f'{dm.get("schools_with_declarations", "—")}개교', "시국선언 확인 대학 (대학시국선언지도)",
         f'선언 {dm.get("declarations_excluding_anonymous", "—")}건(익명 제외) · '
         f'비판·우려 {dm.get("by_stance", {}).get("비판·우려", "—")} / 지지 {dm.get("by_stance", {}).get("지지", "—")} / 그 밖 {dm.get("by_stance", {}).get("그 밖", "—")} · {esc(dm.get("updated", ""))}'),
        ("k4", f'{stats["pro_records"]}건', "찬성·별도 연서명·시국선언 기록",
         f'찬성·촉구 기록 보유 대학 {len(stats["pro_universities"])}곳 · 총회의결과 병존하는 대학 {len(stats["coexisting_universities"])}곳'),
        ("k5", f'{stats["scheduled_total"]}곳', "학생총회 예정",
         f'12/28(월) {stats["scheduled_by_date"].get(today, 0)}곳 · 12/29 {stats["scheduled_by_date"].get("2026-12-29", 0)}곳 · 12/30 {stats["scheduled_by_date"].get("2026-12-30", 0)}곳 · 12/31 이후 '
         f'{stats["scheduled_total"] - sum(v for k, v in stats["scheduled_by_date"].items() if k <= "2026-12-30")}곳'),
        ("k6", "08:44", "마지막 확인 (2026-12-28 KST)",
         'R.I.P Korea 학생총회 표결·일정·진행 현황 08:44 · 대학시국선언지도 08:25 · 시국선언문 아카이브 09:56'),
    ]
    out = []
    for cls, num, lab, sub in cards:
        out.append(f'<div class="kpi {cls}"><div class="kpi-num">{num}</div><div class="kpi-lab">{lab}</div><div class="kpi-sub">{sub}</div></div>')
    return '<div class="kpi-grid">' + "".join(out) + "</div>"


def sort_key(r: dict) -> tuple:
    """날짜(YYYY-MM-DD) → 시각(없으면 99:99로 뒤) → 총회의결 순서 → 원본 순서."""
    d = str(r.get("date") or "")
    day = d[:10]
    tm = d[11:16] if len(d) > 10 else "99:99"
    return (day, tm, r.get("order_rank") or 99, r.get("_seq", 0))


def timeline_html(records: list[dict]) -> str:
    ordered = sorted(records, key=sort_key)
    by_day: dict[str, list[dict]] = defaultdict(list)
    for r in ordered:
        by_day[str(r.get("date"))[:10]].append(r)
    out = []
    for day, rows in sorted(by_day.items()):
        try:
            d = date_cls.fromisoformat(day)
            label = f"{d.month}월 {d.day}일 ({WEEKDAY_KR[d.weekday()]})"
        except ValueError:
            label = day
        chips = []
        for r in rows:
            tm = str(r.get("date"))[11:16] if len(str(r.get("date"))) > 10 else ""
            sc = r.get("stage_class", "none")
            side_cls = r.get("side_class", "proc")
            tag = r.get("stage")
            if r.get("order_rank"):
                tag = f'총회의결 #{r["order_rank"]}'
            name = r["name"] + (f' <span class="chip-camp">{esc(r["campus"])}</span>' if r.get("campus") else "")
            chips.append(
                f'<button type="button" class="tl-chip {side_cls} s-{sc}" data-goto="{esc(r["id"])}" '
                f'data-region="{esc(r["region"])}">'
                f'<span class="tl-t">{esc(tm or "—")}</span>'
                f'<span class="tl-name">{name}</span>'
                f'<span class="tl-tag">{esc(tag)}</span></button>'
            )
        out.append(
            f'<div class="tl-day" data-date="{esc(day)}"><h3 class="tl-date">{esc(label)}'
            f'<small>{len(rows)}건</small></h3><div class="tl-items">{"".join(chips)}</div></div>'
        )
    return '<div class="timeline">' + "".join(out) + "</div>"


def schedule_html(scheduled: list[dict]) -> str:
    by_day: dict[str, list[dict]] = defaultdict(list)
    for s in scheduled:
        by_day[s["date"]].append(s)
    out = []
    for day, rows in sorted(by_day.items()):
        try:
            d = date_cls.fromisoformat(day)
            label = f"{d.month}월 {d.day}일 ({WEEKDAY_KR[d.weekday()]})"
        except ValueError:
            label = day
        lis = []
        for s in rows:
            nm = s["name"] + (f' <small>{esc(s["campus"])}</small>' if s.get("campus") else "")
            src = " ".join(
                f'<a href="{esc(l["url"])}" target="_blank" rel="noopener noreferrer">{esc(l["label"])} ↗</a>'
                for l in s.get("sources", []) if l.get("url") != "https://ripkorea.com/statements/"
            )
            lis.append(
                f'<li class="sched-item" data-region="{esc(s["region"])}" data-date="{esc(s["date"])}" '
                f'data-search="{esc((s["name"] + " " + (s.get("campus") or "") + " " + s["region"] + " " + (s.get("summary") or "")).lower())}">'
                f'<span class="sched-time">{esc(s.get("time") or "—")}</span>'
                f'<div class="sched-body"><div class="sched-name">{nm} <span class="reg-pill">{esc(s["region"])}</span></div>'
                f'<p>{esc(s.get("summary"))}</p>'
                f'<div class="sched-src">{src}</div></div></li>'
            )
        out.append(
            f'<div class="sched-day" data-date="{esc(day)}"><h3>{esc(label)} <span class="sched-count">{len(rows)}곳</span></h3>'
            f'<ul class="sched-list">{"".join(lis)}</ul></div>'
        )
    return "".join(out)


def surveys_html(surveys: dict) -> str:
    nat = surveys.get("national", {})
    gac = surveys.get("gachon_global", {})
    rows = []
    for c in surveys.get("campus_surveys", []):
        links = []
        if c.get("result_url"):
            links.append(f'<a href="{esc(c["result_url"])}" target="_blank" rel="noopener noreferrer">결과</a>')
        if c.get("notice_url"):
            links.append(f'<a href="{esc(c["notice_url"])}" target="_blank" rel="noopener noreferrer">공지</a>')
        if c.get("form_url"):
            links.append(f'<a href="{esc(c["form_url"])}" target="_blank" rel="noopener noreferrer">설문지</a>')
        if c.get("report_url"):
            links.append(f'<a href="{esc(c["report_url"])}" target="_blank" rel="noopener noreferrer">보도</a>')
        res = esc(c.get("result_summary") or "결과 수치 미확인")
        rows.append(f'<tr><td>{esc(c["school"])}</td><td>{res}</td><td>{" · ".join(links)}</td></tr>')

    def src_list(srcs):
        return "".join(
            f'<a class="src-chip" href="{esc(s["url"])}" target="_blank" rel="noopener noreferrer">{esc(s["label"])} ↗</a>'
            for s in srcs
        )

    return (
        '<div class="survey-cards">'
        f'<div class="survey-card"><div class="eyebrow">전국 조사 · 24개교 참여</div><h3>{esc(nat.get("title"))}</h3>'
        f'<p class="muted">{esc(nat.get("organizer"))} · {esc(nat.get("period"))} · 확인 {esc(nat.get("checked"))}</p>'
        f'<div class="survey-nums"><div><b>{nat.get("participants", 0):,}</b><span>응답</span></div>'
        f'<div><b>{nat.get("oppose_impeachment_pct")}%</b><span>탄핵소추 반대</span></div>'
        f'<div><b>{nat.get("state_opposition_required_pct")}%</b><span>대학 차원 반대 입장 표명 필요</span></div></div>'
        f'<p>{esc(nat.get("summary"))}</p>'
        f'<p class="steps">{" → ".join(esc(s) for s in nat.get("steps", []))}</p>'
        f'<div class="src-row">{src_list(nat.get("sources", []))}</div></div>'
        f'<div class="survey-card"><div class="eyebrow">단일 대학 · 총학생회 자체 설문</div><h3>{esc(gac.get("title"))}</h3>'
        f'<p class="muted">{esc(gac.get("organizer"))} · {esc(gac.get("period"))} · 설문 종료</p>'
        f'<div class="survey-nums"><div><b>{gac.get("participants", 0):,}</b><span>응답</span></div>'
        f'<div><b>{gac.get("oppose_impeachment_pct")}%</b><span>탄핵소추안 가결 반대</span></div>'
        f'<div><b>{gac.get("assembly_needed_pct")}%</b><span>학생총회 개최 필요</span></div></div>'
        f'<p>{esc(gac.get("summary"))}</p>'
        f'<div class="src-row">{src_list(gac.get("sources", []))}</div></div>'
        '</div>'
        '<details class="survey-table-wrap"><summary>대학별 총의조사 참여 24개교 설문 현황 펼치기</summary>'
        '<table class="survey-table"><thead><tr><th>대학</th><th>공표된 결과·요약</th><th>링크</th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table></details>'
    )


def aggregates_html(agg: dict, records: list[dict]) -> str:
    dm = agg.get("declaration_map", {})
    rep = agg.get("declaration_map_reported_1220", {})
    rip = agg.get("ripkorea_archive", {})
    others = agg.get("other_movements", [])
    oth = "".join(
        f'<li><b>{esc(o["title"])}</b> <span class="muted">{esc(o["date"])} · {esc(o["region"])}</span><br>'
        f'{esc(o["summary"])} <a href="{esc(o["sources"][0]["url"])}" target="_blank" rel="noopener noreferrer">출처 ↗</a></li>'
        for o in others if o.get("sources")
    )
    bs = dm.get("by_stance", {})
    bs2 = rep.get("by_stance", {})
    return (
        '<div class="agg-grid">'
        f'<div class="agg"><div class="eyebrow">대학시국선언지도 · {esc(dm.get("updated"))}</div>'
        f'<h3>선언 확인 대학 <b>{dm.get("schools_with_declarations")}</b>곳 · 선언 <b>{dm.get("declarations_excluding_anonymous")}</b>건</h3>'
        f'<p>입장별: 탄핵소추 비판·우려 <b>{bs.get("비판·우려")}</b> · 지지 <b>{bs.get("지지")}</b> · 그 밖의 입장 <b>{bs.get("그 밖")}</b><br>'
        f'총회 성사 <b>{dm.get("assemblies_held_schools")}</b>곳 · 총회 예정 <b>{dm.get("assemblies_scheduled_schools")}</b>곳</p>'
        f'<p class="muted">{esc(dm.get("note"))}</p>'
        f'<a class="src-chip" href="{esc(dm.get("url"))}" target="_blank" rel="noopener noreferrer">대학시국선언지도 ↗</a></div>'
        f'<div class="agg"><div class="eyebrow">보도 기준 · 노컷뉴스 2026-12-21 05:00</div>'
        f'<h3>{rep.get("schools")}개교 · 시국선언 {rep.get("declarations")}건</h3>'
        f'<p>탄핵소추 비판·우려 <b>{bs2.get("비판·우려")}</b>건({rep.get("by_stance_pct", {}).get("비판·우려")}%) · 지지 <b>{bs2.get("지지")}</b>건({rep.get("by_stance_pct", {}).get("지지")}%) · 기타 <b>{bs2.get("그 밖")}</b>건({rep.get("by_stance_pct", {}).get("그 밖")}%)</p>'
        f'<p class="muted">발표 주체: 총학생회·중앙운영위원회 130 · 학생 개인 110 · 학생 일동·단체 45 · 단과대 21 · 학과 12 · 대학 간 공동 9 (익명 제외). 개인 명의 선언이 3분의 1을 넘음.</p>'
        f'<a class="src-chip" href="{esc(rep.get("url"))}" target="_blank" rel="noopener noreferrer">노컷뉴스 보도 ↗</a></div>'
        f'<div class="agg"><div class="eyebrow">R.I.P Korea 시국선언문 아카이브 · {esc(rip.get("updated"))}</div>'
        f'<h3>{rip.get("schools")}개 대학 · 원문 {rip.get("documents")}편</h3>'
        f'<p class="muted">{esc(rip.get("note"))}</p>'
        f'<a class="src-chip" href="{esc(rip.get("url"))}" target="_blank" rel="noopener noreferrer">R.I.P Korea 시국선언문 아카이브 ↗</a></div>'
        f'<div class="agg"><div class="eyebrow">그 밖의 대학가 움직임 (찬성·파면 촉구)</div><ul class="other-list">{oth}</ul></div>'
        '</div>'
    )


def static_assembly_table(records: list[dict]) -> str:
    rows = [r for r in records if r["stage"] == "총회의결"]
    rows.sort(key=lambda r: r.get("order_rank") or 999)
    trs = []
    for r in rows:
        v = r.get("votes") or {}
        trs.append(
            f'<tr><td>{r.get("order_rank")}</td><td>{esc(fmt_date(r.get("date")))}</td>'
            f'<td>{esc(r["name"])}{(" " + esc(r["campus"])) if r.get("campus") else ""}</td><td>{esc(r["region"])}</td>'
            f'<td>{esc(r.get("stance_label"))}</td><td class="num">{v.get("for", "—")}</td><td class="num">{v.get("against", "—")}</td>'
            f'<td class="num">{v.get("abstain", "—")}</td><td class="num">{v.get("invalid", "—")}</td><td class="num">{v.get("for_pct", "—")}%</td></tr>'
        )
    return (
        '<table class="static-table"><thead><tr><th>순서</th><th>날짜</th><th>대학</th><th>지역</th><th>안건(의결)</th>'
        '<th>찬성</th><th>반대</th><th>기권</th><th>무효</th><th>찬성률</th></tr></thead>'
        f'<tbody>{"".join(trs)}</tbody></table>'
    )


def region_noscript_table(seed: dict, records: list[dict]) -> str:
    rows = []
    for g in seed.get("regions", []):
        rs = [r for r in records if r["region"] == g["name"]]
        rows.append(
            f'<tr><td>{esc(g["name"])}</td><td class="num">{len(rs)}</td>'
            f'<td class="num">{sum(1 for r in rs if r["stage"] == "총회의결")}</td>'
            f'<td class="num">{sum(1 for r in rs if r["stage"] == "의견취합")}</td>'
            f'<td class="num">{sum(1 for r in rs if r["stage"] == "시국선언")}</td>'
            f'<td class="num">{sum(1 for r in rs if r["stage"] == "연서명")}</td></tr>'
        )
    return (
        '<table class="static-table"><thead><tr><th>지역</th><th>전체</th><th>총회의결</th><th>의견취합</th><th>시국선언</th><th>연서명</th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table>'
    )


# ---------------------------------------------------------------------------
# index.html 템플릿
# ---------------------------------------------------------------------------
INDEX_TEMPLATE = r"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>@@TITLE@@</title>
<meta name="description" content="@@DESCRIPTION@@">
<meta name="robots" content="index,follow">
<style>
:root{
  --bg:#f4f6f9; --panel:#ffffff; --ink:#0f172a; --muted:#5b6779; --line:#dfe5ec; --line2:#edf1f5;
  --accent:#1e3a8a; --accent-soft:#e8eefb;
  --vote:#4338ca; --vote-soft:#eceafe; --survey:#0e7490; --survey-soft:#e0f3f7;
  --decl:#b45309; --decl-soft:#fdf0dc; --sign:#15803d; --sign-soft:#e2f5e9; --none:#64748b; --none-soft:#eef1f5;
  --crit:#334155; --pro:#be185d; --pro-soft:#fde7f0; --proc:#0f766e;
  --radius:12px; --shadow:0 1px 2px rgba(15,23,42,.06),0 4px 14px rgba(15,23,42,.05);
}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;background:var(--bg);color:var(--ink);font-family:-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Pretendard","Noto Sans KR","Malgun Gothic","Segoe UI",sans-serif;line-height:1.55;font-size:15px;-webkit-text-size-adjust:100%}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
.wrap{max-width:1180px;margin:0 auto;padding:0 18px}
header.top{background:linear-gradient(180deg,#0f1d3f 0%,#1b2f63 100%);color:#fff;padding:26px 0 20px}
header.top .eyebrow{color:#b8c7ee}
header.top h1{margin:6px 0 8px;font-size:clamp(22px,3.6vw,34px);line-height:1.25;letter-spacing:-.02em}
header.top p.sub{margin:0;color:#c7d3f2;font-size:14px}
.chips-top{margin-top:12px;display:flex;flex-wrap:wrap;gap:8px}
.chips-top .chip{background:rgba(255,255,255,.1);border:1px solid rgba(255,255,255,.2);color:#e6ecfb;padding:4px 10px;border-radius:999px;font-size:12.5px}
.eyebrow{font-size:11.5px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);font-weight:700}
.notice{margin:14px 0 0;padding:11px 14px;border-radius:10px;background:#fff7e6;border:1px solid #f4d699;color:#6b4a05;font-size:13px;line-height:1.5}
section{margin:26px 0 34px}
section>h2{font-size:20px;margin:0 0 4px;letter-spacing:-.01em}
section>.lede{color:var(--muted);font-size:13.5px;margin:0 0 14px}
.kpi-grid{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:10px;margin-top:18px}
.kpi{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);padding:13px 14px;box-shadow:var(--shadow)}
.kpi-num{font-size:26px;font-weight:800;letter-spacing:-.02em;line-height:1.15}
.kpi-lab{font-size:12.5px;font-weight:700;margin-top:2px}
.kpi-sub{font-size:11.5px;color:var(--muted);margin-top:4px;line-height:1.4}
.kpi.k1 .kpi-num{color:var(--vote)} .kpi.k2 .kpi-num{color:var(--survey)} .kpi.k3 .kpi-num{color:var(--decl)}
.kpi.k4 .kpi-num{color:var(--pro)} .kpi.k5 .kpi-num{color:var(--accent)} .kpi.k6 .kpi-num{font-size:22px;color:var(--ink)}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);box-shadow:var(--shadow);padding:16px}
.controls{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin-bottom:14px}
.filters{display:flex;flex-wrap:wrap;gap:6px}
.fbtn{border:1px solid var(--line);background:#fff;color:var(--ink);padding:7px 12px;border-radius:999px;font-size:13px;font-weight:600;cursor:pointer;font-family:inherit}
.fbtn:hover{border-color:#94a3b8}
.fbtn[aria-pressed="true"]{background:var(--accent);border-color:var(--accent);color:#fff}
.fbtn .cnt{font-weight:500;opacity:.75;margin-left:4px;font-size:11.5px}
.ctrl{display:flex;align-items:center;gap:6px;font-size:12.5px;color:var(--muted)}
select,input[type=search]{font-family:inherit;font-size:13px;padding:7px 9px;border:1px solid var(--line);border-radius:9px;background:#fff;color:var(--ink)}
input[type=search]{min-width:190px}
input[type=range]{accent-color:var(--accent)}
.btn-plain{border:1px solid var(--line);background:#f8fafc;border-radius:9px;padding:6px 10px;font-size:12.5px;cursor:pointer;font-family:inherit;color:var(--ink)}
.btn-plain:hover{background:#eef2f7}
.map-layout{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(260px,.85fr);gap:16px;align-items:start}
.map-wrap{position:relative}
#hexmap{width:100%;height:auto;display:block;user-select:none}
.hex{cursor:pointer;outline:none}
.hex polygon{stroke:#fff;stroke-width:.028;transition:filter .15s ease}
.hex:hover polygon,.hex:focus-visible polygon{filter:brightness(.94)}
.hex.selected polygon{stroke:#0f172a;stroke-width:.055}
.hex .hex-name{font-size:.15px;font-weight:700;pointer-events:none}
.hex .hex-num{font-size:.30px;font-weight:800;letter-spacing:-.02em;pointer-events:none}
.hex .hex-sub{font-size:.088px;font-weight:600;pointer-events:none;opacity:.86}
.hex.zero .hex-num{opacity:.28}
.map-tip{position:absolute;z-index:5;pointer-events:none;background:#0f172a;color:#f8fafc;font-size:12px;line-height:1.45;padding:8px 10px;border-radius:8px;box-shadow:0 6px 20px rgba(0,0,0,.25);max-width:250px}
.map-legend{display:flex;align-items:center;gap:8px;margin-top:8px;font-size:11.5px;color:var(--muted)}
.legend-bar{height:9px;width:130px;border-radius:5px;background:linear-gradient(90deg,#edf1f6,var(--lg-base,#1e3a8a))}
.map-side h3{font-size:15px;margin:0 0 6px}
.map-side p{font-size:12.5px;color:var(--muted);margin:0 0 8px}
.map-side .sel-line{font-size:13px;font-weight:700;margin:6px 0}
.map-side .mini-list{list-style:none;padding:0;margin:6px 0 0;font-size:12.5px;max-height:300px;overflow:auto;border-top:1px solid var(--line2)}
.map-side .mini-list li{padding:6px 0;border-bottom:1px solid var(--line2);display:flex;justify-content:space-between;gap:8px}
details.region-table{margin-top:10px}
details summary{cursor:pointer;font-weight:600;font-size:13px}
.static-table{width:100%;border-collapse:collapse;font-size:12.5px;margin-top:10px;background:#fff}
.static-table th,.static-table td{border-bottom:1px solid var(--line2);padding:7px 8px;text-align:left;vertical-align:top}
.static-table th{background:#f8fafc;font-size:11.5px;color:var(--muted);font-weight:700;white-space:nowrap}
.static-table td.num,.static-table th.num{text-align:right;font-variant-numeric:tabular-nums}
.timeline{position:relative}
.tl-day{display:grid;grid-template-columns:170px minmax(0,1fr);gap:12px;padding:10px 0;border-top:1px solid var(--line)}
.tl-day:first-child{border-top:0}
.tl-date{margin:0;font-size:14px;position:sticky;top:8px}
.tl-date small{display:block;font-weight:500;color:var(--muted);font-size:11.5px}
.tl-items{display:flex;flex-wrap:wrap;gap:6px}
.tl-chip{display:inline-flex;align-items:center;gap:6px;border:1px solid var(--line);background:#fff;border-radius:999px;padding:5px 10px 5px 6px;cursor:pointer;font-family:inherit;font-size:12.5px;color:var(--ink)}
.tl-chip:hover{border-color:#94a3b8;background:#f8fafc}
.tl-chip .tl-t{font-variant-numeric:tabular-nums;font-size:11px;color:var(--muted);min-width:34px;text-align:center}
.tl-chip .tl-name{font-weight:700}
.tl-chip .chip-camp{font-weight:400;color:var(--muted);font-size:11px}
.tl-chip .tl-tag{font-size:10.5px;padding:1px 6px;border-radius:6px;background:var(--line2);color:var(--muted)}
.tl-chip.crit .tl-tag{background:var(--vote-soft);color:var(--vote)}
.tl-chip.pro{border-color:#f3b6d0;background:var(--pro-soft)}
.tl-chip.pro .tl-tag{background:#fff;color:var(--pro)}
.tl-chip.s-vote .tl-name{text-decoration:underline;text-decoration-color:#c7d2fe;text-underline-offset:3px}
.filter-count{font-size:13px;color:var(--muted);margin:0 0 10px}
.cards{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);padding:14px 15px;box-shadow:var(--shadow);scroll-margin-top:16px;border-left:4px solid var(--line)}
.card.card-coex{border-left-color:var(--pro)}
.card.flash{animation:flash 2.2s ease}
@keyframes flash{0%{box-shadow:0 0 0 3px #f59e0b}70%{box-shadow:0 0 0 3px #f59e0b}100%{box-shadow:var(--shadow)}}
.card-head{display:flex;justify-content:space-between;gap:8px;align-items:flex-start}
.badges{display:flex;flex-wrap:wrap;gap:5px}
.badge{font-size:11px;font-weight:700;border-radius:6px;padding:2px 7px;white-space:nowrap}
.badge.stage-vote{background:var(--vote-soft);color:var(--vote)}
.badge.stage-survey{background:var(--survey-soft);color:var(--survey)}
.badge.stage-decl{background:var(--decl-soft);color:var(--decl)}
.badge.stage-sign{background:var(--sign-soft);color:var(--sign)}
.badge.stage-none{background:var(--none-soft);color:var(--none)}
.badge.side-crit{background:#eef2f7;color:var(--crit)}
.badge.side-pro{background:var(--pro-soft);color:var(--pro)}
.badge.side-proc{background:#e6f6f3;color:var(--proc)}
.badge.rank{background:#f1f5f9;color:#334155}
.badge.coex{background:var(--pro);color:#fff}
.badge.muse{background:#eef2ff;color:#4338ca;font-weight:600}
.date{font-size:12px;color:var(--muted);white-space:nowrap;font-variant-numeric:tabular-nums}
.name{margin:8px 0 2px;font-size:17px;letter-spacing:-.01em}
.name small{font-size:12px;font-weight:500;color:var(--muted);margin-left:2px}
.meta-line{font-size:11.5px;color:var(--muted);margin-bottom:6px}
.stance{margin:0 0 8px;font-weight:700;font-size:14px}
.votes{margin:8px 0}
.vote-top{display:flex;justify-content:space-between;font-size:12.5px;margin-bottom:4px}
.vote-top .pct b{color:var(--vote)}
.bar{display:flex;height:10px;border-radius:6px;overflow:hidden;background:#e2e8f0}
.seg.for{background:var(--vote)} .seg.against{background:#e11d48} .seg.abstain{background:#94a3b8} .seg.invalid{background:#cbd5e1} .seg.unk{background:repeating-linear-gradient(45deg,#e2e8f0,#e2e8f0 4px,#f1f5f9 4px,#f1f5f9 8px)}
.vlegend{display:flex;flex-wrap:wrap;gap:4px 12px;font-size:11.5px;color:var(--muted);margin-top:5px}
.vlegend b{color:var(--ink);font-variant-numeric:tabular-nums}
.d{display:inline-block;width:8px;height:8px;border-radius:2px;margin-right:4px}
.d.for{background:var(--vote)} .d.against{background:#e11d48} .d.abstain{background:#94a3b8} .d.invalid{background:#cbd5e1}
.agenda{font-size:11.5px;color:var(--muted);margin-top:4px}
.agenda span{background:#f1f5f9;border-radius:4px;padding:1px 5px;margin-right:4px;font-weight:700}
.attendance{font-size:11.5px;color:var(--muted);margin:2px 0 6px}
.survey{font-size:12.5px;background:#f0f9fb;border:1px solid #cde8ee;border-radius:8px;padding:6px 9px;margin:6px 0}
.survey .k{font-weight:700;color:var(--survey);margin-right:4px}
.counter-note{font-size:12.5px;background:var(--pro-soft);border:1px solid #f5c2d8;border-radius:8px;padding:6px 9px;margin:6px 0}
.counter-note b{color:var(--pro);margin-right:4px}
.submotions{font-size:12px;margin:6px 0;border:1px solid var(--line2);border-radius:8px;padding:6px 9px;background:#fafbfc}
.sm-title{font-weight:700;color:var(--muted);font-size:11px;margin-bottom:3px}
.submotions ul{list-style:none;margin:0;padding:0}
.submotions li{display:flex;justify-content:space-between;gap:10px;padding:2px 0}
.sm-n{color:var(--muted);white-space:nowrap}
.sm-res.pass{color:var(--sign)} .sm-res.fail{color:#b91c1c}
.notes{font-size:12.5px;color:#334155;margin:6px 0 4px;overflow-wrap:anywhere}
details.src{margin-top:8px;font-size:12px}
details.src ul{margin:6px 0 0;padding-left:0;list-style:none}
details.src li{padding:3px 0;border-top:1px dashed var(--line2);display:flex;gap:6px;align-items:baseline;flex-wrap:wrap}
.stype{font-size:10.5px;font-weight:700;padding:1px 5px;border-radius:4px;white-space:nowrap}
.stype.t-instagram{background:#fce7f3;color:#9d174d}
.stype.t-news{background:#e0e7ff;color:#3730a3}
.stype.t-survey{background:#e0f2fe;color:#075985}
.stype.t-aggregator{background:#ecfccb;color:#3f6212}
.src-chip{display:inline-block;font-size:11.5px;margin:4px 6px 0 0;padding:3px 8px;border:1px solid var(--line);border-radius:999px;background:#f8fafc}
.survey-cards{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.survey-card{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);padding:15px 16px;box-shadow:var(--shadow)}
.survey-card h3{margin:3px 0 4px;font-size:17px}
.survey-nums{display:flex;gap:14px;flex-wrap:wrap;margin:10px 0}
.survey-nums div{background:#f8fafc;border:1px solid var(--line2);border-radius:10px;padding:8px 12px;min-width:104px}
.survey-nums b{display:block;font-size:20px;letter-spacing:-.02em}
.survey-nums span{font-size:11px;color:var(--muted)}
.steps{font-size:12.5px;color:var(--muted);background:#f8fafc;border-radius:8px;padding:6px 9px}
.survey-table{width:100%;border-collapse:collapse;font-size:12.5px;margin-top:10px;background:#fff}
.survey-table th,.survey-table td{border-bottom:1px solid var(--line2);padding:7px 8px;text-align:left;vertical-align:top}
.agg-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.agg{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);padding:14px 16px;box-shadow:var(--shadow)}
.agg h3{margin:3px 0 6px;font-size:16px}
.agg p{margin:0 0 6px;font-size:13px}
.agg .muted{color:var(--muted);font-size:12px}
.other-list{margin:6px 0 0;padding-left:18px;font-size:12.5px}
.other-list li{margin-bottom:6px}
.sched-controls{font-size:12.5px;color:var(--muted);margin-bottom:8px}
.sched-day{margin-bottom:14px}
.sched-day h3{font-size:15px;margin:0 0 6px}
.sched-count{font-size:12px;color:var(--muted);font-weight:500;margin-left:4px}
.sched-list{list-style:none;margin:0;padding:0;border-top:1px solid var(--line)}
.sched-item{display:grid;grid-template-columns:64px minmax(0,1fr);gap:10px;padding:9px 0;border-bottom:1px solid var(--line2)}
.sched-time{font-weight:800;font-variant-numeric:tabular-nums;font-size:13px;color:var(--accent)}
.sched-name{font-weight:700;font-size:14px}
.sched-name small{font-weight:500;color:var(--muted);font-size:11.5px}
.reg-pill{font-size:10.5px;font-weight:600;background:#eef2f7;color:var(--muted);border-radius:5px;padding:1px 5px;margin-left:4px}
.sched-item p{margin:2px 0;font-size:12.5px;color:#334155}
.sched-src a{font-size:11.5px;margin-right:8px}
footer.foot{margin-top:30px;padding:22px 0 40px;border-top:1px solid var(--line);color:var(--muted);font-size:12.5px}
footer.foot p{margin:4px 0}
.disclaimer{background:#f8fafc;border:1px solid var(--line);border-radius:10px;padding:12px 14px;color:#334155;font-size:13px}
@media(max-width:980px){
  .kpi-grid{grid-template-columns:repeat(3,minmax(0,1fr))}
  .map-layout{grid-template-columns:1fr}
  .cards{grid-template-columns:1fr}
  .survey-cards,.agg-grid{grid-template-columns:1fr}
}
@media(max-width:640px){
  body{font-size:14.5px}
  .kpi-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
  .tl-day{grid-template-columns:1fr;gap:4px}
  .tl-date{position:static}
  input[type=search]{min-width:0;width:100%}
  .ctrl{width:100%}
  .ctrl select{flex:1}
  .sched-item{grid-template-columns:54px minmax(0,1fr)}
}
@media print{header.top{background:#fff;color:#000} .controls,.filters{display:none}}
</style>
</head>
<body>
<header class="top">
  <div class="wrap">
    <div class="eyebrow">CAMPUS WATCH · 2026.12 · v1.0</div>
    <h1>@@H1@@</h1>
    <p class="sub">전국 대학 학생총회 표결, 의견취합·설문, 시국선언·연서명을 학교·지역·날짜별로 정리한 공개 기록 아카이브</p>
    <div class="chips-top">
      <span class="chip">마지막 확인 @@UPDATED@@ (KST)</span>
      <span class="chip">기록 @@TOTAL_RECORDS@@건 · 대학·단체 @@TOTAL_UNIS@@곳</span>
      <span class="chip">예정 총회 @@SCHED_TOTAL@@곳</span>
      <span class="chip">출처: R.I.P Korea · 대학시국선언지도 · 언론 보도 · 대학 공식 인스타그램</span>
    </div>
    <div class="notice">@@DISCLAIMER@@ <br>@@NEUTRALITY_NOTE@@</div>
  </div>
</header>

<div class="wrap">
  <section id="summary" aria-label="핵심 지표">
    @@KPIS@@
  </section>

  <section id="map-section" aria-label="지역별 육각형 카토그램">
    <h2>지역별 현황 — 대한민국 17개 시도 육각형 카토그램</h2>
    <p class="lede">색이 진할수록 선택한 조건에 해당하는 대학이 많은 지역입니다. 지역 육각형을 누르면 아래 대학 목록이 그 지역으로 좁혀집니다. (다시 누르면 해제)</p>
    <div class="panel">
      <div class="controls" id="map-controls">
        <div class="filters" id="filter-buttons" role="group" aria-label="단계 필터">
          <button type="button" class="fbtn" data-filter="전체" aria-pressed="true">전체<span class="cnt"></span></button>
          <button type="button" class="fbtn" data-filter="총회의결" aria-pressed="false">총회의결<span class="cnt"></span></button>
          <button type="button" class="fbtn" data-filter="의견취합" aria-pressed="false">의견취합<span class="cnt"></span></button>
          <button type="button" class="fbtn" data-filter="시국선언" aria-pressed="false">시국선언<span class="cnt"></span></button>
          <button type="button" class="fbtn" data-filter="연서명" aria-pressed="false">연서명<span class="cnt"></span></button>
          <button type="button" class="fbtn" data-filter="병존" aria-pressed="false">찬성·별도 연서명 병존<span class="cnt"></span></button>
        </div>
      </div>
      <div class="map-layout">
        <div class="map-wrap">
          <svg id="hexmap" viewBox="-0.08 -0.62 5.16 5.6" role="group" aria-label="대한민국 17개 시도 육각형 카토그램 — 지역을 누르면 목록이 필터됩니다"></svg>
          <div id="map-tip" class="map-tip" hidden></div>
          <div class="map-legend"><span>0</span><span class="legend-bar" id="legend-bar"></span><span id="legend-max">최대</span><span>· 색 = 선택 조건의 대학 수</span></div>
          <noscript><p class="lede">지도를 보려면 자바스크립트를 켜 주세요. 아래 표로도 지역별 집계를 볼 수 있습니다.</p></noscript>
          <details class="region-table"><summary>지역별 집계 표로 보기</summary>@@REGION_TABLE@@</details>
        </div>
        <div class="map-side">
          <h3>선택한 지역</h3>
          <div class="sel-line" id="sel-region">전국 (모든 지역)</div>
          <p id="sel-desc">육각형을 누르면 지역 필터가 적용됩니다.</p>
          <ul class="mini-list" id="region-mini"></ul>
        </div>
      </div>
    </div>
  </section>

  <section id="timeline-section" aria-label="날짜순 보기">
    <h2>날짜순 보기 — 어느 대학이 먼저 했나</h2>
    <p class="lede">기록 날짜가 빠른 순(오래된 순)입니다. 칩을 누르면 아래 해당 카드로 이동합니다. 총회의결은 <b>#순서</b> 배지가 붙습니다. 분홍 칩은 탄핵 찬성·파면 촉구 등 반대 방향 기록입니다.</p>
    <div class="panel">@@TIMELINE@@</div>
  </section>

  <section id="list-section" aria-label="대학별 상세 목록">
    <h2>대학별 상세 현황</h2>
    <p class="lede">단계·지역·검색·정렬을 조합해 볼 수 있습니다. 표결 수치는 각 총회에 올린 <b>안건명</b>에 대한 찬성표이며, 탄핵소추 자체에 대한 찬성이 아닙니다.</p>
    <div class="panel">
      <div class="controls">
        <div class="ctrl"><label for="region-select">지역</label><select id="region-select"></select></div>
        <div class="ctrl"><label for="search">검색</label><input type="search" id="search" placeholder="대학·안건·출처 검색"></div>
        <div class="ctrl"><label for="sort">정렬</label><select id="sort">
          <option value="recent">최신순</option>
          <option value="oldest">오래된순(먼저 된 순)</option>
          <option value="votes">투표수순</option>
          <option value="name">가나다순</option>
        </select></div>
        <div class="ctrl"><label for="asof">기준일</label><input type="range" id="asof" min="0" max="@@ASOF_MAX@@" value="@@ASOF_MAX@@" step="1"><output id="asof-out">전체</output></div>
        <button type="button" class="btn-plain" id="reset">초기화</button>
      </div>
      <p class="filter-count" id="list-count"></p>
      <div class="cards" id="list">@@INITIAL_CARDS@@</div>
    </div>
  </section>

  <section id="schedule-section" aria-label="예정된 학생총회 일정">
    <h2>예정된 학생총회 일정 <span class="sched-count" id="sched-total">@@SCHED_TOTAL@@곳</span></h2>
    <p class="lede">R.I.P Korea ‘학생총회 소집 일시’(2026-12-28 08:44 확인) 기준입니다. 개최가 확인되면 표결 결과가 위 목록에 반영됩니다. 지역 필터·검색·기준일이 함께 적용됩니다.</p>
    <div class="panel"><div class="sched-controls" id="sched-controls">표시 중: @@SCHED_TOTAL@@곳</div>@@SCHEDULE@@</div>
  </section>

  <section id="survey-section" aria-label="의견조사·설문">
    <h2>의견조사·설문 현황</h2>
    <p class="lede">대학 공동행동 ‘전국 대학생 총의조사’와 대학별 설문 결과입니다. 응답자 수와 반대 비율은 조사 주최 측이 공표한 수치입니다.</p>
    @@SURVEYS@@
  </section>

  <section id="aggregate-section" aria-label="시국선언 집계와 출처">
    <h2>시국선언 집계 · 공개 자료</h2>
    <p class="lede">개인·학생단체 명의 시국선언을 모은 외부 공개 집계입니다. 선언 건수는 해당 대학 전체의 공식 입장이 아닙니다.</p>
    @@AGGREGATES@@
  </section>

  <section id="about" aria-label="읽는 법과 한계">
    <h2>읽는 법 · 한계</h2>
    <div class="panel">
      <p><b>안건명 우선:</b> @@NEUTRALITY_NOTE@@</p>
      <p><b>표결 수치:</b> @@LIMITS@@</p>
      <p><b>미확인 값:</b> 출처에 없는 반대·기권·무효 표, 정족수, 시각은 <code>—</code>(null)로 표시했습니다. 지어낸 수치는 없습니다.</p>
      <p><b>업데이트:</b> @@UPDATED@@. 자동 수집 스크립트(<code>scripts/fetch_updates.py</code>)가 원 출처 페이지의 변경(SHA-256)을 감지하면 <code>data/latest_diff.json</code>에 변경 행만 기록합니다.</p>
      <details><summary>총회의결 29개 대학 정적 표로 보기 (자바스크립트 없이도 열람 가능)</summary>@@ASSEMBLY_TABLE@@</details>
    </div>
  </section>
</div>

<footer class="foot">
  <div class="wrap">
    <div class="disclaimer"><b>중립 고지</b> — @@DISCLAIMER@@ 이 페이지는 어떤 정당·정치인·대학·학생단체와도 관련이 없으며, 공개된 공식 인스타그램·언론 보도·대학별 집계를 정리한 아카이브입니다.</div>
    <p>출처: R.I.P Korea 시국선언문 아카이브(ripkorea.com/statements), 대학시국선언지도(desinger-leejunwon.github.io/campus-declaration-map-2026), 연합뉴스·뉴시스·노컷뉴스 등 언론 보도, 각 대학 총학생회·중앙운영위원회 공식 인스타그램. 개별 출처는 각 카드의 ‘출처’ 항목에 있습니다.</p>
    <p>빌드 시각: @@BUILT_AT@@ · 데이터 기준일: @@UPDATED@@ · 정정·제보는 원 출처 또는 운영자에게 알려 주세요.</p>
  </div>
</footer>

<script id="payload" type="application/json">@@PAYLOAD@@</script>
<script>
(function(){
  "use strict";
  var DATA = JSON.parse(document.getElementById("payload").textContent);
  var STAGE_CLASS = {"총회의결":"vote","의견취합":"survey","시국선언":"decl","연서명":"sign","미진행":"none"};
  var SOURCE_LABEL = {instagram:"공식 인스타그램", news:"언론·방송", survey:"설문", aggregator:"집계·현황"};
  var FILTER_COLORS = {"전체":"#1e3a8a","총회의결":"#4338ca","의견취합":"#0e7490","시국선언":"#b45309","연서명":"#15803d","병존":"#be185d"};
  var state = { filter:"전체", region:null, q:"", sort:"recent", asOf: DATA.allDates.length - 1 };

  function $(s, el){ return (el||document).querySelector(s); }
  function $$(s, el){ return Array.prototype.slice.call((el||document).querySelectorAll(s)); }
  function esc(s){ return String(s==null?"":s).replace(/[&<>"']/g, function(c){ return ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]; }); }
  function recDate(r){ return String(r.date||"").slice(0,10); }
  function cutoff(){ return state.asOf >= DATA.allDates.length - 1 ? "9999-12-31" : DATA.allDates[state.asOf]; }
  function todayCutoff(){ return state.asOf >= DATA.allDates.length - 1; }

  function passesFilter(r){
    if (state.filter === "전체") return true;
    if (state.filter === "병존") return r.side === "찬성·촉구" || r.coexists === true;
    return r.stage === state.filter;
  }
  function passesSearch(r){
    if (!state.q) return true;
    var hay = [r.name, r.campus||"", r.region, r.stance_label, r.notes||"", r.counter_note||"", r.side, (r.sources||[]).map(function(s){return s.label;}).join(" ")].join(" ").toLowerCase();
    return hay.indexOf(state.q) !== -1;
  }
  function filtered(){
    var c = cutoff();
    return DATA.universities.filter(function(r){ return passesFilter(r) && passesSearch(r) && recDate(r) <= c; });
  }
  function keyOf(r){ var d = String(r.date||""); var tm = d.length > 10 ? d.slice(11,16) : "99:99"; return [d.slice(0,10), tm, (r.order_rank||99), (r._seq||0)]; }
  function cmpKey(a, b){ var ka = keyOf(a), kb = keyOf(b); for (var i = 0; i < 4; i++){ if (ka[i] < kb[i]) return -1; if (ka[i] > kb[i]) return 1; } return 0; }
  function visibleList(){
    var rows = filtered().filter(function(r){ return !state.region || r.region === state.region; });
    var cmp = {
      recent: function(a,b){ return cmpKey(b, a); },
      oldest: function(a,b){ return cmpKey(a, b); },
      votes: function(a,b){ var av = a.votes && typeof a.votes.total === "number" ? a.votes.total : -1; var bv = b.votes && typeof b.votes.total === "number" ? b.votes.total : -1; return bv - av || a.name.localeCompare(b.name, "ko"); },
      name: function(a,b){ return a.name.localeCompare(b.name, "ko") || cmpKey(a, b); }
    }[state.sort];
    return rows.sort(cmp);
  }

  // ---------- 렌더: 카드 ----------
  function voteBlock(v){
    if (!v) return "";
    var total = v.total, parts = {for:v["for"], against:v.against, abstain:v.abstain, invalid:v.invalid};
    var keys = ["for","against","abstain","invalid"], knownSum = 0, denom;
    keys.forEach(function(k){ if (typeof parts[k] === "number") knownSum += parts[k]; });
    denom = (typeof total === "number" && total > 0) ? total : knownSum;
    if (!denom) return "";
    var segs = "";
    var cls = {for:"for", against:"against", abstain:"abstain", invalid:"invalid"};
    keys.forEach(function(k){
      if (typeof parts[k] === "number" && parts[k] > 0){
        var w = (parts[k] / denom * 100).toFixed(2);
        segs += '<span class="seg ' + cls[k] + '" style="width:' + w + '%" title="' + esc(k) + ' ' + parts[k] + '"></span>';
      }
    });
    var rest = denom - knownSum;
    if (rest > 0) segs += '<span class="seg unk" style="width:' + (rest / denom * 100).toFixed(2) + '%" title="미확인 ' + rest + '"></span>';
    var pctShow = (typeof v.for_pct === "number") ? (v.for_pct + "%") : "미확인";
    function num(x){ return typeof x === "number" ? x.toLocaleString() : "—"; }
    var legend = '<span><i class="d for"></i>찬성 <b>' + num(parts["for"]) + '</b></span>'
      + '<span><i class="d against"></i>반대 <b>' + num(parts.against) + '</b></span>'
      + '<span><i class="d abstain"></i>기권 <b>' + num(parts.abstain) + '</b></span>'
      + '<span><i class="d invalid"></i>무효 <b>' + num(parts.invalid) + '</b></span>'
      + '<span>정족수 <b>' + num(v.quorum) + '</b></span>';
    return '<div class="votes"><div class="vote-top"><span class="pct"><b>찬성 ' + esc(pctShow) + '</b></span>'
      + '<span class="total">총 ' + num(total != null ? total : denom) + '표</span></div>'
      + '<div class="bar" role="img" aria-label="안건 ' + esc(v.agenda||"") + ' 찬성 ' + num(parts["for"]) + '표 ' + esc(pctShow) + '">' + segs + '</div>'
      + '<div class="vlegend">' + legend + '</div>'
      + (v.agenda ? '<div class="agenda"><span>안건</span> ' + esc(v.agenda) + '</div>' : '') + '</div>';
  }
  function subBlock(subs){
    if (!subs || !subs.length) return "";
    var li = subs.map(function(s){
      var bits = [];
      if (typeof s.total === "number") bits.push("총 " + s.total.toLocaleString() + "표");
      if (typeof s["for"] === "number") bits.push("찬성 " + s["for"].toLocaleString());
      if (typeof s.against === "number") bits.push("반대 " + s.against.toLocaleString());
      if (typeof s.abstain === "number") bits.push("기권 " + s.abstain.toLocaleString());
      if (typeof s.invalid === "number") bits.push("무효 " + s.invalid.toLocaleString());
      var res = s.result ? '<b class="sm-res ' + (s.result === "가결" ? "pass" : "fail") + '">' + esc(s.result) + '</b> ' : "";
      return '<li><span>' + esc(s.agenda) + '</span><span class="sm-n">' + res + esc(bits.join(" · ")) + '</span></li>';
    }).join("");
    return '<div class="submotions"><div class="sm-title">별도 안건</div><ul>' + li + '</ul></div>';
  }
  function cardHtml(r){
    var sc = r.stage_class || STAGE_CLASS[r.stage] || "none";
    var sideCls = r.side_class || "proc";
    var b = '<span class="badge stage-' + sc + '">' + esc(r.stage) + '</span>';
    b += '<span class="badge side-' + sideCls + '">' + esc(r.side) + '</span>';
    if (r.order_rank) b += '<span class="badge rank">총회의결 #' + r.order_rank + '</span>';
    if (r.coexists) b += '<span class="badge coex">양측 움직임 병존</span>';
    if (r._origin === "muse" || r._origin === "seed+muse") b += '<span class="badge muse">외부(Muse) 보강</span>';
    var campus = r.campus ? ' <small>' + esc(r.campus) + '</small>' : "";
    var h = '<article class="card' + (r.coexists ? " card-coex" : "") + '" id="rec-' + esc(r.id) + '" data-id="' + esc(r.id) + '">';
    h += '<div class="card-head"><div class="badges">' + b + '</div><time class="date">' + esc(String(r.date||"").replace(/-/g, ".")) + '</time></div>';
    h += '<h3 class="name">' + esc(r.name) + campus + '</h3>';
    h += '<div class="meta-line">' + esc(r.region) + ' · ' + esc(r.side) + '</div>';
    h += '<p class="stance">' + esc(r.stance_label) + '</p>';
    h += voteBlock(r.votes);
    var att = [];
    if (typeof r.attendance === "number") att.push('재석·참석 <b>' + r.attendance.toLocaleString() + '명</b>');
    if (r.votes && typeof r.votes.quorum === "number") att.push('개회 정족수 <b>' + r.votes.quorum.toLocaleString() + '명</b>');
    if (att.length) h += '<div class="attendance">' + att.join(" · ") + '</div>';
    if (r.survey){
      var sb = [];
      if (typeof r.survey.participants === "number") sb.push("참여 " + r.survey.participants.toLocaleString() + "명");
      if (r.survey.summary) sb.push(r.survey.summary);
      var svLabel = /설문|의견|조사|총의/.test(r.survey.summary || "") ? "설문·의견수렴" : "요약·참여 현황";
      h += '<div class="survey"><span class="k">' + svLabel + '</span> ' + esc(sb.join(" · ")) + (r.survey.url ? ' <a href="' + esc(r.survey.url) + '" target="_blank" rel="noopener noreferrer">설문 링크 ↗</a>' : '') + '</div>';
    }
    if (r.counter_note) h += '<div class="counter-note"><b>병존 움직임</b> ' + esc(r.counter_note) + '</div>';
    h += subBlock(r.sub_motions);
    if (r.notes) h += '<p class="notes">' + esc(r.notes) + '</p>';
    var src = r.sources || [];
    h += '<details class="src"><summary>출처 ' + src.length + '건 · 마지막 확인 ' + esc(r.last_checked||"") + '</summary><ul>';
    src.forEach(function(s){
      h += '<li><span class="stype t-' + esc(s.type) + '">' + esc(SOURCE_LABEL[s.type] || s.type) + '</span><a href="' + esc(s.url) + '" target="_blank" rel="noopener noreferrer">' + esc(s.label) + '</a></li>';
    });
    h += '</ul></details></article>';
    return h;
  }
  function renderList(){
    var rows = visibleList();
    var list = $("#list");
    list.innerHTML = rows.map(cardHtml).join("");
    var unis = {}; rows.forEach(function(r){ unis[r.name] = 1; });
    $("#list-count").textContent = "현재 조건: " + rows.length + "개 기록 · " + Object.keys(unis).length + "개 대학·단체"
      + (state.region ? (" · " + state.region) : "") + (todayCutoff() ? "" : (" · " + cutoff() + " 까지"));
  }

  // ---------- 렌더: 육각형 지도 ----------
  function mix(c1, c2, t){
    function hex(c){ return [parseInt(c.slice(1,3),16), parseInt(c.slice(3,5),16), parseInt(c.slice(5,7),16)]; }
    var a = hex(c1), b = hex(c2);
    var r = Math.round(a[0] + (b[0]-a[0])*t), g = Math.round(a[1] + (b[1]-a[1])*t), bl = Math.round(a[2] + (b[2]-a[2])*t);
    return "rgb(" + r + "," + g + "," + bl + ")";
  }
  function regionStats(){
    var base = filtered(); // filter + search + asOf, 지역 필터 제외
    var map = {};
    DATA.regions.forEach(function(g){ map[g.name] = {total:0, stages:{}, coex:0, rows:[]}; });
    base.forEach(function(r){
      var b = map[r.region]; if (!b) return;
      b.total += 1; b.stages[r.stage] = (b.stages[r.stage]||0) + 1;
      if (r.side === "찬성·촉구" || r.coexists) b.coex += 1;
      b.rows.push(r);
    });
    return map;
  }
  function hexPoints(cx, cy, R){
    var pts = [];
    for (var i = 0; i < 6; i++){
      var ang = Math.PI / 180 * (60*i - 90);
      pts.push((cx + R*Math.cos(ang)).toFixed(4) + "," + (cy + R*Math.sin(ang)).toFixed(4));
    }
    return pts.join(" ");
  }
  function renderMap(){
    var svg = $("#hexmap");
    var stats = regionStats();
    var val = function(g){ return state.filter === "병존" ? stats[g.name].coex : stats[g.name].total; };
    var vals = DATA.regions.map(val);
    var max = Math.max(1, Math.max.apply(null, vals));
    var base = FILTER_COLORS[state.filter] || "#1e3a8a";
    var light = "#eef2f7";
    var R = 0.555;
    var parts = ['<g class="hex-layer">'];
    DATA.regions.forEach(function(g){
      var st = stats[g.name], v = val(g);
      var t = v > 0 ? (0.24 + 0.76 * (v / max)) : 0;
      var fill = v > 0 ? mix(light, base, t) : light;
      var dark = t > 0.52;
      var txt = dark ? "#ffffff" : "#0f172a";
      var sub = "";
      if (state.filter === "전체"){
        var a = st.stages["총회의결"]||0, b = st.stages["연서명"]||0;
        sub = v > 0 ? ("총회 " + a + "·연서 " + b) : "기록 없음";
      } else if (state.filter === "병존"){ sub = v > 0 ? "병존 대학" : "기록 없음"; }
      else { sub = v > 0 ? "대학" : "기록 없음"; }
      var selected = state.region === g.name;
      parts.push('<g class="hex' + (v === 0 ? " zero" : "") + (selected ? " selected" : "") + '" tabindex="0" role="button" data-region="' + esc(g.name) + '" aria-label="' + esc(g.name + " " + v + "개 대학") + '" aria-pressed="' + (selected ? "true" : "false") + '">');
      parts.push('<polygon points="' + hexPoints(g.x, g.y, R) + '" fill="' + fill + '"></polygon>');
      parts.push('<text class="hex-name" x="' + g.x + '" y="' + (g.y - 0.21) + '" text-anchor="middle" fill="' + txt + '">' + esc(g.name) + '</text>');
      parts.push('<text class="hex-num" x="' + g.x + '" y="' + (g.y + 0.11) + '" text-anchor="middle" fill="' + txt + '">' + v + '</text>');
      parts.push('<text class="hex-sub" x="' + g.x + '" y="' + (g.y + 0.31) + '" text-anchor="middle" fill="' + txt + '">' + esc(sub) + '</text>');
      parts.push('</g>');
    });
    parts.push('</g>');
    svg.innerHTML = parts.join("");
    $("#legend-bar").style.setProperty("--lg-base", base);
    $("#legend-bar").style.background = "linear-gradient(90deg, " + light + ", " + base + ")";
    $("#legend-max").textContent = max + "개";
    // 선택 지역 미니 리스트
    var selLine = $("#sel-region"), desc = $("#sel-desc"), mini = $("#region-mini");
    if (state.region){
      var st = stats[state.region];
      selLine.textContent = state.region + " — " + (state.filter === "병존" ? st.coex : st.total) + "개 기록";
      desc.textContent = "육각형을 다시 누르면 전국으로 돌아갑니다.";
      mini.innerHTML = st.rows.slice().sort(function(a,b){ return String(b.date).localeCompare(String(a.date)); }).map(function(r){
        return '<li><span><b>' + esc(r.name) + '</b>' + (r.campus ? ' <small>' + esc(r.campus) + '</small>' : '') + ' <span class="reg-pill">' + esc(r.stage) + '</span></span><span class="muted">' + esc(recDate(r).slice(5).replace("-", ".")) + '</span></li>';
      }).join("") || '<li>해당 조건의 기록이 없습니다.</li>';
    } else {
      selLine.textContent = "전국 (모든 지역)";
      desc.textContent = "육각형을 누르면 지역 필터가 적용됩니다.";
      var ranked = DATA.regions.slice().sort(function(a,b){ return val(b) - val(a) || a.name.localeCompare(b.name, "ko"); }).filter(function(g){ return val(g) > 0; });
      mini.innerHTML = ranked.map(function(g){
        return '<li><span>' + esc(g.name) + '</span><b>' + val(g) + '</b></li>';
      }).join("") || '<li>기록이 없습니다.</li>';
    }
    // 이벤트
    $$(".hex", svg).forEach(function(el){
      el.addEventListener("click", function(){ toggleRegion(el.getAttribute("data-region")); });
      el.addEventListener("keydown", function(e){ if (e.key === "Enter" || e.key === " "){ e.preventDefault(); toggleRegion(el.getAttribute("data-region")); } });
      el.addEventListener("mousemove", function(e){ showTip(e, el.getAttribute("data-region"), stats); });
      el.addEventListener("mouseleave", hideTip);
      el.addEventListener("focus", function(){ var r = el.getBoundingClientRect(); showTip({clientX:r.left+r.width/2, clientY:r.top+r.height/2}, el.getAttribute("data-region"), stats); });
      el.addEventListener("blur", hideTip);
    });
  }
  function showTip(e, region, stats){
    var tip = $("#map-tip"); var st = stats[region];
    if (!st){ tip.hidden = true; return; }
    var s = st.stages;
    tip.innerHTML = '<b>' + esc(region) + '</b> · 전체 ' + st.total + '개 기록<br>총회의결 ' + (s["총회의결"]||0) + ' · 의견취합 ' + (s["의견취합"]||0)
      + ' · 시국선언 ' + (s["시국선언"]||0) + ' · 연서명 ' + (s["연서명"]||0) + ' · 미진행 ' + (s["미진행"]||0)
      + '<br>찬성·병존 ' + st.coex;
    tip.hidden = false;
    var wrapEl = $(".map-wrap"); var rect = wrapEl.getBoundingClientRect();
    var x = Math.min(Math.max(e.clientX - rect.left + 12, 4), rect.width - 235);
    var y = Math.max(e.clientY - rect.top - 10, 4);
    tip.style.left = x + "px"; tip.style.top = y + "px";
  }
  function hideTip(){ $("#map-tip").hidden = true; }
  function toggleRegion(region){
    state.region = (state.region === region) ? null : region;
    $("#region-select").value = state.region || "";
    renderAll();
    if (state.region) {
      var el = document.getElementById("list-section");
      if (el) el.scrollIntoView({behavior:"smooth", block:"start"});
    }
  }

  // ---------- 예정 일정 필터 ----------
  function updateSchedule(){
    var c = cutoff(), q = state.q, shown = 0;
    $$(".sched-day").forEach(function(day){
      var visible = 0;
      $$(".sched-item", day).forEach(function(li){
        var ok = (!state.region || li.getAttribute("data-region") === state.region)
          && (!q || li.getAttribute("data-search").indexOf(q) !== -1)
          && (todayCutoff() || li.getAttribute("data-date") <= c);
        li.style.display = ok ? "" : "none";
        if (ok) visible++;
      });
      var cnt = $(".sched-count", day);
      if (cnt) cnt.textContent = visible + "곳";
      day.style.display = visible ? "" : "none";
      shown += visible;
    });
    var total = $("#sched-total"); if (total) total.textContent = shown + "곳";
    var ctl = $("#sched-controls"); if (ctl) ctl.textContent = "표시 중: " + shown + "곳" + (state.region ? (" · " + state.region) : "") + (todayCutoff() ? "" : (" · " + c + " 까지"));
  }

  // ---------- 필터 버튼 카운트 ----------
  function updateFilterCounts(){
    var c = cutoff();
    var stageOn = function(r){ return passesSearch(r) && recDate(r) <= c; };
    var all = DATA.universities.filter(stageOn);
    var counts = {
      "전체": all.length,
      "총회의결": all.filter(function(r){ return r.stage === "총회의결"; }).length,
      "의견취합": all.filter(function(r){ return r.stage === "의견취합"; }).length,
      "시국선언": all.filter(function(r){ return r.stage === "시국선언"; }).length,
      "연서명": all.filter(function(r){ return r.stage === "연서명"; }).length,
      "병존": all.filter(function(r){ return r.side === "찬성·촉구" || r.coexists === true; }).length
    };
    $$(".fbtn").forEach(function(btn){
      var f = btn.getAttribute("data-filter");
      var cnt = $(".cnt", btn);
      if (cnt) cnt.textContent = counts[f] != null ? counts[f] : "";
      btn.setAttribute("aria-pressed", state.filter === f ? "true" : "false");
    });
  }

  function renderAll(){
    renderMap();
    renderList();
    updateSchedule();
    updateFilterCounts();
    var out = $("#asof-out");
    if (out) out.textContent = todayCutoff() ? "전체" : (cutoff() + " 까지");
  }

  // ---------- 이벤트 연결 ----------
  $$(".fbtn").forEach(function(btn){
    btn.addEventListener("click", function(){ state.filter = btn.getAttribute("data-filter"); renderAll(); });
  });
  var regionSelect = $("#region-select");
  regionSelect.innerHTML = '<option value="">전국 (모든 지역)</option>' + DATA.regions.map(function(g){
    return '<option value="' + esc(g.name) + '">' + esc(g.name) + ' (' + (DATA.stats.region_counts[g.name]||0) + ')</option>';
  }).join("");
  regionSelect.addEventListener("change", function(){ state.region = regionSelect.value || null; renderAll(); });
  var search = $("#search");
  var t = null;
  search.addEventListener("input", function(){
    clearTimeout(t);
    t = setTimeout(function(){ state.q = search.value.trim().toLowerCase(); renderAll(); }, 120);
  });
  $("#sort").addEventListener("change", function(e){ state.sort = e.target.value; renderList(); });
  var asof = $("#asof");
  asof.addEventListener("input", function(){ state.asOf = parseInt(asof.value, 10); renderAll(); });
  $("#reset").addEventListener("click", function(){
    state.filter = "전체"; state.region = null; state.q = ""; state.sort = "recent"; state.asOf = DATA.allDates.length - 1;
    regionSelect.value = ""; search.value = ""; $("#sort").value = "recent"; asof.value = String(DATA.allDates.length - 1);
    renderAll();
  });
  // 타임라인 칩 → 카드로 이동
  document.addEventListener("click", function(e){
    var chip = e.target.closest ? e.target.closest("[data-goto]") : null;
    if (!chip) return;
    var id = chip.getAttribute("data-goto");
    state.filter = "전체"; state.region = null; state.q = ""; state.asOf = DATA.allDates.length - 1;
    regionSelect.value = ""; search.value = ""; asof.value = String(DATA.allDates.length - 1);
    renderAll();
    var el = document.getElementById("rec-" + id);
    if (el){ el.scrollIntoView({behavior:"smooth", block:"center"}); el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash"); }
  });

  renderAll();
})();
</script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# 티스토리 임베드 스니펫 + 게시글 렌더링
# ---------------------------------------------------------------------------
def render_embed_html(records: list[dict], seed: dict, stats: dict, dashboard_url: str, built_at: str) -> str:
    ag = seed.get("aggregates", {})
    dm = ag.get("declaration_map", {})
    meta = seed.get("meta", {})
    asm = sorted([r for r in records if r["stage"] == "총회의결"], key=lambda r: r.get("order_rank") or 999)
    rows = []
    for r in asm:
        v = r.get("votes") or {}
        rows.append(
            "<tr>"
            f"<td style='text-align:center'>{r.get('order_rank')}</td>"
            f"<td style='white-space:nowrap'>{esc(fmt_date(r.get('date')))}</td>"
            f"<td><b>{esc(r['name'])}</b>{(' ' + esc(r['campus'])) if r.get('campus') else ''}</td>"
            f"<td>{esc(r['region'])}</td>"
            f"<td>{esc(r.get('stance_label'))}</td>"
            f"<td style='text-align:right'>{v.get('for', '—')}</td><td style='text-align:right'>{v.get('against', '—')}</td>"
            f"<td style='text-align:right'>{v.get('abstain', '—')}</td><td style='text-align:right'>{v.get('for_pct', '—')}%</td>"
            "</tr>"
        )
    reg_rows = []
    for g in seed.get("regions", []):
        rs = [r for r in records if r["region"] == g["name"]]
        reg_rows.append(
            f"<tr><td>{esc(g['name'])}</td><td style='text-align:right'>{len(rs)}</td>"
            f"<td style='text-align:right'>{sum(1 for r in rs if r['stage'] == '총회의결')}</td>"
            f"<td style='text-align:right'>{sum(1 for r in rs if r['stage'] == '의견취합')}</td>"
            f"<td style='text-align:right'>{sum(1 for r in rs if r['stage'] == '시국선언')}</td>"
            f"<td style='text-align:right'>{sum(1 for r in rs if r['stage'] == '연서명')}</td></tr>"
        )
    tbl = "width:100%;border-collapse:collapse;font-size:13px;line-height:1.5;background:#fff"
    cell = "border:1px solid #dfe5ec;padding:6px 8px;vertical-align:top"
    return f"""<!-- 조희대 대법원장 탄핵소추 관련 대학별 현황판 — 티스토리 붙여넣기용 스니펫 (v1) -->
<!-- 사용법: 티스토리 글쓰기 → HTML 모드에 이 파일 내용을 그대로 붙여넣기. 대시보드 주소는 dashboard_url 로 바꿔 주세요. -->
<div style="max-width:980px;margin:0 auto;font-family:-apple-system,BlinkMacSystemFont,'Apple SD Gothic Neo','Noto Sans KR','Malgun Gothic',sans-serif;color:#0f172a">
  <div style="border:1px solid #dfe5ec;border-radius:12px;padding:16px 18px;background:#f8fafc">
    <div style="font-size:11px;letter-spacing:.08em;color:#64748b;font-weight:700">CAMPUS WATCH · 2026.12 · v1.0</div>
    <h2 style="margin:6px 0 6px;font-size:22px;line-height:1.3">조희대 대법원장 탄핵소추 관련 대학별 현황판</h2>
    <p style="margin:0 0 8px;font-size:13px;color:#475569">학생총회 표결 · 의견취합·설문 · 시국선언·연서명을 학교·지역·날짜별로 정리한 공개 기록 아카이브 · 마지막 확인 {esc(meta.get('last_checked'))} (KST)</p>
    <p style="margin:0;font-size:12.5px;background:#fff7e6;border:1px solid #f4d699;border-radius:8px;padding:8px 10px;color:#6b4a05">{esc(meta.get('disclaimer'))} {esc(meta.get('neutrality_note'))}</p>
  </div>
  <table style="{tbl};margin-top:12px">
    <tr>
      <td style="{cell};text-align:center"><b style="font-size:22px;color:#4338ca">{stats['assemblies']}</b><br>총회의결 대학</td>
      <td style="{cell};text-align:center"><b style="font-size:22px;color:#0e7490">{stats['stage_counts']['의견취합']}</b><br>의견취합·설문 진행</td>
      <td style="{cell};text-align:center"><b style="font-size:22px;color:#b45309">{dm.get('schools_with_declarations', '—')}</b><br>시국선언 확인 대학(집계)</td>
      <td style="{cell};text-align:center"><b style="font-size:22px;color:#be185d">{stats['pro_records']}</b><br>찬성·별도 연서명·시국선언 기록</td>
      <td style="{cell};text-align:center"><b style="font-size:22px;color:#1e3a8a">{stats['scheduled_total']}</b><br>학생총회 예정</td>
    </tr>
  </table>
  <p style="font-size:12.5px;color:#475569;margin:10px 0">대학시국선언지도({esc(dm.get('updated'))}) 기준 시국선언은 {dm.get('schools_with_declarations')}개교 {dm.get('declarations_excluding_anonymous')}건(익명 제외)이며, 입장별로 비판·우려 {dm.get('by_stance', {}).get('비판·우려')} · 지지 {dm.get('by_stance', {}).get('지지')} · 그 밖 {dm.get('by_stance', {}).get('그 밖')}입니다.</p>
  <h3 style="font-size:17px;margin:16px 0 6px">총회의결 29개 대학 표결 결과 (먼저 의결한 순)</h3>
  <div style="overflow-x:auto">
  <table style="{tbl}">
    <thead><tr>
      <th style="{cell}">순서</th><th style="{cell}">날짜</th><th style="{cell}">대학</th><th style="{cell}">지역</th><th style="{cell}">안건(의결)</th>
      <th style="{cell}">찬성</th><th style="{cell}">반대</th><th style="{cell}">기권</th><th style="{cell}">찬성률</th>
    </tr></thead>
    <tbody>
      {''.join(rows)}
    </tbody>
  </table>
  </div>
  <p style="font-size:12px;color:#64748b;margin:6px 0 0">‘찬성률’은 각 총회에 올린 안건(주로 탄핵소추 규탄 결의안)에 대한 찬성표 비율입니다. 탄핵소추 자체에 대한 찬성이 아닙니다.</p>
  <h3 style="font-size:17px;margin:16px 0 6px">지역별 요약 (17개 시도)</h3>
  <div style="overflow-x:auto">
  <table style="{tbl}">
    <thead><tr><th style="{cell}">지역</th><th style="{cell}">전체</th><th style="{cell}">총회의결</th><th style="{cell}">의견취합</th><th style="{cell}">시국선언</th><th style="{cell}">연서명</th></tr></thead>
    <tbody>{''.join(reg_rows)}</tbody>
  </table>
  </div>
  <h3 style="font-size:17px;margin:18px 0 6px">전체 인터랙티브 대시보드 보기</h3>
  <p style="font-size:13px;margin:0 0 8px">육각형 카토그램·날짜순 타임라인·필터·설문·출처는 아래 대시보드에서 볼 수 있습니다.<br>
  <a href="{esc(dashboard_url)}" target="_blank" rel="noopener noreferrer" style="color:#1e3a8a;font-weight:700">{esc(dashboard_url)}</a></p>
  <iframe src="{esc(dashboard_url)}" title="조희대 대법원장 탄핵소추 관련 대학별 현황판" loading="lazy" style="width:100%;height:820px;border:1px solid #dfe5ec;border-radius:12px;background:#fff"></iframe>
  <p style="font-size:12px;color:#64748b;margin:10px 0 0">출처: R.I.P Korea 시국선언문 아카이브(ripkorea.com/statements), 대학시국선언지도, 연합뉴스·뉴시스·노컷뉴스 등 언론 보도, 각 대학 총학생회·중앙운영위원회 공식 인스타그램. 개별 출처는 대시보드 각 카드에 표시되어 있습니다. · 빌드 {esc(built_at)}</p>
</div>
"""


def md_escape(s: str) -> str:
    return str(s or "").replace("|", "\\|").replace("\n", " ")


def render_tistory_post(template: str, records: list[dict], seed: dict, stats: dict,
                        dashboard_url: str, built_at: str) -> str:
    meta = seed.get("meta", {})
    rows_sorted = sorted(records, key=sort_key)
    row_lines = []
    for r in rows_sorted:
        srcs = r.get("sources") or []
        src_txt = " · ".join(f"[{md_escape(s.get('label'))}]({s.get('url')})" for s in srcs[:4])
        if len(srcs) > 4:
            src_txt += f" 외 {len(srcs) - 4}건"
        row_lines.append(
            "| " + " | ".join([
                md_escape(fmt_date(r.get("date"))),
                md_escape(r["name"] + (f" {r['campus']}" if r.get("campus") else "")),
                md_escape(r.get("region")),
                md_escape(r.get("stage")),
                md_escape(r.get("stance_label")),
                src_txt,
            ]) + " |"
        )

    out_lines = []
    in_rows = False
    for line in template.splitlines():
        if line.strip() == "<!-- BEGIN:ROWS -->":
            in_rows = True
            out_lines.extend(row_lines)
            continue
        if line.strip() == "<!-- END:ROWS -->":
            in_rows = False
            continue
        if in_rows:
            continue
        out_lines.append(line)
    text = "\n".join(out_lines)

    agg = seed.get("aggregates", {})
    dm = agg.get("declaration_map", {})
    rep = agg.get("declaration_map_reported_1220", {})
    sur = seed.get("surveys", {})
    nat = sur.get("national", {})
    tokens = {
        "{{UPDATED_AT}}": meta.get("last_checked_note", meta.get("last_checked", "")),
        "{{TOTAL_ASSEMBLIES}}": str(stats["assemblies"]),
        "{{TOTAL_SURVEYS}}": str(stats["stage_counts"]["의견취합"]),
        "{{TOTAL_RECORDS}}": str(stats["total_records"]),
        "{{TOTAL_SIGNATURES}}": str(stats["stage_counts"]["연서명"]),
        "{{TOTAL_DECLARATIONS}}": str(stats["stage_counts"]["시국선언"]),
        "{{PRO_RECORDS}}": str(stats["pro_records"]),
        "{{COEXISTING_UNIS}}": str(len(stats["coexisting_universities"])),
        "{{SCHEDULED_TOTAL}}": str(stats["scheduled_total"]),
        "{{MAP_SCHOOLS}}": str(dm.get("schools_with_declarations", "")),
        "{{MAP_DECLARATIONS}}": str(dm.get("declarations_excluding_anonymous", "")),
        "{{MAP_NOTE}}": f"{dm.get('updated', '')} 기준. 입장별: 비판·우려 {dm.get('by_stance', {}).get('비판·우려', '')}, 지지 {dm.get('by_stance', {}).get('지지', '')}, 그 밖 {dm.get('by_stance', {}).get('그 밖', '')}.",
        "{{MAP_OLD}}": f"{rep.get('schools', '')}개교 {rep.get('declarations', '')}건(비판·우려 {rep.get('by_stance', {}).get('비판·우려', '')}, 지지 {rep.get('by_stance', {}).get('지지', '')}, 기타 {rep.get('by_stance', {}).get('그 밖', '')})",
        "{{NATIONAL_SURVEY}}": f"응답 {nat.get('participants', 0):,}건 중 {nat.get('oppose_impeachment_pct', '')}% 탄핵소추 반대 · {nat.get('participating_schools', '')}개교 참여",
        "{{DASHBOARD_URL}}": dashboard_url,
        "{{BUILT_AT}}": built_at,
        "{{DISCLAIMER}}": meta.get("disclaimer", ""),
        "{{NEUTRALITY_NOTE}}": meta.get("neutrality_note", ""),
    }
    for k, v in tokens.items():
        text = text.replace(k, v)
    # 템플릿 안내용 HTML 주석 블록은 결과 글에서 제거한다.
    import re as _re
    text = _re.sub(r"<!--.*?-->", "", text, flags=_re.S)
    text = _re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"
    return text


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description="대학별 현황판 정적 사이트 빌더")
    ap.add_argument("--dashboard-url", default=DEFAULT_DASHBOARD_URL,
                    help="티스토리 게시글·임베드에 표시할 대시보드 공개 주소")
    ap.add_argument("--out", default=str(DIST_DIR / "index.html"), help="index.html 출력 경로")
    ap.add_argument("--no-tistory", action="store_true", help="티스토리 게시글 렌더링 생략")
    args = ap.parse_args()

    if not DATA_SEED.exists():
        print(f"[ERROR] 데이터 파일이 없습니다: {DATA_SEED}", file=sys.stderr)
        return 1
    seed = load_json(DATA_SEED)
    muse = load_json(DATA_MUSE) if DATA_MUSE.exists() else []

    records, merge_info = merge_data(seed, muse)
    meta = seed.get("meta", {})
    stats = compute_stats(records, seed, meta)

    # JSON 에서 내부용 _seq 는 유지(정렬 tie-break), 나머지 그대로 탑재
    all_dates = sorted(
        {str(r.get("date"))[:10] for r in records if r.get("date")}
        | {s["date"] for s in seed.get("scheduled_assemblies", [])}
    )
    built_at = datetime.now(KST).strftime("%Y-%m-%d %H:%M KST")
    payload = {
        "meta": meta,
        "regions": seed.get("regions", []),
        "universities": records,
        "scheduled_assemblies": seed.get("scheduled_assemblies", []),
        "surveys": seed.get("surveys", {}),
        "aggregates": seed.get("aggregates", {}),
        "stats": stats,
        "allDates": all_dates,
        "built_at": built_at,
        "merge_info": merge_info,
    }
    payload_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")

    title = "조희대 대법원장 탄핵소추 관련 대학별 현황판 — 지역·단계·날짜별 대학가 기록"
    desc = (f"조희대 대법원장 탄핵소추 관련 전국 대학 학생총회·의견조사·시국선언·연서명을 학교·지역·날짜별로 정리한 공개 기록 아카이브. "
            f"총회의결 {stats['assemblies']}개 대학, 시국선언 확인 {seed.get('aggregates', {}).get('declaration_map', {}).get('schools_with_declarations', '—')}개교(집계), "
            f"예정 총회 {stats['scheduled_total']}곳. 마지막 확인 {meta.get('last_checked')}.")
    h1 = "조희대 대법원장 탄핵소추 관련<br>대학별 현황판"

    initial = sorted(records, key=lambda r: (str(r.get("date")), r.get("order_rank") or 99, r["_seq"]), reverse=True)
    initial.sort(key=sort_key, reverse=True)
    page = INDEX_TEMPLATE
    replacements = {
        "@@TITLE@@": esc(title),
        "@@DESCRIPTION@@": esc(desc),
        "@@H1@@": h1,
        "@@UPDATED@@": esc(meta.get("last_checked", "")),
        "@@TOTAL_RECORDS@@": str(stats["total_records"]),
        "@@TOTAL_UNIS@@": str(len({r["name"] for r in records})),
        "@@SCHED_TOTAL@@": str(stats["scheduled_total"]),
        "@@DISCLAIMER@@": esc(meta.get("disclaimer", "")),
        "@@NEUTRALITY_NOTE@@": esc(meta.get("neutrality_note", "")),
        "@@LIMITS@@": esc(meta.get("limits", "")),
        "@@KPIS@@": kpi_html(stats, seed),
        "@@REGION_TABLE@@": region_noscript_table(seed, records),
        "@@TIMELINE@@": timeline_html(records),
        "@@INITIAL_CARDS@@": "".join(card_html(r) for r in initial),
        "@@SCHEDULE@@": schedule_html(seed.get("scheduled_assemblies", [])),
        "@@SURVEYS@@": surveys_html(seed.get("surveys", {})),
        "@@AGGREGATES@@": aggregates_html(seed.get("aggregates", {}), records),
        "@@ASSEMBLY_TABLE@@": static_assembly_table(records),
        "@@ASOF_MAX@@": str(max(0, len(all_dates) - 1)),
        "@@BUILT_AT@@": esc(built_at),
        "@@PAYLOAD@@": payload_json,
    }
    for k, v in replacements.items():
        page = page.replace(k, v)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(page, encoding="utf-8")

    embed_path = out_path.parent / "tistory_embed.html"
    embed_path.write_text(render_embed_html(records, seed, stats, args.dashboard_url, built_at), encoding="utf-8")

    if not args.no_tistory and TISTORY_TEMPLATE.exists():
        tpl = TISTORY_TEMPLATE.read_text(encoding="utf-8")
        post = render_tistory_post(tpl, records, seed, stats, args.dashboard_url, built_at)
        (out_path.parent / "tistory_post.md").write_text(post, encoding="utf-8")

    print("=" * 62)
    print("빌드 완료 (build_site.py)")
    print("=" * 62)
    print(f"seed 레코드: {merge_info['seed_count']} · external_muse 입력: {merge_info['muse_input']} · 병합 추가: {merge_info['muse_merged']} · 중복 건너뜀: {merge_info['muse_dupes_skipped']}")
    print(f"병합 후 레코드: {merge_info['merged_total']} (고유 id {len({r['id'] for r in records})})")
    print("단계별: " + ", ".join(f"{k}={v}" for k, v in stats["stage_counts"].items()))
    print(f"찬성·촉구 기록: {stats['pro_records']}건 / 병존 대학: {len(stats['coexisting_universities'])}곳 ({', '.join(stats['coexisting_universities'])})")
    print(f"예정 총회: {stats['scheduled_total']}곳 · 기준일 범위: {all_dates[0]} ~ {all_dates[-1]}")
    print(f"출력: {out_path} ({out_path.stat().st_size:,} bytes)")
    print(f"출력: {embed_path} ({embed_path.stat().st_size:,} bytes)")
    post_path = out_path.parent / "tistory_post.md"
    if post_path.exists():
        print(f"출력: {post_path} ({post_path.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
