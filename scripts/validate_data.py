#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""데이터 검증기 (표준 라이브러리만 사용).

FILES:
  data/universities.json  — {"meta", "regions", "universities": [...], "scheduled_assemblies": [...], ...}
  data/external_muse.json — [...](외부(Muse) 보강 기록 배열)

검사 항목:
  * REQUIRED = ("id", "name", "region", "stage", "date", "sources") 필수 필드
  * 17개 시도(REGIONS) 중 하나인지
  * stage 허용값
  * date 형식 (YYYY-MM-DD 또는 YYYY-MM-DD HH:MM)
  * sources: 비어 있지 않은 배열, 각 항목 label/url/type, URL 형식(http/https), type 허용값
  * votes 합계 검사 — total 과 for+against+abstain+invalid 가 다르면 경고(WARNING)
  * 중복 id — 오류(ERROR, exit 1)
  * 같은 이름+날짜 중복 — 경고(WARNING)
  * scheduled_assemblies 의 필수 필드(id, name, region, date, sources)와 중복 id 오류

종료 코드: 치명적 오류(ERROR)가 있으면 1, 없으면 0.
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

FILES = [Path("data/universities.json"), Path("data/external_muse.json")]

REQUIRED = ("id", "name", "region", "stage", "date", "sources")

REGIONS = (
    "서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종",
    "경기", "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주",
)

# 구·신 명칭과 영문 코드도 받아 준다.
REGION_ALIASES = {
    "서울특별시": "서울", "서울시": "서울", "seoul": "서울",
    "부산광역시": "부산", "busan": "부산",
    "대구광역시": "대구", "daegu": "대구",
    "인천광역시": "인천", "incheon": "인천",
    "광주광역시": "광주", "gwangju": "광주",
    "대전광역시": "대전", "daejeon": "대전",
    "울산광역시": "울산", "ulsan": "울산",
    "세종특별자치시": "세종", "세종시": "세종", "sejong": "세종",
    "경기도": "경기", "gyeonggi": "경기",
    "강원특별자치도": "강원", "강원도": "강원", "gangwon": "강원",
    "충청북도": "충북", "chungbuk": "충북",
    "충청남도": "충남", "chungnam": "충남",
    "전북특별자치도": "전북", "전라북도": "전북", "jeonbuk": "전북",
    "전라남도": "전남", "jeonnam": "전남",
    "경상북도": "경북", "gyeongbuk": "경북",
    "경상남도": "경남", "gyeongnam": "경남",
    "제주특별자치도": "제주", "제주도": "제주", "jeju": "제주",
}

STAGES = ("총회의결", "의견취합", "시국선언", "연서명", "미진행")
SOURCE_TYPES = ("instagram", "news", "survey", "aggregator")

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}( \d{2}:\d{2})?$")
URL_RE = re.compile(r"^https?://[^\s/$.?#].[^\s]*$", re.I)


class Report:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def error(self, msg: str) -> None:
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)


def _find_root() -> Path:
    """스크립트 위치 기준 저장소 루트(스크립트의 부모의 부모)."""
    here = Path(__file__).resolve()
    for cand in (here.parent.parent, Path.cwd(), here.parent):
        if (cand / "data" / "universities.json").exists():
            return cand
    return Path.cwd()


def _canon_region(value: str) -> str | None:
    if value in REGIONS:
        return value
    return REGION_ALIASES.get(value)


def _check_url(url: str) -> bool:
    if not isinstance(url, str) or not url:
        return False
    if not URL_RE.match(url):
        return False
    p = urlparse(url)
    return p.scheme in ("http", "https") and bool(p.netloc)


def _check_sources(rec: dict, label: str, rep: Report) -> None:
    srcs = rec.get("sources")
    if not isinstance(srcs, list) or not srcs:
        rep.error(f"{label}: sources 비어 있음 또는 배열 아님")
        return
    for i, s in enumerate(srcs):
        if not isinstance(s, dict):
            rep.error(f"{label}: sources[{i}] 객체 아님")
            continue
        for key in ("label", "url", "type"):
            if not s.get(key):
                rep.error(f"{label}: sources[{i}] '{key}' 누락")
        if s.get("url") and not _check_url(s["url"]):
            rep.error(f"{label}: sources[{i}] URL 형식 오류: {s.get('url')!r}")
        if s.get("type") and s["type"] not in SOURCE_TYPES:
            rep.error(f"{label}: sources[{i}] type '{s['type']}' 허용값 아님({','.join(SOURCE_TYPES)})")


