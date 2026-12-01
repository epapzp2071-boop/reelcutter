"""캡컷 초안 → 다시 이 프로그램으로 가져오기.
캡컷에서 컷·자막을 고친 뒤, 내보내기(HDR 색 변환·자막 입히기)는 여기서 하고 싶을 때 쓴다.
가져오는 것:
  트랙 '본편'(없으면 첫 영상 트랙): 원본 조각 → 남길 구간(나머지는 컷), 다른 파일 조각 → 끼워넣기, 전체 배속
  다른 영상 트랙                 : 화면 덮기
  텍스트 트랙                    : 자막(문구·시간), '문구 …' 트랙과 영상 내내 떠 있는 문구 → 고정 문구
가져오지 않는 것: 캡컷의 색보정·필터·효과·글꼴·자막 모양(스타일은 이 프로그램 설정을 그대로 씀).
캡컷 시간 단위는 마이크로초."""
import json
import os
import re
from pathlib import Path

from core.capcut_export import SEC, CapCutError
from core.compose import Ending, Insert, Overlay, Plan, is_image
from core.style import MARK, plain_markup

SPEEDS = [0.5, 0.75, 1.0, 1.1, 1.2, 1.25, 1.3, 1.4, 1.5, 1.75, 2.0]
CONTENT_FILES = ("draft_content.json", "draft_info.json")      # 캡컷 버전에 따라 이름이 다름


def list_drafts(draft_dir: Path) -> list[dict]:
    """초안 폴더의 캡컷 프로젝트 [{name, path, modified}] (최근 고친 것부터)."""
    out = []
    d = Path(draft_dir) if draft_dir else None
    if not d or not d.is_dir():
        return out
    for p in d.iterdir():
        f = next((p / n for n in CONTENT_FILES if (p / n).is_file()), None)
        if p.is_dir() and f:
            out.append({"name": p.name, "path": p, "modified": f.stat().st_mtime})
    return sorted(out, key=lambda x: -x["modified"])


def read_draft(path: Path) -> dict:
    path = Path(path)
    f = next((path / n for n in CONTENT_FILES if (path / n).is_file()), None)
    if not f:
        raise CapCutError(f"캡컷 프로젝트 파일(draft_content.json)이 없습니다: {path}")
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise CapCutError("캡컷 프로젝트 파일을 읽지 못했습니다. 최신 캡컷은 프로젝트를 암호화해 저장하기도 합니다 — "
                          "캡컷을 닫은 뒤 다시 시도하고, 그래도 안 되면 이 초안은 가져올 수 없습니다.")


def _norm(p) -> str:
    return os.path.normcase(os.path.abspath(str(p)))


def same_media(path: str, source: Path, src_size: int | None = None) -> bool:
    """캡컷 소재 경로가 이 원본인지 (같은 경로, 또는 다른 PC에서 만든 초안이면 같은 이름·크기)."""
    if not path:
        return False
    if _norm(path) == _norm(source):
        return True
    if Path(path).name.lower() != Path(source).name.lower():
        return False
    try:
        return Path(path).stat().st_size == (src_size or Path(source).stat().st_size)
    except OSError:
        return True                                     # 그 경로가 이 PC에 없으면 이름만으로 판단


def _text_of(material: dict) -> str:
    c = material.get("content", "")
    try:
        c = json.loads(c).get("text", "") if isinstance(c, str) and c.startswith("{") else c
    except ValueError:
        pass
    return str(c or material.get("base_content") or "").replace("\r", "").strip()


def _font_size(material: dict) -> float | None:
    try:
        return float(json.loads(material["content"])["styles"][0]["size"])
    except (KeyError, ValueError, IndexError, TypeError):
        return material.get("font_size")


def _r(t: float) -> float:
    return round(t, 3)


def snap_speed(sp: float) -> float:
    return min(SPEEDS, key=lambda v: abs(v - sp))


