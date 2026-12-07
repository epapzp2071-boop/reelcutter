"""내 편집 학습: 처음 자동으로 만든 것과, 내가 고쳐서 최종으로 내보낸 것을 비교해 다음부터 처음부터 그렇게 만든다.

배우는 것 (작업 폴더의 모든 작업 · 제작 기록 history.json 기준, 최근 작업일수록 크게):
  - 템포(무음 컷): 내보낼 때 쓴 템포 설정 → '내 스타일' 템포 (숫자는 가중 중앙값, 켜고 끄는 칸은 가중 다수결)
  - 배속: 내보낼 때 쓴 배속 (가중 최빈값)
  - 자막: 원래 SRT와 최종 자막을 내보낸 구간 안에서 비교 → 따옴표 빼기, 자주 지운 말버릇, 반복해서 고친 낱말
  - 후보 고르기: 내보낸 후보와 고르지 않은 후보(제목·첫 마디·길이) → AI 추천 때 참고 자료로
  - 구간 경계: AI가 처음 준 시작·끝(ai_start·ai_end, 이 기능부터 저장)과 최종 구간의 차이 → 새 후보에 그만큼 미리 적용

결과는 작업 폴더의 learned_profile.json (git에 올리지 않음). 학습은 몇 초 안에 끝나 언제든 다시 할 수 있다."""
import difflib
import json
import math
import re
import statistics
import time
from collections import Counter, defaultdict
from pathlib import Path

from core import paths

PROFILE_FILE = "learned_profile.json"
HALF_LIFE_DAYS = 45.0            # 이만큼 지난 작업은 무게 절반
MIN_EXPORTS = 3                   # 이보다 적으면 템포·배속은 배우지 않는다
TEMPO_NUM = ("threshold_db", "min_silence", "padding", "gap_min", "gap_pad", "protect_db")
TEMPO_BOOL = ("sub_gaps", "cut_removed", "protect_subs")
QUOTES = "'\"‘’“”"
_PUNCT = re.compile(r"[\s.,!?~…·'\"‘’“”]+")


# ── 모으기 ────────────────────────────────────────────────────────

def _load(p: Path):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def collect(ws: Path | None = None) -> list[dict]:
    """작업마다 {"dir", "project", "exports": [릴스마다 가장 최근 기록]}. 예전 파일을 나중에 찾아 넣은 기록(auto)은 뺀다."""
    ws = Path(ws or paths.workspace())
    out = []
    for d in sorted(p for p in ws.iterdir() if p.is_dir()) if ws.is_dir() else []:
        pj, hist = _load(d / "project.json"), _load(d / "history.json")
        if not isinstance(pj, dict):
            continue
        latest = {}
        for r in hist if isinstance(hist, list) else []:
            if r.get("auto") or not r.get("clip_id") or not r.get("seg"):
                continue
            k = r["clip_id"]
            if k not in latest or (r.get("created") or 0) >= (latest[k].get("created") or 0):
                latest[k] = r
        out.append({"dir": d, "project": pj, "exports": list(latest.values())})
    return out


def _weight(created: float | None, now: float) -> float:
    if not created:
        return 0.5
    days = max(0.0, (now - created) / 86400)
    return 0.5 ** (days / HALF_LIFE_DAYS)


def _wmedian(pairs):
    pairs = sorted((v, w) for v, w in pairs if v is not None)
    if not pairs:
        return None
    half, acc = sum(w for _, w in pairs) / 2, 0.0
    for v, w in pairs:
        acc += w
        if acc >= half:
            return v
    return pairs[-1][0]


def _wmode(pairs):
    c = defaultdict(float)
    for v, w in pairs:
        c[v] += w
    return max(c.items(), key=lambda x: x[1])[0] if c else None


# ── 자막 비교 ────────────────────────────────────────────────────

def _norm(tok: str) -> str:
    return _PUNCT.sub("", tok)


def _words(rows) -> list[str]:
    return " ".join(str(t).replace("||", " ").replace("|", " ").replace("\n", " ") for t in rows).split()