def _check_votes(rec: dict, label: str, rep: Report) -> None:
    votes = rec.get("votes")
    if votes is None:
        return
    if not isinstance(votes, dict):
        rep.error(f"{label}: votes 객체 아님")
        return
    for k in ("total", "for", "against", "abstain", "invalid"):
        v = votes.get(k)
        if v is not None and (not isinstance(v, int) or isinstance(v, bool) or v < 0):
            rep.error(f"{label}: votes.{k} 값 오류: {v!r}")
    total = votes.get("total")
    parts = [votes.get(k) for k in ("for", "against", "abstain", "invalid")]
    if total is not None and all(isinstance(p, int) for p in parts):
        s = sum(parts)
        if s != total:
            rep.warn(f"{label}: votes 합계 불일치 (total {total} ≠ for+against+abstain+invalid {s})")
    pct = votes.get("for_pct")
    if pct is not None and (not isinstance(pct, (int, float)) or not (0 <= pct <= 100)):
        rep.error(f"{label}: votes.for_pct 범위 오류: {pct!r}")


def _check_record(rec: dict, source_name: str, idx: int, rep: Report) -> str | None:
    if not isinstance(rec, dict):
        rep.error(f"{source_name}[{idx}]: 객체 아님")
        return None
    rid = rec.get("id")
    label = f"{source_name}[{idx}] ({rid or 'id 없음'})"
    for key in REQUIRED:
        if key not in rec or rec.get(key) in (None, "", []):
            rep.error(f"{label}: 필수 필드 '{key}' 누락")
    if not isinstance(rid, str) or not rid.strip():
        rep.error(f"{label}: id는 비어 있지 않은 문자열이어야 함")
        return None
    if rec.get("id") != rec.get("id", "").strip():
        rep.warn(f"{label}: id 앞뒤 공백")
    name = rec.get("name")
    if not isinstance(name, str) or not name.strip():
        rep.error(f"{label}: name 비어 있음")
    region = rec.get("region")
    if region is not None and _canon_region(region) is None:
        rep.error(f"{label}: region '{region}' 이(가) 17개 시도에 없음")
    stage = rec.get("stage")
    if stage is not None and stage not in STAGES:
        rep.error(f"{label}: stage '{stage}' 허용값 아님({','.join(STAGES)})")
    date = rec.get("date")
    if not isinstance(date, str) or not DATE_RE.match(date):
        rep.error(f"{label}: date 형식 오류 '{date}' (YYYY-MM-DD 또는 YYYY-MM-DD HH:MM)")
    if "sources" in rec:
        _check_sources(rec, label, rep)
    _check_votes(rec, label, rep)
    return rid


def _check_scheduled(item: dict, idx: int, rep: Report) -> str | None:
    if not isinstance(item, dict):
        rep.error(f"scheduled[{idx}]: 객체 아님")
        return None
    label = f"scheduled[{idx}] ({item.get('id') or 'id 없음'})"
    for key in ("id", "name", "region", "date", "sources"):
        if key not in item or item.get(key) in (None, "", []):
            rep.error(f"{label}: 필수 필드 '{key}' 누락")
    rid = item.get("id")
    if item.get("region") is not None and _canon_region(item.get("region")) is None:
        rep.error(f"{label}: region '{item.get('region')}' 이(가) 17개 시도에 없음")
    if item.get("date") is not None and not (isinstance(item["date"], str) and DATE_RE.match(item["date"])):
        rep.error(f"{label}: date 형식 오류 '{item.get('date')}'")
    if "sources" in item:
        _check_sources(item, label, rep)
    return rid