def _key(text: str) -> str:
    """띄어쓰기·줄바꿈·강조 표시를 뺀 글자 (같은 문구인지 비교용)."""
    return re.sub(r"[\s|*]", "", text.replace(MARK, ""))


def keep_markup(orig: str, new: str) -> str | None:
    """원래 고정 문구(강조 * · 줄바꿈 | 포함)에 캡컷에서 바꾼 줄바꿈만 옮긴다. 글자가 다르면 None."""
    out, i = [], 0
    for c in new:
        if c == "\n":
            while out and out[-1] == " ":
                out.pop()
            out.append("|")
            while i < len(orig) and orig[i] in " |":
                i += 1
            continue
        while i < len(orig) and (orig[i] in (MARK, "|") or (orig[i] == " " and c != " ")):
            if orig[i] == MARK:
                out.append(MARK)
            i += 1
        if i < len(orig) and orig[i] == c:
            out.append(c)
            i += 1
        elif c == " ":
            out.append(c)
        else:
            return None
    out += [ch for ch in orig[i:] if ch == MARK]
    return "".join(out) if _key("".join(out)) == _key(orig) else None


def import_draft(draft_path: Path, source: Path, ending: Ending | None = None, src_size: int | None = None) -> dict:
    """캡컷 초안 → 이 릴스 설정.
    반환: {"seg": (s, e), "keeps": [[a, b]], "speed", "speed_raw", "speed_varies", "inserts": [Insert],
           "overlays": [Overlay], "subs": [(s, e, text)] 원본 기준, "texts": [{track, text, start, end, y, size}] 최종 영상 기준,
           "skipped": [설명]}"""
    d = read_draft(draft_path)
    H = (d.get("canvas_config") or {}).get("height") or 1920
    mats = {m["id"]: m for m in (d.get("materials") or {}).get("videos", [])}
    texts = {m["id"]: m for m in (d.get("materials") or {}).get("texts", [])}
    vtracks = [t for t in d.get("tracks", []) if t.get("type") == "video"]
    if not vtracks:
        raise CapCutError("캡컷 프로젝트에 영상 트랙이 없습니다.")
    main = next((t for t in vtracks if t.get("name") == "본편"), vtracks[0])
    segs = sorted(main.get("segments", []), key=lambda s: s["target_timerange"]["start"])
    if not segs:
        raise CapCutError("캡컷 프로젝트의 본편 트랙이 비어 있습니다.")
    skipped = []
    T = max(s["target_timerange"]["start"] + s["target_timerange"]["duration"] for s in segs) / SEC
    ending = ending if ending and ending.active else None
    e0 = T - ending.length if ending else T            # 엔딩 시작 (최종 영상 기준)
    if ending and ending.mode == "append":              # 뒤에 붙인 엔딩 화면은 이 프로그램이 다시 만든다
        segs = [s for s in segs if s["target_timerange"]["start"] / SEC < e0 - 0.02]

    keeps, ins_raw, src_total, tgt_total = [], [], 0.0, 0.0
    for s in segs:
        m = mats.get(s.get("material_id"), {})
        path = m.get("path", "")
        tt, sr = s["target_timerange"], s.get("source_timerange") or s["target_timerange"]
        a, dur, tdur = sr["start"] / SEC, sr["duration"] / SEC, tt["duration"] / SEC
        if s.get("reverse"):
            skipped.append("거꾸로 재생한 조각 (그대로 앞으로 재생됩니다)")
        if same_media(path, source, src_size):
            if keeps and abs(keeps[-1][1] - a) < 0.005:    # 소리만 줄이려고 나눈 조각 등 → 이어 붙인다
                keeps[-1][1] = a + dur
            elif keeps and 0 < keeps[-1][1] - a < 0.1:     # 캡컷이 프레임에 맞추며 생긴 작은 겹침 → 이어진 조각으로 본다
                keeps[-1][1] = a + dur
            else:
                keeps.append([a, a + dur])
            src_total, tgt_total = src_total + dur, tgt_total + tdur
        elif path:
            img = is_image(path) or m.get("type") == "photo"
            ins_raw.append((keeps[-1][1] if keeps else None, Insert(file=path, at=0.0, length=_r(dur),
                                               src_in=0.0 if img else _r(a), audio=(s.get("volume", 1.0) or 0) > 0)))
            src_total, tgt_total = src_total + dur, tgt_total + tdur
    if not keeps:
        raise CapCutError(f"캡컷 프로젝트에서 이 원본 영상({Path(source).name})을 쓴 조각을 찾지 못했습니다.")
    keeps = [[_r(a), _r(b)] for a, b in keeps if b - a > 0.001]
    seg_s, seg_e = keeps[0][0], keeps[-1][1]
    cuts = [(b, a2) for (_, b), (a2, _) in zip(keeps, keeps[1:]) if a2 > b]
    back = [(b, a2) for (_, b), (a2, _) in zip(keeps, keeps[1:]) if a2 < b - 0.005]
    if back:
        skipped.append(f"순서를 바꾸거나 같은 장면을 반복한 조각 {len(back)}곳 (원본 순서대로 이어집니다)")
        keeps = _merge(keeps)
        seg_s, seg_e = keeps[0][0], keeps[-1][1]
        cuts = [(b, a2) for (_, b), (a2, _) in zip(keeps, keeps[1:])]
    inserts = []
    for at, x in ins_raw:                                # 앞 조각의 끝(맨 앞이면 구간 시작)에 끼워 넣는다
        x.at = _r(at) if at is not None else seg_s
        inserts.append(x)
    speed_raw = src_total / tgt_total if tgt_total else 1.0
    speeds = [s.get("speed", 1.0) for s in segs]
    speed = snap_speed(speed_raw)
    plan = Plan(seg_s, seg_e, cuts, inserts, speed)

    overlays = []
    for t in vtracks:
        if t is main:
            continue
        for s in t.get("segments", []):
            m = mats.get(s.get("material_id"), {})
            tt, sr = s["target_timerange"], s.get("source_timerange") or s["target_timerange"]
            ts, te = tt["start"] / SEC, (tt["start"] + tt["duration"]) / SEC
            if not m.get("path") or ts >= e0 - 0.02:
                continue
            a, b = plan.orig_of_view(ts), plan.orig_of_view(min(te, e0))
            if b - a > 0.03:
                img = is_image(m["path"]) or m.get("type") == "photo"
                overlays.append(Overlay(file=m["path"], start=_r(a), end=_r(b),
                                        src_in=0.0 if img else _r(sr["start"] / SEC)))

    subs, fixed = [], []
    drop_end = bool(ending and (ending.mode == "append" or ending.subs))   # 엔딩 자막은 엔딩 설정에 있다
    for t in d.get("tracks", []):
        if t.get("type") != "text":
            continue
        name = t.get("name") or ""
        rows = []
        for s in sorted(t.get("segments", []), key=lambda s: s["target_timerange"]["start"]):
            m = texts.get(s.get("material_id"))
            if not m:
                continue
            tt = s["target_timerange"]
            rows.append((tt["start"] / SEC, (tt["start"] + tt["duration"]) / SEC, _text_of(m), s, m))
        rows = [r for r in rows if r[2]]
        if not rows:
            continue
        whole = len(rows) == 1 and rows[0][1] - rows[0][0] >= 0.8 * T
        if name.startswith("문구 ") or (name != "자막" and whole):     # 고정 문구
            for s0, s1, text, seg, m in rows:
                y = ((seg.get("clip") or {}).get("transform") or {}).get("y", 0.0)
                fixed.append({"track": name, "text": text, "start": _r(s0), "end": _r(s1), "y": y,
                              "size": _font_size(m), "whole": s0 < 0.1 and s1 > T - 0.1})
            continue
        for s0, s1, text, _, _ in rows:
            if drop_end and s0 >= e0 - 0.05:
                continue
            a, b = plan.orig_of_view(s0), plan.orig_of_view(min(s1, e0))
            if b - a >= 0.05:
                subs.append((_r(a), _r(b), text))
    subs.sort()
    return {"seg": (seg_s, seg_e), "keeps": keeps, "speed": speed, "speed_raw": round(speed_raw, 3),
            "speed_varies": max(speeds) - min(speeds) > 0.12, "inserts": inserts, "overlays": overlays,
            "subs": subs, "texts": fixed, "skipped": skipped, "height": H}


