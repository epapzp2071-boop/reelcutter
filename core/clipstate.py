"""릴스(clip) 설정의 '상태'를 한곳에서 읽고 바꾼다.
clip은 project.json에 저장되는 dict라서, 어떤 키가 있느냐로 동작이 갈리는 곳이 많았다 (암묵적 상태 머신).
화면(app.py)·내보내기·테스트·AI 도우미가 같은 규칙을 쓰도록 여기서만 판단한다. Streamlit을 쓰지 않는다.

상태 지도 (자세한 설명은 CLAUDE.md '10. 상태 지도'):
  컷 방식   CutMode: capcut(캡컷에서 가져온 조각) > tempo(릴스별 템포) > legacy(영상 전체 무음 컷)
  엔딩      ending_kind: off | over | continue | fast | freeze | file
  화자 색   speakers_on / off (끄면 speakers_saved에 보관해 다시 켤 때 그대로)
  자막 줄 모양  레이어(line_layers) > 화자(line_speakers) > 기본 — core.export.line_layer_id"""
from enum import Enum

from core.compose import Ending


class CutMode(str, Enum):
    CAPCUT = "capcut"        # 캡컷에서 가져온 조각만 쓴다 (clip["keeps"]). 템포 설정은 쉬고 있다
    TEMPO = "tempo"          # 이 릴스의 템포 설정으로 자른다 (clip["tempo"], 없으면 기본 프리셋)
    LEGACY = "legacy"        # 예전 방식: ① 단계에서 영상 전체에 정한 무음 컷(project.cuts)


CUT_LABEL = {CutMode.CAPCUT: "캡컷에서 가져온 컷", CutMode.TEMPO: "템포 컷", CutMode.LEGACY: "영상 전체 무음 컷(예전 방식)"}


def cut_label(clip: dict, has_project_cuts: bool = False) -> str:
    """화면에 보일 컷 방식 이름. 남길 구간(keeps)은 캡컷에서 가져왔거나 타임라인에서 직접 다듬은 것."""
    mode = cut_mode(clip, has_project_cuts)
    if mode is CutMode.CAPCUT and clip.get("keeps_source") == "timeline":
        return "직접 다듬은 컷"
    return CUT_LABEL[mode]


def cut_mode(clip: dict, has_project_cuts: bool = False) -> CutMode:
    """이 릴스를 무엇으로 자르는지. 우선순위: 캡컷 조각 > 릴스 템포 > (템포를 정한 적 없고 전체 컷이 있으면) 예전 방식."""
    if clip.get("keeps"):
        return CutMode.CAPCUT
    if clip.get("tempo") or not has_project_cuts:
        return CutMode.TEMPO
    return CutMode.LEGACY


def use_tempo(clip: dict, tempo: dict | None = None) -> None:
    """템포 컷으로 바꾼다 (캡컷·직접 다듬은 조각은 버림). tempo를 주면 그 설정으로."""
    clip.pop("keeps", None)
    clip.pop("keeps_source", None)
    if tempo is not None:
        clip["tempo"] = tempo


def use_capcut_keeps(clip: dict, keeps: list, source: str = "capcut") -> None:
    """남길 조각으로 자르게 한다 — 캡컷에서 가져왔거나(source="capcut") 타임라인에서 다듬은 것("timeline").
    템포 설정은 남겨 둬 '템포 컷으로' 돌아갈 수 있다."""
    clip["keeps"] = [[round(float(a), 3), round(float(b), 3)] for a, b in keeps]
    clip["keeps_source"] = source


def ending_kind(clip_or_ending) -> str:
    """off | over(마지막 부분 위에) | continue | fast(원본 빨리감기) | freeze | file."""
    e = clip_or_ending if isinstance(clip_or_ending, Ending) else Ending.from_dict((clip_or_ending or {}).get("ending"))
    if not e.active:
        return "off"
    return "over" if e.mode == "over" else (e.picture if e.picture in ("continue", "fast", "freeze", "file") else "continue")


ENDING_LABEL = {"over": "엔딩 멘트(마지막 부분 위)", "continue": "엔딩 멘트", "freeze": "엔딩 멘트(멈춘 화면)",
                "file": "엔딩 멘트(다른 영상)", "fast": "⏩ 빨리감기 엔딩"}


def speakers_on(clip: dict) -> bool:
    return bool(clip.get("speakers"))


def set_speakers(clip: dict, on: bool, defaults: list | None = None) -> None:
    """화자별 색 켜기/끄기. 끄면 이름·색을 speakers_saved에 보관하고, 다시 켜면 되살린다 (줄 지정은 그대로 둔다)."""
    if on and not clip.get("speakers"):
        clip["speakers"] = clip.pop("speakers_saved", None) or list(defaults or [])
    elif not on and clip.get("speakers"):
        clip["speakers_saved"] = clip.pop("speakers")


def summary(clip: dict, has_project_cuts: bool = False, with_cut: bool = False) -> list[str]:
    """릴스 설정 한 줄 요약에 쓸 조각들 (화면의 상태 줄·제작 기록)."""
    bits = []
    if with_cut:
        bits.append(cut_label(clip, has_project_cuts))
    if clip.get("speed", 1.0) != 1.0:
        bits.append(f"배속 {clip['speed']:g}x")
    if clip.get("layers"):
        bits.append(f"자막 레이어 {len(clip['layers'])}")
    if speakers_on(clip):
        bits.append(f"화자 {len(clip['speakers'])}명")
    if clip.get("inserts"):
        bits.append(f"끼워넣기 {len(clip['inserts'])}")
    if clip.get("overlays"):
        bits.append(f"덮기 {len(clip['overlays'])}")
    kind = ending_kind(clip)
    if kind != "off":
        e = Ending.from_dict(clip.get("ending"))
        bits.append(ENDING_LABEL[kind] + (f" {e.ff_speed:g}배·{e.length:g}초" if kind == "fast" else ""))
    if (clip.get("thumbnail") or {}).get("text"):
        bits.append("썸네일")
    return bits


def problems(clip: dict, duration: float | None = None) -> list[str]:
    """지금 설정으로는 뜻대로 안 나오는 것들 (화면에서 미리 알려 주기)."""
    out = []
    e = Ending.from_dict(clip.get("ending"))
    if e.fast and duration and e.fast_range()[1] > duration + 0.05:
        out.append(f"빨리감기 엔딩에 쓸 원본이 {e.fast_range()[1] - duration:.1f}초 모자랍니다 — 시작점을 앞당기거나 배속·길이를 줄이세요.")
    if not e.enabled and e.picture == "fast" and (clip.get("ending") or {}).get("ff_speed"):
        out.append("빨리감기 엔딩을 설정해 두었지만 '엔딩 멘트 넣기'가 꺼져 있어 영상에 들어가지 않습니다.")
    ids = {s.get("id") for s in clip.get("speakers") or []}
    if ids and any(v not in ids for v in (clip.get("line_speakers") or {}).values()):
        out.append("지운 화자를 가리키는 자막 줄이 있습니다 (그 줄은 첫 화자 색으로 나옵니다).")
    return out