def main() -> int:
    root = _find_root()
    rep = Report()
    all_ids: dict[str, str] = {}
    name_date: dict[tuple[str, str], list[str]] = {}
    rows: list[tuple[str, dict]] = []
    per_file_counts: Counter[str] = Counter()
    stage_counts: Counter[str] = Counter()
    region_counts: Counter[str] = Counter()

    for rel in FILES:
        path = root / rel
        if not path.exists():
            rep.error(f"파일 없음: {rel}")
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            rep.error(f"{rel}: JSON 파싱 실패 — {e}")
            continue

        if rel.name == "universities.json":
            if not isinstance(data, dict):
                rep.error(f"{rel}: 최상위는 객체여야 함")
                continue
            # 17개 시도 표
            regions = data.get("regions")
            if isinstance(regions, list):
                names = [r.get("name") for r in regions if isinstance(r, dict)]
                if len(names) != 17 or set(names) != set(REGIONS):
                    rep.error(f"{rel}: regions 목록이 17개 시도와 일치하지 않음: {len(names)}개")
            else:
                rep.error(f"{rel}: regions 배열 누락")
            unis = data.get("universities")
            if not isinstance(unis, list):
                rep.error(f"{rel}: universities 배열 누락")
                unis = []
            for i, rec in enumerate(unis):
                rid = _check_record(rec, rel.name, i, rep)
                if isinstance(rec, dict):
                    rows.append((rel.name, rec))
                    per_file_counts[rel.name] += 1
                    stage_counts[str(rec.get("stage"))] += 1
                    if rec.get("region") in REGIONS:
                        region_counts[rec["region"]] += 1
                    if rid:
                        if rid in all_ids:
                            rep.error(f"중복 id '{rid}': {all_ids[rid]} ↔ {rel.name}")
                        all_ids[rid] = rel.name
                    nm = str(rec.get("name", "")).strip()
                    dt = str(rec.get("date", ""))[:10]
                    if nm and dt:
                        name_date.setdefault((nm, dt), []).append(rid or "?")
            sched = data.get("scheduled_assemblies")
            if isinstance(sched, list):
                for i, item in enumerate(sched):
                    rid = _check_scheduled(item, i, rep)
                    if rid:
                        if rid in all_ids:
                            rep.error(f"중복 id '{rid}': {all_ids[rid]} ↔ {rel.name} scheduled")
                        all_ids[rid] = f"{rel.name}#scheduled"
        else:
            # external_muse.json: 배열
            if not isinstance(data, list):
                rep.error(f"{rel}: 최상위는 배열이어야 함")
                continue
            for i, rec in enumerate(data):
                rid = _check_record(rec, rel.name, i, rep)
                if isinstance(rec, dict):
                    rows.append((rel.name, rec))
                    per_file_counts[rel.name] += 1
                    stage_counts[str(rec.get("stage"))] += 1
                    if rec.get("region") in REGIONS:
                        region_counts[rec["region"]] += 1
                    if rid:
                        if rid in all_ids:
                            rep.error(f"중복 id '{rid}': {all_ids[rid]} ↔ {rel.name}")
                        all_ids[rid] = rel.name
                    nm = str(rec.get("name", "")).strip()
                    dt = str(rec.get("date", ""))[:10]
                    if nm and dt:
                        name_date.setdefault((nm, dt), []).append(rid or "?")

    # 같은 이름+날짜 경고
    for (nm, dt), ids in sorted(name_date.items()):
        if len(ids) > 1:
            rep.warn(f"같은 이름+날짜: {nm} {dt} → id {', '.join(ids)}")

    # 요약 출력
    print("=" * 66)
    print("데이터 검증 결과 (validate_data.py)")
    print("=" * 66)
    print(f"검사 파일: {', '.join(str(f) for f in FILES)}")
    print(f"레코드 수: " + ", ".join(f"{k}={v}" for k, v in per_file_counts.items()) + f" / 합계={sum(per_file_counts.values())}")
    print(f"고유 id 수: {len([k for k, v in all_ids.items() if '#' not in v])}")
    print("단계별: " + ", ".join(f"{k}={v}" for k, v in stage_counts.most_common()))
    print("지역별: " + ", ".join(f"{k}={region_counts.get(k, 0)}" for k in REGIONS))
    print("-" * 66)
    if rep.warnings:
        print(f"경고(WARNING) {len(rep.warnings)}건")
        for w in rep.warnings:
            print("  [WARN]", w)
    else:
        print("경고(WARNING) 0건")
    if rep.errors:
        print(f"오류(ERROR) {len(rep.errors)}건")
        for e in rep.errors:
            print("  [ERROR]", e)
    else:
        print("오류(ERROR) 0건")
    print("-" * 66)
    if rep.errors:
        print("검증 실패: 치명적 오류가 있어 종료 코드 1을 반환합니다.")
        return 1
    print("검증 통과: 치명적 오류 없음 (exit 0)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