def _merge(keeps):
    out = []
    for a, b in sorted(keeps):
        if out and a <= out[-1][1] + 0.005:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def cuts_of_keeps(keeps, seg_s: float, seg_e: float) -> list[tuple]:
    """남길 구간 → 구간 [seg_s, seg_e] 안의 컷 (원본 기준)."""
    out, cur = [], seg_s
    for a, b in sorted(keeps):
        if a > cur + 1e-6:
            out.append((round(cur, 3), round(min(a, seg_e), 3)))
        cur = max(cur, b)
    if seg_e > cur + 1e-6:
        out.append((round(cur, 3), round(seg_e, 3)))
    return [(a, b) for a, b in out if b > a]


def text_position(y: float, size: float | None, base_size: float, lines: int = 1,
                  font_file=None) -> tuple[float, float]:
    """캡컷 글자 위치(transform_y)·크기 → 우리 스타일 (position %, size px). capcut_export.text_params의 반대."""
    from core.style import cc_to_px
    px = cc_to_px(size, font_file) if size else base_size
    center = (y + 1) / 2                                # 화면 아래에서부터 비율
    pos = (center - lines * px / 1920 * 1.25 / 2) * 100
    return round(min(95.0, max(0.0, pos)), 1), int(min(260, max(30, round(px))))   # 레이어 글자 크기 범위