def sub_diffs(orig_rows, final_rows) -> dict:
    """원래 자막 낱말과 최종 자막 낱말 비교 → {"quotes": [바뀐 수, 따옴표 낱말 수], "deleted": Counter, "fixes": Counter}."""
    a, b = _words(orig_rows), _words(final_rows)
    quoted = sum(1 for w in a if any(q in w for q in QUOTES))
    out = {"quotes": [0, quoted], "deleted": Counter(), "fixes": Counter()}
    # 부호(따옴표·마침표)를 뺀 낱말로 맞춰 본다 → 따옴표만 뺀 낱말은 '같음', 그 옆에서 지운 말은 따로 '지움'으로 잡힌다
    sm = difflib.SequenceMatcher(None, [_norm(w) for w in a], [_norm(w) for w in b], autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            out["quotes"][0] += sum(1 for x, y in zip(a[i1:i2], b[j1:j2])
                                    if any(q in x for q in QUOTES) and not any(q in y for q in QUOTES))
        elif op == "replace" and i2 - i1 == j2 - j1:
            for x, y in zip(a[i1:i2], b[j1:j2]):
                if _norm(x) and _norm(y) and _norm(x) != _norm(y):
                    out["fixes"][(_norm(x), _norm(y))] += 1
        elif op == "delete" and i2 - i1 <= 2:
            key = " ".join(_norm(w) for w in a[i1:i2]).strip()
            if key:
                out["deleted"][key] += 1
    return out


def _in_segs(rows, segs):
    return [r for r in rows if any(float(r[1]) > s and float(r[0]) < e for s, e in segs)]


# ── 학습 ─────────────────────────────────────────────────────────

def learn(ws: Path | None = None, now: float | None = None, read_srt=None) -> dict:
    """작업 폴더 전체에서 배운다. read_srt(path) → [(s, e, text)] (없으면 core.subtitles.read_srt)."""
    now = now or time.time()
    if read_srt is None:
        from core.subtitles import read_srt as _rs

        def read_srt(p):
            return [(x.start, x.end, x.text) for x in _rs(Path(p))]
    data = collect(ws)
    tempo_pairs, speed_pairs, seg_lens, out_lens, shifts = defaultdict(list), [], [], [], []
    quotes, deleted, fixes = [0, 0], Counter(), Counter()
    picked, skipped = [], []
    n_exports = 0
    for item in data:
        pj, exports = item["project"], item["exports"]
        if not exports:
            continue
        cands = {h.get("id"): h for h in pj.get("highlights") or []}
        for r in exports:
            n_exports += 1
            w = _weight(r.get("created"), now)
            c = r.get("clip") or {}
            t = c.get("tempo")
            if isinstance(t, dict):
                for f in TEMPO_NUM + TEMPO_BOOL:
                    if f in t:
                        tempo_pairs[f].append((t[f], w))
            speed_pairs.append((round(float(c.get("speed") or 1.0), 2), w))
            s, e = float(r["seg"][0]), float(r["seg"][1])
            seg_lens.append((e - s, w))
            if r.get("duration"):
                out_lens.append((float(r["duration"]), w))
            h = cands.get(r["clip_id"])
            if h and h.get("title"):
                picked.append({"title": h.get("title"), "hook": h.get("hook", ""), "len": round(e - s),
                               "out": round(float(r.get("duration") or 0)), "t": r.get("created") or 0})
            ai = h if h and "ai_start" in h else None
            if ai:                                    # AI가 처음 준 경계와 최종 경계
                shifts.append((s - float(ai["ai_start"]), e - float(ai["ai_end"]), w))
        done = {r["clip_id"] for r in exports}
        for h in pj.get("highlights") or []:
            if h.get("id") not in done and h.get("title"):
                skipped.append({"title": h.get("title"), "hook": h.get("hook", ""),
                                "len": round(float(h.get("end", 0)) - float(h.get("start", 0)))})
        srt, final = pj.get("subtitles_srt"), pj.get("subtitles_edited")
        if srt and final and Path(srt).is_file():
            try:
                orig = read_srt(srt)
            except Exception:
                orig = []
            segs = [(float(r["seg"][0]), float(r["seg"][1])) for r in exports]
            d = sub_diffs([x[2] for x in _in_segs(orig, segs)], [x[2] for x in _in_segs(final, segs)])
            quotes[0] += d["quotes"][0]
            quotes[1] += d["quotes"][1]
            deleted.update(d["deleted"])
            fixes.update(d["fixes"])

    prof = {"version": 1, "learned_at": round(now, 1), "projects": sum(1 for x in data if x["exports"]),
            "exports": n_exports}
    if n_exports >= MIN_EXPORTS:
        tp = {}
        for f in TEMPO_NUM:
            v = _wmedian(tempo_pairs[f])
            if v is not None:
                tp[f] = round(float(v), 3)
        for f in TEMPO_BOOL:
            v = _wmode(tempo_pairs[f])
            if v is not None:
                tp[f] = bool(v)
        if tp:
            prof["tempo"] = tp
        prof["speed"] = _wmode(speed_pairs)
    if seg_lens:
        lens = sorted(v for v, _ in seg_lens)
        prof["seg_len"] = {"median": round(_wmedian(seg_lens), 1), "p25": round(lens[len(lens) // 4], 1),
                           "p75": round(lens[(len(lens) * 3) // 4], 1)}
    if out_lens:
        prof["out_len"] = round(_wmedian(out_lens), 1)
    prof["subs"] = {
        "strip_quotes": quotes[1] >= 3 and quotes[0] / max(1, quotes[1]) >= 0.5,
        "quote_stats": quotes,
        "fillers": [w for w, n in deleted.most_common() if n >= 2 and len(w) <= 4][:15],
        "fixes": {a: b for (a, b), n in fixes.most_common() if n >= 3}}
    if len(shifts) >= 3:
        ws_ = [x[2] for x in shifts]
        prof["shift"] = {"start": round(_wmedian([(x[0], x[2]) for x in shifts]), 2),
                         "end": round(_wmedian([(x[1], x[2]) for x in shifts]), 2), "n": len(shifts),
                         "weight": round(sum(ws_), 2)}
    picked.sort(key=lambda x: -x["t"])
    prof["picked"] = [{k: v for k, v in p.items() if k != "t"} for p in picked[:12]]
    prof["skipped"] = skipped[-12:]
    return prof


# ── 저장·불러오기 ─────────────────────────────────────────────────

def profile_path(ws: Path | None = None) -> Path:
    return Path(ws or paths.workspace()) / PROFILE_FILE


def save(prof: dict, ws: Path | None = None) -> Path:
    p = profile_path(ws)
    p.write_text(json.dumps(prof, ensure_ascii=False, indent=1), encoding="utf-8")
    return p


def load(ws: Path | None = None) -> dict:
    d = _load(profile_path(ws))
    return d if isinstance(d, dict) else {}


def stale(ws: Path | None = None) -> bool:
    """제작 기록이 학습 뒤에 더 생겼는지."""
    prof, ws = load(ws), Path(ws or paths.workspace())
    if not prof:
        return True
    try:
        newest = max((p.stat().st_mtime for p in ws.glob("*/history.json")), default=0)
    except OSError:
        return False
    return newest > prof.get("learned_at", 0) + 1


def refresh(ws: Path | None = None) -> dict:
    """필요하면 다시 배우고 저장한다 (몇 초)."""
    if not stale(ws):
        return load(ws)
    prof = learn(ws)
    try:
        save(prof, ws)
    except OSError:
        pass
    return prof


# ── 적용 ─────────────────────────────────────────────────────────

def tempo_dict(prof: dict) -> dict | None:
    """배운 템포 설정 (core.tempo.Tempo 칸). 없으면 None."""
    t = prof.get("tempo")
    return {"preset": "learned", **t} if t else None


def apply_to_candidates(items: list[dict], prof: dict, duration: float | None = None) -> list[dict]:
    """새 후보에: AI가 준 경계를 ai_start·ai_end로 남기고(다음 학습용), 배운 경계 차이·배속·템포를 미리 넣는다."""
    out = []
    sh = prof.get("shift") or {}
    for h in items:
        h = dict(h)
        h.setdefault("ai_start", h.get("start"))
        h.setdefault("ai_end", h.get("end"))
        if sh and h.get("start") is not None:
            s = max(0.0, float(h["start"]) + float(sh.get("start", 0)))
            e = float(h["end"]) + float(sh.get("end", 0))
            if duration:
                e = min(e, duration)
            if e - s >= 5:
                h["start"], h["end"] = round(s, 3), round(e, 3)
        if prof.get("speed") and "speed" not in h:
            h["speed"] = prof["speed"]
        if tempo_dict(prof) and "tempo" not in h:
            h["tempo"] = tempo_dict(prof)
        out.append(h)
    return out


def guide_text(prof: dict) -> str:
    """AI 추천 때 붙이는 참고 (이 사용자가 실제로 고른 것)."""
    if not prof.get("picked"):
        return ""
    lines = ["# 이 채널에서 실제로 릴스로 만든 후보 (참고: 이런 결의 구간을 우선)"]
    lines += [f"- 「{p['title']}」 첫 마디: {p['hook'] or '-'} (원본 {p['len']}초 → 완성 {p['out']}초)"
              for p in prof["picked"][:8]]
    if prof.get("skipped"):
        lines.append("# 추천됐지만 만들지 않은 후보 (이런 결은 덜 우선)")
        lines += [f"- 「{p['title']}」" for p in prof["skipped"][:6]]
    if prof.get("seg_len"):
        sl = prof["seg_len"]
        lines.append(f"# 길이: 실제로 만든 구간은 원본 기준 보통 {sl['p25']:.0f}~{sl['p75']:.0f}초 (가운데 {sl['median']:.0f}초)")
    return "\n".join(lines)


def clean_subs(rows, prof: dict, seg_s: float, seg_e: float):
    """구간 자막을 배운 대로 다듬는다: 따옴표 빼기, 줄 앞·뒤 말버릇 지우기, 반복해서 고친 낱말 바꾸기.
    반환 (새 전체 자막, 바뀐 것 [(시작, 전, 후)])."""
    sp = prof.get("subs") or {}
    fillers, fixes = set(sp.get("fillers") or []), sp.get("fixes") or {}
    strip_q = bool(sp.get("strip_quotes"))
    out, changes = [], []
    for row in rows:
        s, e, text = float(row[0]), float(row[1]), str(row[2])
        if not (e > seg_s and s < seg_e):
            out.append(tuple(row[:3]))
            continue
        new = text
        if strip_q:
            new = re.sub(f"[{QUOTES}]", "", new)
        if fixes:
            new = " ".join(_fix_word(w, fixes) for w in new.split(" "))
        if fillers:
            toks = new.split(" ")
            while len(toks) > 1 and _norm(toks[0]) in fillers:
                toks.pop(0)
            while len(toks) > 1 and _norm(toks[-1]) in fillers:
                toks.pop()
            new = " ".join(toks)
        new = re.sub(r" {2,}", " ", new).strip()
        if new and new != text:
            changes.append((s, text, new))
        out.append((s, e, new or text) + tuple(row[3:]))
    return out, changes


def _fix_word(w: str, fixes: dict) -> str:
    core = _norm(w)
    if core in fixes:
        return w.replace(core, fixes[core]) if core in w else fixes[core]
    return w


def summary(prof: dict) -> list[str]:
    """화면에 보여 줄 '배운 것' 줄들."""
    if not prof:
        return []
    out = [f"내보낸 릴스 {prof.get('exports', 0)}편 (작업 {prof.get('projects', 0)}개)에서 배웠습니다."]
    if prof.get("speed"):
        out.append(f"배속: {prof['speed']:g}배")
    t = prof.get("tempo")
    if t:
        out.append(f"템포: 무음 기준 {t.get('threshold_db', 0):g}dB · 최소 무음 {t.get('min_silence', 0):g}초 · "
                   f"앞뒤 여유 {t.get('padding', 0):g}초 · 자막 틈 자르기 {'켬' if t.get('sub_gaps') else '끔'}"
                   f"(틈 {t.get('gap_min', 0):g}초 이상, 여유 {t.get('gap_pad', 0):g}초)")
    if prof.get("seg_len"):
        sl = prof["seg_len"]
        out.append(f"고른 구간 길이: 원본 {sl['p25']:.0f}~{sl['p75']:.0f}초"
                   + (f" → 완성 보통 {prof['out_len']:.0f}초" if prof.get("out_len") else ""))
    sp = prof.get("subs") or {}
    if sp.get("strip_quotes"):
        out.append(f"자막: 따옴표를 빼 왔습니다 ({sp['quote_stats'][0]}/{sp['quote_stats'][1]}곳)")
    if sp.get("fillers"):
        out.append("자주 지운 말버릇: " + ", ".join(sp["fillers"]))
    if sp.get("fixes"):
        out.append("반복해서 고친 낱말: " + ", ".join(f"{a} → {b}" for a, b in list(sp["fixes"].items())[:10]))
    if prof.get("shift"):
        s = prof["shift"]
        out.append(f"AI 구간 경계: 시작 {s['start']:+.1f}초, 끝 {s['end']:+.1f}초 고쳐 왔습니다 ({s['n']}편)")
    else:
        out.append("AI 구간 경계: 아직 배울 기록이 없습니다 (이번부터 AI가 처음 준 경계를 남겨 다음 학습에 씁니다)")
    return out