def _similar(a: str, b: str) -> bool:
    from difflib import SequenceMatcher
    a, b = _key(a), _key(b)
    if not a or not b:
        return False
    return a in b or b in a or SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.6


def replace_subtitles(current, new, seg_s: float, seg_e: float):
    """전체 자막에서 이 구간 줄을 캡컷에서 가져온 줄로 바꾼다. 반환: (새 전체 자막, 바뀐 옛 줄).
    구간 끝에 걸친 옛 줄(가운데가 구간 밖)이 가져온 줄과 같은 말이면 옛 줄을 빼고 가져온 줄을 그 끝까지 늘린다
    (안 그러면 마지막·첫 자막이 두 번 나온다). 다른 말이면 구간 밖 부분만 남긴다."""
    new = sorted([list(x) for x in new], key=lambda x: (x[0], x[1]))
    inside, keep = [], []
    for x in current:
        s, e = float(x[0]), float(x[1])
        if seg_s <= (s + e) / 2 <= seg_e:
            inside.append(x)
        elif e > seg_s and s < seg_e:                    # 구간 앞·끝에 걸친 줄
            near = [y for y in new if y[0] < e and y[1] > s]
            twin = next((y for y in (near[::-1] if s >= seg_s else near) if _similar(x[2], y[2])), None)
            inside.append(x)
            if twin is not None:
                twin[0], twin[1] = min(twin[0], s), max(twin[1], e)   # 구간 밖 부분까지 그 줄로
            elif s < seg_s:
                keep.append((s, round(seg_s, 3), x[2]))
            else:
                keep.append((round(seg_e, 3), e, x[2]))
        else:
            keep.append(x)
    return sorted(keep + [tuple(x) for x in new]), inside


__all__ = ["list_drafts", "read_draft", "import_draft", "cuts_of_keeps", "text_position", "replace_subtitles",
           "keep_markup", "snap_speed", "same_media", "plain_markup"]
