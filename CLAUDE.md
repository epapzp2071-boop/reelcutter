# CLAUDE.md — 릴스 편집 자동화 프로그램 (ReelCutter)

> 이 문서는 Claude Code가 작업을 시작하기 전에 가장 먼저 읽는 설계 문서다.
> 작업은 반드시 **아래 "개발 단계(Phase)" 순서대로** 진행하고, 각 단계의 완료 기준을 통과한 뒤 다음 단계로 넘어간다.

---

## 0. 한 줄 요약

(개정 2026-10-07: AI 연결을 Claude API → **Claude Code 구독(`claude -p`) 기본 + 복사·붙여넣기 대체** 구조로 변경. API 키 불필요.)

원본 영상(+ 브루 SRT)을 넣으면 ① 말 없는 "마" 구간을 데시벨 기준으로 찾아 자를 목록을 만들고, ② 자막 텍스트에서 스토리텔링이 있는 릴스 후보 구간을 AI가 추천하고, ③ 사용자가 후보를 클릭하면 그 구간만 무음 컷 + 자막이 적용된 미리보기를 보여주고, ④ 9:16 mp4 + SRT(선택: 캡컷 프로젝트)로 내보내는 Windows용 로컬 프로그램.

## 1. 환경과 전제

- OS: **Windows 10/11** (개발·실행 모두). 경로에 한글·공백이 들어갈 수 있다고 가정한다.
- 언어: **Python 3.11+** (개정 2026-10-19: 3.11에서 확인, setup.ps1도 3.11 이상 요구). Streamlit 1.65 이상(1.65·1.66 확인)
- 필수 외부 도구: **ffmpeg / ffprobe** (`winget install Gyan.FFmpeg`). 시작 시 `shutil.which("ffmpeg")`로 확인하고 없으면 설치 방법을 안내하는 오류를 띄운다.
- 화면(UI): **Streamlit** (로컬 브라우저에서 실행). 단, 화면 코드와 처리 로직은 반드시 분리한다(나중에 UI를 바꿀 수 있게).
- 영상 언어: **한국어**.
- 자막 원천: 기본은 **브루(Vrew)에서 원본 영상으로 만든 SRT**. 이후 Phase 6에서 faster-whisper 자동 생성 옵션 추가.
- AI: **API 키 없이 동작하는 것이 기본**이다. AI 호출은 "연결 방식(provider)"으로 추상화하고 아래 순서로 지원한다 (5.4 참고).
  1. `claude_cli` (기본): 사용자의 **Claude Code(Pro/Max 구독 로그인)** 를 `claude -p`로 실행해 답을 받는다. API 키 불필요.
  2. `manual` (자동 대체): 프롬프트+자막을 복사해 claude.ai에 붙여넣고, 받은 JSON을 다시 붙여넣는 방식. 설치·로그인 불필요.
  3. `anthropic_api` (선택, 나중에): API 키가 있을 때만.
  4. `ollama` (선택, 나중에): 로컬 모델(예: EXAONE 3.5). 무료·오프라인이지만 품질이 낮고 **비상업(NC) 라이선스**.
- 설정은 `.env`의 `LLM_PROVIDER`(기본 `claude_cli`), `CLAUDE_MODEL`(비우면 Claude Code 기본 모델)로 한다.
- Claude Code 준비: 공식 설치 프로그램으로 설치(`claude.exe`) → 터미널에서 `claude` 실행 → 구독 계정으로 로그인 1회.

## 2. 가장 중요한 설계 원칙 (절대 어기지 말 것)

1. **모든 시간은 원본 영상 기준으로 저장한다.** 무음 컷은 실제로 영상을 자르지 않고 "컷 목록(EDL, JSON)"으로만 보관한다. 실제 자르기는 **내보내기 시점에 한 번만** 한다.
   - 이유: 먼저 자르면 자막(원본 기준) 시간이 어긋나고, 재인코딩이 반복돼 느리고 화질이 떨어진다.
2. **캡컷을 분석 도구로 쓰지 않는다.** 캡컷은 파형/데시벨을 외부로 내보내는 공식 방법이 없다. 오디오는 ffmpeg로 직접 분석한다.
3. **캡컷 프로젝트 파일(draft_content.json) 직접 조작은 선택 기능**이다. 구조가 비공개이고 버전에 따라 암호화될 수 있으므로, 핵심 기능은 캡컷 없이 동작해야 한다.
4. **원본 파일은 절대 수정하지 않는다.** 모든 결과물은 `workspace/<프로젝트명>/` 아래에 만든다.
5. 시간 단위는 내부적으로 **초(float, 소수점 3자리)**. 캡컷 내보내기 때만 마이크로초(int)로 변환한다.
6. **`claude` 하위 프로세스에는 `ANTHROPIC_API_KEY` / `ANTHROPIC_AUTH_TOKEN`을 절대 넘기지 않는다.** 이 값이 있으면 Claude Code가 구독 대신 API로 과금한다. 또한 `--bare`는 쓰지 않는다(구독 로그인을 읽지 않아 API 키가 필수가 됨).
7. **AI 출력은 항상 의심한다.** 스키마 검증 + 후처리(5.4)를 통과한 것만 화면에 보여준다. AI 호출이 실패해도 프로그램은 멈추지 않고 `manual` 방식으로 전환을 제안한다.

## 3. 폴더 구조

```
reelcutter/
├─ CLAUDE.md
├─ README.md
├─ requirements.txt
├─ .env.example              # LLM_PROVIDER=claude_cli, CLAUDE_MODEL=  (API 키 없음)
├─ app.py                    # Streamlit 진입점 (화면만)
├─ setup.bat / setup.ps1     # 새 PC 원클릭 설치 (Python·ffmpeg·Claude Code·패키지·.env·로그인 확인). ps1은 UTF-8 BOM + CRLF
├─ run.bat                   # 실행 (브라우저 자동 열기)
├─ .streamlit/config.toml    # headless(첫 실행 이메일 질문 방지), 사용 통계 끔
├─ core/
│  ├─ ffmpeg_utils.py        # ffmpeg/ffprobe 호출, 경로 처리
│  ├─ paths.py               # 작업물 위치(기본 workspace/ 또는 클라우드, .env REELCUTTER_WORKSPACE)·캐시 위치
│  ├─ sync.py                # 클라우드 연동: 동기화 폴더 찾기, 작업물(+원본) 복사·경로 바꾸기, 공간 확인
│  ├─ silence.py             # 무음 감지 → 컷 목록
│  ├─ tempo.py               # 릴스별 템포(마 제거): 음량 무음 + 자막 사이 틈, 세기 프리셋
│  ├─ waveform.py            # 파형/음량 곡선 데이터 (화면 표시용)
│  ├─ subtitles.py           # SRT 읽기/쓰기, 인코딩 처리, 릴스용 줄나눔
│  ├─ sub_edit.py            # 자막 한 줄 편집: 나누기(글자 수 비율)·줄바꿈·합치기·뒤에 추가·삭제
│  ├─ timeline.py            # 컷 병합, 시간 재계산(remap), 구간 추출, keep_ranges, segment_subs
│  ├─ project.py             # workspace/<name>/project.json 읽기/쓰기 (같은 원본이면 이어받기)
│  ├─ history.py             # 제작 기록 workspace/<name>/history.json (내보낸 릴스별 설정 스냅샷, 예전 파일 찾아 넣기)
│  ├─ cache.py               # 캐시 사용량·정리 (미리보기·스타일/썸네일 미리보기·안 쓰는 녹음·임시 폴더·음량 분석)
│  ├─ highlights.py          # 릴스 후보 추천 (프롬프트 조립 + 검증 + 후처리, provider 무관)
│  ├─ llm/
│  │  ├─ __init__.py         # get_provider(name) 팩토리, LLMError
│  │  ├─ claude_cli.py       # Claude Code(구독) 호출 — 기본
│  │  ├─ manual.py           # 복사·붙여넣기
│  │  ├─ anthropic_api.py    # (선택) API 키 방식
│  │  └─ ollama.py           # (선택) 로컬 모델
│  ├─ compose.py             # 릴스 구성(Plan): 원본 구간 + 컷 + 끼워넣기 + 화면 덮기, 원본↔릴스 시간 변환, 엔딩 멘트(Ending)
│  ├─ thumbnail.py           # 썸네일: 영상 장면/사진 + 큰 제목(`*강조*`) → JPG
│  ├─ style.py               # 자막 스타일(폰트·색·위치) → ASS 파일, 설치된 폰트 목록(fontTools)
│  ├─ export.py              # 구간 자르기 + 9:16 + 자막 입히기, 스타일 미리보기 한 장면
│  ├─ capcut_export.py       # (선택) pycapcut으로 캡컷 초안 생성 — 타임라인 그대로(본편 조각·끼워넣기·덮기·배속·자막 텍스트)
│  ├─ capcut_import.py       # 캡컷 초안 → 릴스로 되가져오기 (남긴 조각·배속·자막·고정 문구)
│  ├─ speakers.py            # 화자 나누기(추측): 줄마다 목소리 높이 → 두 무리
│  ├─ timeline_view.py       # 타임라인 편집 화면: 프록시(구간 ±10초, 화면·밝기만 적용) 만들기·찾기, 컴포넌트 데이터(payload), 남길 구간 정리
│  ├─ subfx.py               # 자막 꾸밈: 테이프 느낌 자막바(글자 너비를 재서 도형으로)·아래에서 올라오기(낱말마다 move+clip). style.build_ass_layers가 부름
│  └─ clipstate.py           # 릴스(clip) 상태 규칙 한곳: 컷 방식·엔딩 종류·화자 켜기/끄기·요약·경고 (10장)
├─ prompts/
│  ├─ highlight_ko.md        # 후보 추천 프롬프트 (시스템 프롬프트)
│  └─ highlight_schema.json  # 후보 JSON 스키마 (4.2)
├─ scripts/
│  └─ check_claude_cli.py    # 수동 점검: 실제 claude 1회 호출 (구독 로그인·Windows 인자 확인)
├─ tests/
│  ├─ test_timeline.py
│  ├─ test_subtitles.py
│  ├─ test_llm.py            # 가짜 claude 실행파일로 provider 테스트 (5.4.3)
│  ├─ test_highlights.py     # 후처리(경계 맞춤·필터) 테스트
│  ├─ test_silence.py        # ffmpeg로 합성 오디오 만들어 테스트
│  ├─ test_export.py         # 한글 경로 합성 영상 → 9:16 + 자막 내보내기
│  ├─ test_style.py          # ASS 스타일, 수동 줄바꿈, 자막 편집 저장
│  ├─ test_compose.py        # 끼워넣기·덮기 시간 계산, 배속 시간
│  ├─ test_capcut.py         # 캡컷 초안 트랙·시간·메타 (pycapcut 설치 시)
│  ├─ test_ending.py         # 엔딩 멘트(붙이기·위에 얹기, 소리 줄임, 목소리, 자막), 썸네일
│  ├─ test_tempo.py          # 템포: 세기별 무음 컷, 자막 사이 틈, 합치기
│  ├─ test_sub_edit.py       # 자막 나누기·합치기·추가·삭제, 자막 듣기 소리 조각
│  ├─ test_sync.py           # 클라우드: 저장 위치, 복사·경로 바꾸기, 다른 PC에서 다시 찾기, 캐시는 로컬
│  ├─ test_history.py        # 제작 기록(기록·교체·삭제·하위 폴더·제목 바뀐 파일 맞추기), 캐시 정리
│  └─ fake_claude/fake_claude.py  # 가짜 claude 실행파일
└─ workspace/                # 결과물 (git 제외)
```

## 4. 데이터 형식

### 4.1 프로젝트 파일 `workspace/<name>/project.json`
```json
{
  "source_video": "C:/영상/원본.mp4",
  "duration": 612.48,
  "silence_params": {"threshold_db": -35, "relative": true, "min_silence": 0.5, "padding": 0.15},
  "cuts": [[12.30, 13.85], [40.10, 41.02]],          // 무음 컷 (켜진 것)
  "manual_cuts": [[21.4, 24.0]],                     // 사용자가 직접 지운 구간 (적용 컷 = cuts ∪ manual_cuts)
  "subtitles_srt": "C:/영상/원본.srt",
  "highlights": [ /* 4.2 참고. 각 후보에 "inserts", "overlays"가 붙을 수 있음 */ ],
  "custom_clip": {"start": 0, "end": 30, "inserts": [], "overlays": []}
}
```
- 끼워넣기 `{"file", "at"(원본 시간), "length", "src_in", "audio"}` — 원본 `at` 지점에 파일의 `[src_in, src_in+length]`를 이어 붙인다. 사진이면 `length`초 동안 정지 화면.
- 화면 덮기 `{"file", "start", "end"(원본 시간), "src_in"}` — 그 동안 화면만 바꾸고 소리·자막은 원본 그대로.
- (개정 2026-10-14) 엔딩 멘트 `"ending": {"enabled", "mode"("append"|"over"), "length", "picture"("continue"|"freeze"|"file"), "file", "src_in", "bg_volume", "voice", "voice_volume", "subs": [[s, e, text]]}` — 시간은 **엔딩 시작 기준 초**(배속 미적용). 녹음한 목소리는 `workspace/<name>/voice/녹음_<hash>.wav`.
- (개정 2026-10-14) 썸네일 `"thumbnail": {"text", "source"("frame"|"image"), "t"(최종 릴스 시간), "image", "highlight", "darken", "style", "saved"(마지막 저장 파일)}`. "맨 앞에 넣기"는 이 파일을 0.5초 끼워넣기(at = 구간 시작, 목록 맨 앞)로 추가하고, 다른 이름으로 다시 저장하면 끼워넣기도 새 파일로 옮긴다.
- (개정 2026-10-15) **결과물 이름 = 썸네일 제목** (`history.reel_name`: `*`·`|` 제거, 제목이 없으면 '후보 제목_시작-끝'). 릴스마다 폴더: `exports/<이름>/<이름>.mp4 · .srt · _썸네일.jpg`. `history.output_path`: 같은 이름을 다른 릴스(다른 후보, 또는 같은 후보라도 구간이 절반 미만 겹침)가 쓰고 있으면 `이름 (2)`…, 같은 릴스를 다시 내보내거나 이 릴스가 저장한 썸네일만 있는 폴더면 그대로. 편집 화면의 "이 구간을 새 후보로 복사"는 지금 구간·설정을 별도 후보(`c1`…)로 만든다(같은 후보를 여러 구간에 쓰면 설정을 함께 쓰므로).
- (개정 2026-10-14) **제작 기록** `workspace/<name>/history.json`: 내보내기(mp4)·캡컷 초안마다 `{"id", "created", "kind"("mp4"|"capcut"), "title", "clip_id"(후보 id 또는 "__custom__"), "seg", "clip"(그때 릴스 설정 전체 복사본), "options"(opt_aspect·opt_fill·opt_fps·opt_burn·opt_hdr), "style", "mp4", "srt", "thumbnail"(프로젝트 폴더 기준 상대 경로), "duration", "draft", "auto"}`. 같은 결과물을 다시 만들면 그 기록을 바꾼다. 기록 기능 이전 파일은 `backfill`이 `exports/` 아래(하위 폴더 포함)에서 찾아 `auto: true`로 넣는다(파일 이름 '제목_시작-끝' → 같은 제목 중 가장 가까운 후보, 제목이 바뀌었으면 구간이 60% 이상 겹치는 후보). 사용자가 결과물을 하위 폴더로 옮겨도 `find_file`이 같은 이름으로 찾는다. 컷·자막 문구는 프로젝트 공통이라 기록에서 되살리지 않는다.
- (개정 2026-10-12) **다른 위치·다른 PC 이어받기**: `source_size`(원본 파일 크기)를 저장한다. `Project.for_video`는 경로가 같거나 **파일 이름 + 크기**가 같으면 같은 원본으로 보고 이어받고, 예전 원본 폴더 기준 상대 위치로 SRT·끼워넣기·덮기·폰트 경로를 자동 수정한다(`relocate`). 못 찾은 파일은 화면에서 폴더 검색(`find_in_folder`, 같은 파일 이름) 또는 개별 지정(`replace_path`)으로 다시 연결한다. 폰트는 이 PC에 설치된 같은 이름의 폰트 파일로 바꾼다. 이름만 같은 다른 영상이면 `이름 (2)` 폴더를 써서 기존 작업을 덮어쓰지 않는다.
- (개정 2026-10-24) **작업물 위치·클라우드 연동** (`core/paths.py`, `core/sync.py`): 작업물 위치는 `paths.workspace()` — 기본 `workspace/`, 이 PC의 `.env` `REELCUTTER_WORKSPACE`로 클라우드 동기화 폴더(`<클라우드>/ReelCutter/workspace`)로 바꾼다(PC마다 경로가 달라 git에 안 올림). 위치를 바꾸면 캐시(`preview`·`style_preview`·`thumb_preview`·`sub_audio`·`loudness.npy`·폰트 목록)는 `Project.cache_dir` = `%LOCALAPPDATA%/ReelCutter/cache/<프로젝트>`(PC마다 따로, 클라우드 용량 안 씀). `sync.copy_workspace`: 고른 프로젝트의 작업물(캐시 제외)을 복사, 이미 있으면 건너뜀(다른 PC 작업 보호), 선택 시(화면 기본: **원본 영상만 빼고**, `include_source=False` — 원본은 작업마다 수 GB) 원본·SRT·끼워넣기·덮기·엔딩·썸네일·폰트 자료(윈도우 기본 폰트 제외)를 `<클라우드>/ReelCutter/원본/<프로젝트>/`로 복사하고 project.json·history.json 안 경로를 바꾼다. 원래 폴더는 지우지 않는다. 공간이 모자라면(남은 공간−1GB) 시작 전에 멈춘다. 다른 PC: 클라우드 폴더 경로가 달라도 `Project.fix_moved_paths`/`locate_source`가 '…/<프로젝트 이름>/나머지'·'…/ReelCutter/나머지'를 지금 위치로 다시 찾는다. `project.json` 저장 때 `editing.json`(PC 이름·시각)을 남겨, 15분 안에 다른 PC가 저장한 작업을 열면 경고.
- 화면에서는 **릴스 시간**으로 입력받고 `Plan.orig_of_out`으로 원본 시간으로 바꿔 저장한다 (원칙 1). 끼워넣은 영상 안의 시점은 그 끼워넣기 위치로 붙는다.

### 4.2 릴스 후보 (AI 출력) — `prompts/highlight_schema.json`
`--json-schema`(structured output)는 최상위가 객체여야 하므로 `{"highlights": [...]}`로 감싼다. 아래 스키마는 jsonschema(Draft 2020-12)로 유효성 검증을 마쳤다.
```json
{
  "type": "object",
  "required": ["highlights"],
  "properties": {
    "highlights": {
      "type": "array", "minItems": 1, "maxItems": 10,
      "items": {
        "type": "object", "additionalProperties": false,
        "required": ["id", "start", "end", "title", "hook", "story", "score", "reason"],
        "properties": {
          "id": {"type": "string"},
          "start": {"type": "number", "minimum": 0},
          "end": {"type": "number", "minimum": 0},
          "title": {"type": "string"},
          "hook": {"type": "string"},
          "story": {"type": "string"},
          "score": {"type": "number", "minimum": 0, "maximum": 10},
          "reason": {"type": "string"}
        }
      }
    }
  }
}
```
예시 항목: `{"id":"h1","start":125.4,"end":171.9,"title":"첫 손님에게 들은 한마디","hook":"후크로 쓸 자막 원문","story":"도입 → 갈등 → 반전 요약","score":8.5,"reason":"추천 이유"}`

## 5. 기능 상세

### 5.1 무음("마") 감지 — `core/silence.py`
- 방법: `ffmpeg -i in.mp4 -af silencedetect=noise={dB}dB:d={min_silence} -f null -`의 stderr에서 `silence_start` / `silence_end`를 파싱한다.
- 사용자 조절 값(슬라이더):
  - `threshold_db`: 이 값보다 조용하면 무음. 범위 -60 ~ -10 dB.
  - (구현 메모) 기본값은 `relative=True, threshold_db=-25`(말소리 대비 25dB 낮음). 말소리 음량 = -60dB 초과 10ms 프레임 dB의 중앙값.
  - `relative` (기본 켜짐): 켜면 기준을 **"평소 말소리 음량 대비 X dB 낮음"**으로 해석한다. 말소리 음량은 `ebur128` 또는 `astats`로 구한 구간별 RMS의 중앙값으로 잡는다. (녹음 환경마다 기본 음량이 달라서 고정값은 영상마다 다시 맞춰야 하기 때문)
  - `min_silence`: 이 길이 이상 조용해야 자른다. 기본 0.5초. (자연스러운 숨까지 잘리는 것 방지)
  - `padding`: 컷 앞뒤로 남겨둘 여유. 기본 0.15초. (말끝이 잘리는 느낌 방지)
- 패딩 적용: `[s + padding, e - padding]`, 길이가 0 이하가 되면 버린다.
- 성능: 슬라이더를 움직일 때마다 ffmpeg를 다시 돌리지 않는다. **처음 한 번만 10ms 단위 음량 곡선(dB 배열)을 계산해 캐시**하고(`waveform.py`, numpy), 슬라이더 변경 시에는 이 배열로 즉시 다시 계산한다. ffmpeg silencedetect 결과는 정확도 검증용으로 쓴다.
- 알려진 한계 (UI에 안내 문구로 표시):
  - 배경음악·소음이 깔린 영상에서는 데시벨 방식이 실패한다 → Phase 6에서 목소리 감지(VAD, Silero) 옵션 추가.
  - "어…", "음…" 같은 군말은 소리가 있어서 못 잡는다 → Phase 6에서 자막 텍스트 기반 군말 컷 추가.

### 5.2 자막 — `core/subtitles.py`
- SRT 읽기: 인코딩은 `utf-8-sig` → `utf-8` → `cp949` 순서로 시도한다 (브루/윈도우 메모장 저장본 대응).
- 파서는 `srt` 패키지 사용. 시간 겹침, 빈 자막은 정리한다.
- **릴스용 다시 나누기**: 한 줄 최대 16자(설정 가능), 최대 2줄. 긴 자막은 어절 단위로 나누고 시간은 글자 수 비율로 나눈다.

### 5.3 시간 재계산 — `core/timeline.py` (기준 구현, 테스트 통과 확인됨)
```python
def merge_cuts(cuts):
    """겹치거나 맞닿은 컷을 합치고 정렬한다."""
    out = []
    for a, b in sorted(cuts):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [tuple(x) for x in out]

def remap(t, cuts):
    """원본 시간 t → 컷 적용 후 시간. 컷 안의 시점은 컷 시작점으로 붙인다. cuts는 merge_cuts 결과."""
    shift = 0.0
    for a, b in cuts:
        if t >= b:
            shift += b - a
        elif t > a:
            return a - shift
        else:
            break
    return t - shift

def remap_sub(start, end, cuts, min_dur=0.2):
    """자막 1개의 시간을 재계산. 너무 짧아지면(컷에 완전히 포함 등) None."""
    s, e = remap(start, cuts), remap(end, cuts)
    return None if e - s < min_dur else (round(s, 3), round(e, 3))

def segment_cuts(seg_s, seg_e, cuts):
    """릴스 구간 [seg_s, seg_e] 안의 컷만 남기고, 구간 시작을 0초로 옮긴다."""
    inner = [(max(a, seg_s) - seg_s, min(b, seg_e) - seg_s) for a, b in cuts if b > seg_s and a < seg_e]
    return [(a, b) for a, b in inner if b > a]
```
반드시 통과해야 하는 테스트 (`tests/test_timeline.py`):
```python
c = merge_cuts([(7.0, 7.8), (2.0, 3.5), (3.4, 4.0)])
assert c == [(2.0, 4.0), (7.0, 7.8)]
assert remap_sub(8.0, 9.0, c) == (5.2, 6.2)   # 컷 뒤 자막: 2.8초 당겨짐
assert remap_sub(1.0, 3.0, c) == (1.0, 2.0)   # 컷에 걸친 자막: 끝이 잘림
assert remap_sub(2.5, 3.5, c) is None         # 컷 안에 완전히 포함: 삭제
assert remap_sub(6.5, 8.0, c) == (4.5, 5.2)   # 컷을 감싸는 자막: 길이 줄어듦
assert remap(4.0, c) == 2.0 and remap(2.0, c) == 2.0
assert segment_cuts(5, 9, c) == [(2.0, 2.8)]
assert segment_cuts(3, 9, c) == [(0, 1.0), (4.0, 4.8)]
```
릴스 구간 자막 계산 순서: ① 구간과 겹치는 자막만 고른다 → ② 구간 시작 기준으로 시간 이동(구간 밖은 잘라냄) → ③ `segment_cuts` 결과로 `remap_sub`.

### 5.4 릴스 후보 추천 — `core/highlights.py` + `core/llm/`

#### 5.4.1 흐름 (provider와 무관)
1. SRT를 `[번호] 00:02:05.400-00:02:09.100 자막` 형태 텍스트로 변환한다. 시간은 원본 기준.
2. 시스템 프롬프트(`prompts/highlight_ko.md`) + 자막 텍스트 + 스키마(`prompts/highlight_schema.json`)를 provider에 넘긴다.
3. 받은 JSON을 `jsonschema`로 검증한다. 실패하면 1회 재요청하고, 그래도 실패하면 `manual` 전환을 제안한다.
4. 후처리 (AI 출력을 믿지 말 것):
   - `start`/`end`를 **가장 가까운 자막 문장 경계로 맞춘다** (문장 중간에서 시작·끝나지 않게).
   - 길이 범위(기본 15~60초) 밖, 영상 길이 초과, `start >= end`, 다른 후보와 50% 이상 겹치는 후보는 버린다 (겹치면 점수 높은 것만 남김).
5. 긴 자막 나누기: provider마다 `max_input_chars`를 둔다 (`claude_cli`/`manual` 약 150,000자, `ollama` 약 20,000자). 넘으면 5분 겹침을 둔 조각으로 나눠 보내고 결과를 합친 뒤 4번 후처리를 한 번 더 한다.
6. 한계 (UI에 표시): 자막에는 웃음·말투·표정 정보가 없으므로 추천은 참고용이고 사람이 최종 확인한다.
7. (개정 2026-10-15) **추가 추천(기존 후보 유지)**: 후보가 있으면 기본은 "그대로 두고 다른 주제로 더 받기". 자막 앞에 `request_header`(원하는 주제 + 이미 고른 후보의 시간·제목·요약)를 붙이고 시스템 프롬프트에 `EXTRA_RULES`(겹치지 않는 다른 주제만)를 더한다. 결과는 `merge_new`로 기존 뒤에 붙인다: 기존 후보와 50% 이상 겹치는 새 후보는 버리고, id는 안 쓰인 `hN`, `round`(몇 차 추천)를 단다. 기존 후보·편집 내용은 건드리지 않는다. "모두 지우고 처음부터"는 확인 체크 후에만. 카드는 최근 회차 먼저, 후보 삭제 버튼.

프롬프트(`highlight_ko.md`) 요구사항:
- 15~60초(설정 가능) 길이의 후보 3~10개.
- 기준: 첫 3초 안에 붙잡는 후크, 도입→갈등/궁금증→해소(반전·교훈·웃음)의 이야기 구조, 앞뒤 맥락 없이도 이해되는지, 인용할 만한 한 문장.
- 주제가 바뀌는 문장은 구간에 넣지 않는다.
- `start`/`end`는 자막 줄의 시간을 **초 단위 숫자**로 쓴다.

#### 5.4.2 provider 공통 규칙
- 인터페이스: `complete_json(system_prompt: str, user_text: str, schema: dict) -> dict`. 실패는 모두 `LLMError`로 올린다 (화면이 잡아서 `manual` 전환 버튼을 보여줌).
- `manual`은 `build_prompt(...)`로 붙여넣을 전체 텍스트를 만들고, 사용자가 붙여넣은 답을 `parse(...)`한다 (코드블록·앞뒤 설명문이 섞여 있어도 JSON만 추출).

#### 5.4.3 기준 구현 — `core/llm/claude_cli.py`, `core/llm/manual.py`
아래 코드는 가짜 `claude` 실행파일로 테스트했다. 확인한 항목은 다음과 같다.
- API 키가 하위 프로세스에 전달되지 않는다.
- 임시 빈 폴더에서 실행된다.
- 한글 표준입력이 전달된다.
- `--tools ""` / `--json-schema` 인자가 정확하다.
- 로그인 실패, 비JSON 출력, 미설치 시 `LLMError`가 난다.
- 수동 붙여넣기 파싱(코드블록, 앞뒤 설명문)이 동작한다.

실제 Claude Code 2.1.292로 한 번 호출해 `structured_output`이 스키마대로 오는 것도 확인했다 (2026-10-07).
```python
import json, os, shutil, subprocess, tempfile

class LLMError(RuntimeError):
    """AI 호출 실패. 화면에서는 수동(복사·붙여넣기) 방식으로 전환을 제안한다."""

BLOCKED_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")

class ClaudeCLIProvider:
    name = "claude_cli"
    max_input_chars = 150_000

    def __init__(self, model=None, timeout=600, exe=None):
        """exe: None이면 PATH의 claude. 테스트에서는 경로 문자열 또는 [실행파일, 스크립트] 리스트를 주입."""
        self.model, self.timeout = model, timeout
        self.exe = exe or shutil.which("claude")

    def available(self):
        return self.exe is not None

    def complete_json(self, system_prompt: str, user_text: str, schema: dict) -> dict:
        if not self.exe:
            raise LLMError("Claude Code가 설치돼 있지 않습니다. 설치 후 터미널에서 claude를 실행해 구독 계정으로 로그인하세요.")
        env = {k: v for k, v in os.environ.items() if k not in BLOCKED_ENV}   # 원칙 6
        base = list(self.exe) if isinstance(self.exe, (list, tuple)) else [self.exe]  # 테스트용 [python, fake.py] 허용
        cmd = base + ["-p",
               "--output-format", "json",
               "--json-schema", json.dumps(schema, ensure_ascii=False),
               "--tools", "",                     # 파일·명령 도구 없이 답만
               "--system-prompt", system_prompt]  # Claude Code 기본 프롬프트 대신 우리 프롬프트
        if self.model:
            cmd += ["--model", self.model]
        with tempfile.TemporaryDirectory() as d:  # 빈 폴더 → 프로젝트 CLAUDE.md·hook·MCP가 섞이지 않음
            try:
                r = subprocess.run(cmd, input=user_text, capture_output=True, text=True,
                                   encoding="utf-8", env=env, cwd=d, timeout=self.timeout)
            except subprocess.TimeoutExpired:
                raise LLMError(f"Claude Code 응답이 {self.timeout}초 안에 오지 않았습니다.")
        try:
            out = json.loads(r.stdout)
        except json.JSONDecodeError:
            raise LLMError("Claude Code 출력이 JSON이 아닙니다:\n" + (r.stdout or r.stderr)[-2000:])
        if r.returncode != 0 or out.get("is_error"):
            raise LLMError("Claude Code 실행 실패(로그인/사용량 한도 확인):\n" + str(out.get("result"))[-2000:])
        so = out.get("structured_output")
        if so is None:
            raise LLMError("structured_output이 비어 있습니다.")
        return so

class ManualProvider:
    """복사·붙여넣기 방식. 화면이 build_prompt()를 보여주고, 사용자가 붙여넣은 답을 parse()한다."""
    name = "manual"
    max_input_chars = 150_000

    def build_prompt(self, system_prompt, user_text, schema):
        return (system_prompt + "\n\n# 출력 형식\n아래 JSON 스키마에 맞는 JSON만, 코드블록 없이 출력하세요.\n"
                + json.dumps(schema, ensure_ascii=False, indent=2) + "\n\n# 자막\n" + user_text)

    def parse(self, pasted: str) -> dict:
        fence = "`" * 3                     # 문서 안 코드블록이 끊기지 않도록 백틱 3개를 직접 쓰지 않음
        t = pasted.strip()
        if t.startswith(fence):
            t = t.split("\n", 1)[1].rsplit(fence, 1)[0]
        s, e = t.find("{"), t.rfind("}")
        if s < 0 or e < 0:
            raise LLMError("붙여넣은 내용에서 JSON을 찾지 못했습니다.")
        return json.loads(t[s:e + 1])
```
**`tests/test_llm.py` 작성법:** `tests/fake_claude/`에 가짜 실행파일을 두고, `ClaudeCLIProvider(exe=...)`로 주입한다. 가짜 실행파일은 받은 인자, 환경변수 존재 여부, 작업 폴더, 표준입력을 로그 파일에 기록하고, 모드에 따라 정상 JSON / `is_error` / 비JSON을 출력한다. Windows에서는 가짜 실행파일을 `fake_claude.py`로 만들고 `exe=[sys.executable, path]`처럼 받을 수 있게 `exe`를 리스트로도 허용한다.

#### 5.4.4 Claude Code 방식의 주의점
- **사용량은 claude.ai와 같은 구독 한도를 쓴다.** 한도에 걸리면 `LLMError`가 나므로 `manual`로 전환한다.
- **실행파일 찾기:** `shutil.which("claude")` → 없으면 공식 설치본 기본 위치 `%USERPROFILE%\.local\bin\claude.exe` (설치 직후 PATH 미갱신 대비, `find_claude()`).
- **Windows 설치 방식:** npm 설치본은 `claude.cmd`(배치 파일)를 거치는데, 이때 `--json-schema` 인자의 따옴표가 cmd.exe 해석으로 깨질 수 있다. **공식 설치 프로그램의 `claude.exe`를 권장**한다. Phase 4 첫 실행에서 `shutil.which("claude")`가 `.cmd`를 가리키면 경고를 띄운다. 그래도 문제가 나면 스키마를 짧게 만들거나 `manual`을 쓴다. (Windows 실기 검증 전이므로 Phase 4 완료 기준에 포함)
- **자막은 반드시 표준입력으로 보낸다** (Windows 명령줄 길이 제한 회피, 표준입력 한도 10MB).
- 첫 호출은 Claude Code 시작 시간 때문에 수 초~수십 초 걸린다. 진행 표시를 보여준다.
- 개인용 도구 전제다. 다른 사람에게 배포하면 각자 자기 계정으로 로그인하거나 API 방식을 쓰게 한다.

### 5.5 화면 — `app.py`
1. **파일 선택**: 원본 영상, (선택) SRT.
2. (개정 2026-10-15) **무음 탭은 없앴다.** 마 제거는 편집 화면에서 자막 다음 단계 **⚡ 템포**로 릴스마다 정한다(아래 4번). 페이지는 ① 릴스 추천 → ② 편집·내보내기 → ③ 제작 기록 · 정리. (예전 설명) 무음 탭: 파형 그래프 위에 잘릴 구간을 빨간 띠로 표시한다. 슬라이더 4개(5.1). 표시 정보: "총 N개 컷, X초 → Y초 (Z% 단축)". 개별 컷 켜기/끄기 체크.
3. **추천 탭**: 후보 카드 목록 (제목, 시간대, 후크, 점수, 이유). "추천 받기" 버튼.
   - 상단에 **AI 연결 방식 선택**(Claude Code 구독 / 복사·붙여넣기 / [선택] API / [선택] 로컬)과 상태 표시를 둔다. 상태는 "claude 설치됨 · 경로" 또는 "미설치"로 보여준다.
   - **복사·붙여넣기 모드**: ① 복사 버튼이 있는 프롬프트 상자(`st.code`) → ② "claude.ai 열기" 링크 → ③ 답 붙여넣기 칸 → ④ "불러오기" 버튼. 그 다음은 일반 흐름(검증 → 후처리 → 카드)과 같다.
   - Claude Code 호출이 실패하면 오류 요약과 함께 **"복사·붙여넣기로 계속하기"** 버튼을 보여준다.
4. **편집 화면 (카드 클릭 시)**: 그 구간만 미리보기 영상으로 보여준다(저해상도 프록시를 빠르게 생성). 컷과 자막이 적용된 상태로 표시한다. 시작/끝 ±0.1초 미세 조정.
   - **영상 편집** (개정 2026-10-07): 구성 타임라인(본편 회색·끼워넣기 초록·덮기 주황)과 탭 3개. ① 구간 삭제: 릴스 시간 범위 → `manual_cuts`(원본 기준, 같은 부분을 쓰는 다른 릴스에도 적용, "되살리기"), 무음 탭 그래프에 주황 띠로 표시 ② 끼워넣기: 영상·사진, 위치·파일 시작점·길이·소리 켜기 ③ 화면 덮기(B롤): 영상·사진, 시작·길이·파일 시작점. 화면을 꽉 채우도록 잘라 맞추고, 끼워넣은 영상 위에는 덮지 않는다.
   - **자막 스타일** (개정 2026-10-07): 폰트(설치된 한글 폰트 목록 또는 폰트 파일 직접 선택), 크기, 굵게, 글자색, 테두리 색·두께, 그림자, 반투명 배경 박스, 세로 위치(화면 아래에서 %), 좌우 여백, 한 줄 글자 수, 최대 줄 수. 바꿀 때마다 한 장면 PNG(`render_style_frame`, 약 0.4초)로 즉시 미리보기. 프로젝트(`subtitle_style`)에 저장하고, "기본값으로 저장" 시 `workspace/subtitle_style.json`을 새 프로젝트에 적용.
   - **엔딩 멘트** (개정 2026-10-14): 켜기 → 위치(릴스 뒤에 붙이기 / 마지막 부분 위에), 길이, 엔딩 동안 영상 소리(%), 화면(원본 이어서 / 마지막 장면 멈춤 / 다른 영상·사진). 내 목소리는 `st.audio_input` 녹음 또는 파일, 크기, "길이를 목소리에 맞추기". 엔딩 자막 표(엔딩 기준 초) + "문구로 자동 채우기"(글자 수 비율). 위에 얹기 모드에서 엔딩 자막이 있으면 그동안 본편 자막은 내린다. 타임라인에 보라색 띠.
   - **썸네일** (개정 2026-10-14): 제목(`|` 줄바꿈, `*단어*` 강조색), 배경(영상 장면 슬라이더 = 릴스 시간 / 사진), 폰트·크기·색·강조색·테두리·위치·줄 글자 수·배경 어둡게. 바뀔 때마다 미리보기 JPG, "썸네일 저장"·내려받기, "릴스 맨 앞에 넣기(0.5초)".
   - **자막 편집** (개정 2026-10-15): 왼쪽 자막 목록(릴스 시간)에서 고르고 오른쪽에서 한 줄씩 고친다. ▶ 듣기(원본 소리 [시작−여유, 끝+여유], `export.audio_clip` → `workspace/<name>/sub_audio/*.m4a` 캐시, 자동 재생), ◀ 이전 / 다음 ▶(넘기면 바로 듣기), 문구(비우면 삭제), 시작·끝(원본 초), ✂️ 나누기(어절 사이 자리 고르기 → 두 자막으로 / 같은 화면에서 줄바꿈), 다음 자막과 합치기, 바로 뒤에 새 자막(다음 자막 전 빈 틈, 최대 2초), 삭제. 편집 동작은 `core/sub_edit.py`. 오른쪽에 **자막 모양 미리보기**: 고른 자막을 화면 나눔(`split_for_reels`)대로 나눠 조각마다 그 시점 장면 한 장(`render_style_frame`, 540x960, 지금 스타일·비율·HDR 변환, `style_preview/` 캐시). 화면 덮기(B롤)는 반영하지 않는다. 아래 표 편집은 "표로 한꺼번에 고치기"로 옮김.
   - **⚡ 템포 (마 제거)** (개정 2026-10-15): 자막 편집 **다음**에 둔다(자막이 확정된 뒤 자막 시간을 이용해 촘촘하게 자르기 위해). `core/tempo.py`: 이 릴스 구간에서 ① 음량 곡선 무음(`silence_cuts`, 기준은 영상 전체 말소리 대비 dB, 구간 경계에 닿은 무음은 그쪽 여유 없음) ∪ ② 자막 사이 빈 틈(`gap_cuts`, 자막 앞뒤 `gap_pad`, `gap_min`보다 짧은 틈은 남김) ∪ 직접 지운 구간. 세기 프리셋 natural(0.5s/0.15, 틈 안 자름)·fast(기본, 0.3s/0.08, 틈 0.25/0.08)·faster(-22dB, 0.2s/0.05, 틈 0.15/0.05)·custom. 설정은 `clip["tempo"]`. `tempo`가 없고 프로젝트에 예전 전체 무음 컷(`pj.cuts`)이 있으면 그대로 써서 예전 릴스 결과를 바꾸지 않는다(세기를 고르면 전환). 구간 파형에 마(빨강)·직접 삭제(주황)·자막(초록). (개정 2026-10-16) 무음 기준은 말소리 대비 -40~**+15 dB**(주변 잡음이 큰 영상은 0 이상으로 올려야 잘림), 그래프에 실제 기준 dB 점선, 절반 넘게 잘리면 경고.
   - **자막 편집 (표)**: 구간 자막 표에서 시작·끝(원본 기준 초)·문구 수정, 행 추가·삭제(문구 비우기 = 삭제). `|` = 강제 줄바꿈, `||` = 강제 화면 나눔. 결과는 `project.subtitles_edited`(원본 기준 전체 자막)에 저장하고 원본 SRT는 건드리지 않는다. "이 구간 자막을 원본 SRT로 되돌리기" 제공. AI 추천도 편집된 자막을 쓴다(기호는 `plain_text`로 제거).
5. **내보내기**: mp4(9:16 / 원본 비율 선택), SRT, (선택) 캡컷 프로젝트. 내보내면 제작 기록에 남는다.
6. (개정 2026-10-14) **④ 제작 기록 · 정리** (영상을 불러오지 않아도 열림)
   - 제작 기록: 모든 프로젝트의 기록 최신순, 원본 영상 필터·제목 검색, 썸네일, 설정 요약, "만든 뒤 설정이 바뀜" 표시. **편집 열기**(지금 설정) / **기록 당시 설정으로 열기**(릴스 설정·자막 스타일·영상 옵션 되살림, 후보가 사라졌으면 다시 추가) — 둘 다 그 영상을 만든 구간으로 열고 필요하면 그 프로젝트를 불러온다. 재생·폴더·기록 삭제(파일은 그대로).
   - (개정 2026-10-24) ☁️ 클라우드 연동: 클라우드 폴더 자동 찾기(OneDrive 환경변수·Dropbox·구글 드라이브 가상 드라이브 '내 드라이브' 등)·직접 선택, ⬆️ 옮길 작업 고르기 + 원본도 복사 + 크기·남은 공간 표시 → 복사 후 위치 전환(음량 분석은 새 로컬 캐시로 복사), 🔗 다른 PC에서 연결, 원래 위치로 되돌리기. 사이드바 '📂 작업 목록에서 열기'(원본을 이 PC 기준으로 다시 찾음)와 저장 위치 표시.
   - 캐시 정리: 종류별 개수·용량, 체크한 것만 지움. 결과물(exports)·project.json·history.json·엔딩에 쓰는 녹음은 지우지 않는다. 임시 폴더는 1시간 지난 것만. 스타일·썸네일 미리보기는 540x960으로 만들어 용량을 줄였다.

### 5.6 내보내기 — `core/export.py`
- 구간 + 컷 적용: `segment_cuts`로 남길 구간 목록을 만들고, ffmpeg `trim`/`atrim` + `concat` 필터로 **한 번에 재인코딩**한다 (키프레임 문제로 `-c copy` 금지).
- (개정 2026-10-07) 끼워넣기·덮기: `core/compose.Plan`이 조각 순서(본편 조각 / 끼워넣기)를 정하고, `build_graph`가 조각마다 화면 맞춤(9:16 크롭·흐림, 원본 비율은 가운데 맞춤 + 여백) → fps·yuv420p, 소리는 48kHz 스테레오로 통일한 뒤 concat한다. 소리 없는 조각은 `anullsrc`. 덮기는 concat 뒤에 `overlay=enable='between(t,s,e)'`로 얹고 그 위에 자막을 입힌다. 자막은 끼워넣은 길이만큼 밀고, 끼워넣기에 걸친 자막은 앞뒤로 나눈다(`Plan.map_events`). 출력은 `-fps_mode cfr`.
- 9:16: 기본은 가운데 크롭(`crop=ih*9/16:ih`), 옵션으로 위아래 흐림 배경 채우기. 얼굴 따라가기는 Phase 6.
- 자막 입히기 (개정 2026-10-07): 재계산된 자막으로 **ASS 파일**(`core/style.build_ass`, PlayRes 1080x1920 = 스타일 기준 px)을 작업 폴더에 `clip.ass`로 만들어 `subtitles=clip.ass` 필터로 입힌다. 폰트 파일이 지정되면 작업 폴더 `fonts/`에 복사해 `:fontsdir=fonts`로 넘긴다(사용자 폴더 설치 폰트도 확실히 적용). 배경 박스는 `BorderStyle=3`(박스 색 = OutlineColour). SRT 파일 출력은 그대로 유지한다. 아래 force_style 설명은 초기 방식이다.
  - **Windows 경로 주의**: 필터 안에서는 드라이브 콜론을 이스케이프해야 한다 (`subtitles='C\:/work/clip.srt'`). 가장 안전한 방법은 SRT를 작업 폴더에 영문 이름으로 복사하고 `cwd`를 그 폴더로 지정해 상대 경로로 넘기는 것이다.
  - 한글 폰트: `force_style='FontName=Malgun Gothic,FontSize=..,Outline=..,Alignment=2,MarginV=..'`. 릴스 하단 UI에 가리지 않도록 `MarginV`는 화면 높이의 약 20% 위치로 잡는다.
- 출력: H.264 + AAC, 1080x1920, 30fps(원본 fps 유지 옵션).
- (개정 2026-10-14) **HDR 원본 → SDR**: 휴대폰 HDR(HLG `arib-std-b67`, PQ `smpte2084`, BT.2020 10비트)은 톤 매핑 없이 8비트로 줄이면 HLG 표시가 남아 플레이어·인스타가 HDR로 해석해 **너무 밝게** 나온다. 화면 크기를 맞춘 뒤 `zscale`(선형화, HLG npl=203/PQ 100) → `tonemap`(기본 mobius param 0.3, 옵션 hable) → BT.709로 바꾸고(`to_sdr`, 끼워넣기·덮기 파일도 각자 판단), 출력에 `-colorspace/-color_primaries/-color_trc bt709 -color_range tv`를 붙인다. 스타일 미리보기 PNG도 같은 변환.
- (개정 2026-10-14) **배속**: 릴스 하나 전체에 적용(`clip["speed"]`, 0.5~2x). 덮기까지 얹은 뒤 `setpts=PTS/배속,fps`, 소리는 `atempo`(0.5~2 범위로 나눠 연결, 음높이 유지). 자막은 배속 후 시간(`clip_subs`), 화면 입력·표시는 `Plan.view/orig_of_view`(배속 후 시간).
- (구현 메모) 원본은 `-ss 구간시작 -t 길이`로 입력 단계에서 자르고, 필터의 `trim`은 구간 기준 시간을 쓴다. `force_style` 값은 libass 기준 높이 288 단위(FontSize = 288 × px/1920, MarginV ≈ 58). 결과는 임시 폴더에 만든 뒤 옮긴다.
- (개정 2026-10-14) **엔딩 멘트**: 배속까지 적용한 `[vsp][asp]` 뒤에 처리한다(엔딩은 배속 없음). 붙이기: 엔딩 화면 조각(원본 `seg_e`부터 / 마지막 본편 장면 1프레임 `tpad` / 파일)을 만들어 소리는 `bg_volume`으로 줄여 concat. 위에 얹기: `volume=bg:enable='between(t,e0,e1)'`. 목소리는 `adelay` 후 `amix(duration=first, normalize=0)`. 자막은 그 뒤에 입힌다(`clip_subs(..., ending)`가 엔딩 자막까지 최종 시간으로 만듦).
- (개정 2026-10-14) **썸네일** `core/thumbnail.render_thumbnail`: 장면(`-ss` 원본 시간) 또는 사진 → `_layout` → `to_sdr` → `drawbox`(어둡게) → ASS(`build_ass(raw=True)`, 강조색은 `{\c&HBBGGRR&}` 태그) → JPG 한 장.
- ffmpeg는 항상 `subprocess.run([...], check=True)`처럼 **인자 리스트**로 호출한다 (shell 문자열 금지, 한글 경로 대응).

### 5.7 (선택) 캡컷 프로젝트 — `core/capcut_export.py` (구현 2026-10-14)
- 구현: `pycapcut==0.0.3`(PyPI). 저장소에 라이선스 표기가 없어 **코드를 복사하지 않고 설치해서만** 쓴다. 초안 폴더는 `CAPCUT_DRAFT_DIR` 또는 `%LOCALAPPDATA%/CapCut/User Data/Projects/com.lveditor.draft`.
- 트랙: `본편`(Plan 조각 순서대로 원본 조각·끼워넣기, `source_timerange` + `speed`, 정수 µs로 이어 붙여 틈·겹침 방지, 9:16은 '꽉 채움' 배율 또는 흐림 배경 채우기), `덮기`(B롤, 소리 0), `자막`(자막 한 줄 = TextSegment, 크기 `px/12`·위치 `transform_y` 근사, 배경 박스/테두리). 폰트는 캡컷 기본. 같은 이름 초안이 있으면 `이름 (2)`.
- (개정 2026-10-14) 엔딩: 붙이기는 `본편` 트랙 끝에 엔딩 화면 조각(배속 1, 소리 `bg_volume`; 마지막 장면 멈춤은 초안 폴더에 `ending_frame.png`), 위에 얹기는 엔딩 시작에서 본편 조각을 나눠 뒤쪽 소리만 줄인다. 목소리는 오디오 트랙 `엔딩 목소리`, 엔딩 자막은 `자막` 트랙.
- pycapcut이 비워 두는 `draft_meta_info.json`의 이름·경로·생성 시각·길이를 채운다(`_fill_meta`). 캡컷이 켜져 있으면 재시작해야 목록에 보인다.
- 실패는 `CapCutError`로 화면에 표시하고 mp4/SRT 내보내기에는 영향 없음.
- (초기 설계 메모)
- `pyCapCut` (https://github.com/GuanYixuan/pyCapCut)으로 구간 영상 + SRT 자막을 넣은 프로젝트를 생성한다. 이 라이브러리는 구간 자르기와 SRT 불러오기를 지원한다.
- 제약: 생성된 프로젝트는 **Windows용 캡컷**에서 열어 내보내야 한다. 암호화된 프로젝트 파일은 다룰 수 없다. 캡컷 업데이트로 깨질 수 있으므로 실패해도 다른 기능에 영향이 없어야 한다.
- 사용 전 **pyCapCut의 LICENSE를 확인**하고 README에 적는다.

## 6. 개발 단계 (이 순서로 진행)

| Phase | 내용 | 완료 기준 |
|---|---|---|
| 1 | 프로젝트 뼈대, ffmpeg 확인, `timeline.py` + 테스트 | `pytest tests/test_timeline.py` 통과 |
| 2 | 무음 감지 + 음량 곡선 캐시 + 무음 탭 화면 | 합성 오디오(2초 말 / 1.5초 무음 / 2초 말 / 0.3초 쉼 / 1초 말)에서 min_silence=0.5일 때 2.0~3.5초 구간 **하나만** 검출되는 테스트 통과. 실제 영상에서 슬라이더 반응 1초 이내 |
| 3 | SRT 읽기(인코딩 3종) + 릴스용 줄나눔 + 시간 재계산 연결 | cp949 / UTF-8 BOM SRT 모두 읽힘. 컷 적용 후 자막이 말소리와 맞는지 수동 확인 |
| 4 | provider(`claude_cli` + `manual`) + 후보 추천 + 후처리 + 카드 화면 | ① `tests/test_llm.py` 통과(API 키 미전달, 빈 폴더 실행, 오류 시 `LLMError`) ② 잘못된 JSON / 범위 밖 / 겹치는 후보가 걸러지는 테스트 통과, 경계가 문장 끝에 맞춰짐 ③ **Windows 실기:** 실제 SRT로 `claude_cli` 추천 성공 + `.env`에 API 키를 넣어도 구독으로 동작함 확인 ④ `manual` 붙여넣기로 같은 결과 카드 표시 |
| 5 | 편집 미리보기 + mp4/SRT 내보내기 | 한글 경로 원본으로 9:16 + 자막 mp4가 정상 재생됨 |
| 6 (확장) | faster-whisper 자막 생성, Silero VAD, 군말 컷, 얼굴 따라가기 크롭, 캡컷 프로젝트, `anthropic_api` / `ollama` provider | 각 기능별 옵션으로 켜고 끌 수 있음 |

## 7. 참고할 공개 코드 (복사 시 라이선스 표기)

- **auto-editor** (https://github.com/WyattBlue/auto-editor, Unlicense): 무음 자르기 결과 비교·검증용. 데시벨 기준과 `--margin`(기본 0.2초) 개념 참고. Windows는 GitHub Releases의 exe 사용 (pip 배포 중단). 현재 Nim으로 작성되어 코드 재사용보다는 실행 비교용.
- **AI-Youtube-Shorts-Generator** (https://github.com/SamurAIGPT/AI-Youtube-Shorts-Generator, MIT): LLM 하이라이트 선정 기준(후크, 감정 고조, 반전, 스토리 절정 등)과 OpenCV 얼굴 따라가기 크롭 참고. 영어 기준이므로 프롬프트는 한국어로 새로 쓴다.
- **ClipsAI** (https://github.com/ClipsAI/clipsai, MIT): WhisperX 단어 단위 시간, 화자 기반 9:16 리사이즈 참고.
- **pyCapCut** (https://github.com/GuanYixuan/pyCapCut): 캡컷 프로젝트 생성 (5.7).
- **Claude Code 비대화형 실행 문서** (https://code.claude.com/docs/en/headless): `-p`, `--output-format json`, `--json-schema`(결과는 `structured_output`), `--bare`는 구독 로그인을 읽지 않음.
- **구독으로 Claude Code 쓰기** (https://support.claude.com/en/articles/11145838-using-claude-code-with-your-pro-or-max-plan): `ANTHROPIC_API_KEY`가 있으면 API 과금, 사용량은 claude.ai와 공유.
- **EXAONE 3.5 (Ollama)** (https://registry.ollama.ai/library/exaone3.5): 2.4B/7.8B/32B, 한국어, 32K 컨텍스트, NC 라이선스.

## 8. 코딩 규칙

- `core/`는 Streamlit을 import하지 않는다 (순수 함수 + 테스트 가능).
- 모든 경로는 `pathlib.Path`. 파일 읽고 쓸 때 인코딩을 명시한다.
- 오래 걸리는 작업(음량 분석, 내보내기)은 진행 표시를 보여주고, 결과를 `workspace/`에 캐시해 같은 작업을 반복하지 않는다.
- ffmpeg 오류는 stderr 마지막 20줄을 사용자에게 보여준다.
- 외부 프로그램(ffmpeg, claude)은 모두 인자 리스트 + `encoding="utf-8"`로 호출하고, 테스트에서는 실행파일 경로를 주입해 가짜로 바꿀 수 있게 만든다.
- 테스트는 실제 Claude를 호출하지 않는다 (구독 사용량 소모 방지). 실제 호출 확인은 수동 점검 스크립트 `scripts/check_claude_cli.py`로 따로 둔다.
- 사용자에게 보이는 문구는 한국어.
- 새 기능을 추가하면 이 문서의 해당 섹션도 갱신한다.

## 9. 알려진 위험과 대응

| 위험 | 대응 |
|---|---|
| 데시벨 고정값이 영상마다 안 맞음 | 상대 기준(말소리 대비) 기본값, 슬라이더 즉시 미리보기 |
| 배경음악 있는 영상에서 무음 감지 실패 | Phase 6 VAD 옵션, UI 안내 |
| 자막 시간이 컷 후 어긋남 | 원본 기준 저장 + `remap` 단일 경로 + 테스트 |
| AI가 문장 중간에서 구간을 자름 | 자막 문장 경계로 맞추는 후처리 |
| Windows 한글 경로 / 자막 필터 경로 오류 | 인자 리스트 호출, 자막은 작업 폴더에 복사 후 상대 경로 |
| 캡컷 업데이트로 프로젝트 생성 실패 | 선택 기능으로 분리, 실패해도 mp4/SRT 출력은 정상 |
| `.env`/시스템의 API 키 때문에 의도치 않은 API 과금 | 하위 프로세스 환경에서 키 제거(원칙 6) + 테스트 + Windows 실기 확인 |
| 구독 사용량 한도 도달 / 로그인 만료 | `LLMError` → 복사·붙여넣기 전환 버튼 |
| `claude.cmd` 경유 시 인자 따옴표 깨짐 | 공식 설치본(`claude.exe`) 권장, `.cmd` 감지 시 경고, `manual` 대체 |
| Claude Code 출력 형식 변경(업데이트) | `structured_output` 없으면 `LLMError`, 스키마 재검증 |
| 로컬 모델 라이선스(NC) | `ollama` 선택 시 화면에 라이선스 안내 |

## 10. 상태 지도 (암묵적 상태 머신 정리, 2026-11-16)

릴스 설정(`clip`)은 project.json에 저장되는 dict이고 화면 상태는 Streamlit `st.session_state`(코드에서 `S`)다.
"어떤 키가 있느냐"로 동작이 갈리는 곳을 아래처럼 정리했다. **상태를 판단하거나 바꿀 때는 표의 '한곳'만 쓴다** (app.py 곳곳에서 키를 직접 보지 말 것).

### 10.1 릴스(clip) — 저장되는 상태

| 상태 | 값 | 판단·전환하는 한곳 | 규칙 |
|---|---|---|---|
| 컷 방식 | `capcut` > `tempo` > `legacy` | `core.clipstate.cut_mode` / `use_tempo` / `use_capcut_keeps` (app: `clip_cut_mode`, `clip_cuts`) | `clip["keeps"]`가 있으면 캡컷 조각만 씀(템포 설정은 남아 있지만 쉼). 템포를 바꾸거나 '템포 컷으로'를 누르면 `keeps`를 버림. `legacy`는 릴스 템포를 정한 적 없고 `project.cuts`가 있을 때만 |
| 엔딩 | `off` / `over` / `continue` / `fast` / `freeze` / `file` | `core.clipstate.ending_kind`, `core.compose.Ending` | `enabled`가 꺼져 있으면 나머지 값이 있어도 `off`. `fast`는 `src_in`(원본 기준)·`ff_speed`를 씀 |
| 화자별 색 | 켜짐 / 꺼짐(보관) | `core.clipstate.set_speakers` | 끄면 `speakers` → `speakers_saved`로 옮겨 이름·색 보관, `line_speakers`는 그대로 |
| 자막 줄 모양 | 레이어 > 화자 색 > 기본 | `core.export.line_layer_id` | 줄 키는 `line_key(원본 시작 시간)`. 자막 시간을 바꾸면 `LINE_MAPS`(line_layers·line_speakers)를 함께 옮긴다 (`_move_line_layer`, `_carry_line_maps`) |
| 화면 크기·위치 | `project.frame` {zoom, pan_x, pan_y} | `core.export.frame_crop`(`_layout`에서 main=True일 때만), 캡컷은 `capcut_export._pan` | 원본 영상에만. 슬라이더는 key 없이 저장값으로 그린다, 바꿀 땐 `_save_look` |
| 밝기·색 보정 | `project.grade` {brightness, contrast, saturation} | `core.export.source_look`(HDR 변환 + `grade_filter`) | 원본 영상(본편·원본에서 가져오는 엔딩·썸네일·미리보기)에만. 슬라이더는 key 없이 저장값으로 그린다(`_look_sliders`), 바꿀 땐 `_save_look` |
| 자막 원천 | SRT 그대로 / 고친 자막 | `Project.subtitles`, `set_subtitles` | `subtitles_edited`가 None이면 SRT. 고친 뒤에는 원래 SRT(`srt_subs()`)와 비교해 '지운 말'을 찾는다 |

`clipstate.summary(clip)`는 화면 맨 위 **이 릴스 상태** 줄과 제작 기록 요약에, `clipstate.problems(clip, duration)`은 "설정했지만 영상에 안 들어가는 것" 경고에 쓴다. 새 상태를 추가하면 이 두 함수와 `tests/test_clipstate.py`에 넣는다.

### 10.2 화면(session_state) — 저장되지 않는 상태

| 상태 | 키 | 규칙 |
|---|---|---|
| 화면 단계 | `page`, `selected_hl` | 고르기 칸의 항목 글자가 바뀔 수 있으면 `keep_pick(key, options, default)` + `S[f"{key}__last"]` (10.3-①) |
| 프로젝트 불러오기 | `project`, `info`, `curve`, `subs` | 넷은 항상 같이 정해진다 (`load_project`). 모듈 전역 `pj`, `curve`, `duration`은 매 실행 여기서 다시 잡는다 |
| 알림 | `<자리>_msg` | 콜백에서 `flash(자리, 종류, 글)` (또는 `S.<자리>_msg = (종류, 글)`), 화면에서 `show_flash(자리)` 한 번. 종류: ok·info·warn·error |
| 되돌리기 | `undo_stack` | 큰 작업 직전 `push_undo(이름, sel)`, 끝난 뒤 `undo_done()`. 화면은 `undo_button(...)`. **기능마다 따로 보관하지 말 것** — 순서를 바꿔 되돌리면 나중 작업이 사라진다. 맨 위부터만 되돌리고, 자막 전체 + 모든 릴스 설정을 되살린다 |
| 캡컷 가져오기 | `cc_import` | 없음 → `{data}`(내용 확인) 또는 `{error}` → 적용하면 지움 |
| 미리보기 | `preview` | 설정 해시가 파일 이름. 릴스 설정을 바꾸는 콜백은 `S.pop("preview", None)` |
| 입력칸 새로 그리기 | `sub_ver`, `tempo_ver`, `end_<sel>_ver` | 값이 코드에서 바뀌는 입력칸은 키에 버전 번호를 붙이고, 바꾼 뒤 번호를 올린다 |
| 자막 듣기 | `sub_play_req` → `sub_play_seen` / `sub_play_i` | 요청 번호가 바뀐 실행에서만 재생 대상을 정한다 |

### 10.3 Streamlit에서 실제로 겪은 함정 (고치기 전에 읽을 것)

① **고르기 칸(selectbox·radio)은 고른 항목을 '보이는 글자'로 기억한다.** 항목 글자에 시간·이름처럼 바뀌는 값이 들어가면, 바뀐 뒤 브라우저가 옛 글자를 보내 첫 항목으로 돌아간다 (캡컷 가져오기 뒤 다른 릴스가 열리던 오류). → `keep_pick` / `_pick_index`.
② **입력칸 키를 지워서 값을 '초기화'하지 말 것.** 브라우저가 기억하던 옛 값을 다시 보내 새 설정을 덮는다 (빨리감기 엔딩이 꺼진 채 저장되던 오류). 값이 저장되는 입력칸은 콜백에서 `S[key] = 값`으로 직접 넣는다 → `sync_clip_widgets(sel, clip)`. 지워도 되는 것은 버전 번호가 붙는 키뿐.
②-b **다시 그리는 도중 또 다시 그리면(슬라이더를 빠르게 끌 때) 브라우저가 화면 아래쪽 입력칸을 빠뜨린 채 값을 보낼 수 있다.** Streamlit은 새 실행 시작 때 브라우저가 보낸 목록에 없는 입력칸 값을 지우고, 그 칸들은 최솟값(슬라이더 맨 왼쪽·검정·끔·첫 항목)으로 새로 만들어진다 (11-19 자막 스타일이 크기 30·위치 0·검정으로 저장된 오류). 스타일처럼 저장되는 값은 `core.style.style_wiped`로 '한꺼번에 비었는지' 보고, 그렇다면 저장하지 않고 다음 실행에서 저장값으로 되살린다(`sty_restore`, 레이어 `ly_<id>_restore`). 같은 패턴의 새 설정 화면을 만들면 같은 보호를 넣는다. **더 나은 방법(새 화면은 이것으로)**: 저장되는 설정 슬라이더는 `key` 없이 저장값을 `value=`로 넘겨 그리고, 돌려받은 값이 다르면 저장한다 (🎨 밝기·🔍 화면 크기 — `_look_sliders`). 그러면 브라우저가 칸을 놓쳐도 저장값으로 다시 그려진다 (11-20 밝기·대비·채도 -50, 위치 -100으로 까맣게 나온 오류).
③ **AppTest는 ①②를 잡지 못한다** (브라우저처럼 옛 값을 보내지 않음). 이런 변경은 "브라우저가 옛 값을 보내도 맞는가"를 코드로 따져 보고, 가능하면 옛 값을 `session_state`에 직접 넣어 흉내 낸다.
④ 콜백(`on_click`/`on_change`)은 스크립트보다 먼저 돈다 — 입력칸 값을 바꾸는 일은 콜백에서만. 같은 이름의 버튼 둘은 `key`가 필요하다. 펼침(expander) 안에 펼침은 못 넣는다(popover 사용).
⑤ `core/` 모듈을 고치면 실행 중인 앱은 옛 모듈을 쓴다 → run.bat을 다시 켜야 한다 (ImportError·옛 동작의 흔한 원인).
⑥ plotly는 메모리에 있는 pandas를 빌려 쓴다 → app.py 맨 위에서 `import pandas`를 먼저 한다.
⑦ **③ 제작 기록 화면은 영상을 안 불러와도 보이도록 스크립트 중간에서 끝난다.** 그 화면의 콜백(`open_from_history` 등)이 부르는 함수·상수는 그보다 **위에** 정의돼 있어야 한다 (`sync_clip_widgets`, `SPEEDS`를 아래에 두었다가 NameError). 화면을 고치면 세 단계와 '기록에서 열기'를 모두 한 번씩 열어 본다.

### 10.4 고친 뒤 확인하는 법 (에이전트용)

- 단위 테스트: `python -m pytest -q tests` (실제 Claude 호출 없음, ffmpeg·pycapcut 없으면 해당 테스트는 건너뜀).
- 화면 흐름: `streamlit.testing.v1.AppTest`로 **작업물 복사본**에서 돌린다. 실제 작업물을 건드리지 않게 실행 전에
  `REELCUTTER_WORKSPACE`(복사본 폴더), `REELCUTTER_CACHE`, `REELCUTTER_EXPORT_DIR`, `CAPCUT_DRAFT_DIR`를 임시 폴더로 정한다 (`.env`보다 환경 변수가 우선).
  `at.session_state["video_path"] = 원본 경로` → "불러오기" 버튼 → `page`를 편집 단계로 → `selected_hl` 선택 → 버튼은 `key`로 누른다.
- 영상 결과는 직접 볼 수 없으니: 길이(`media_info`), 장면 모음(ffmpeg `tile`), 음량 곡선(`waveform`)으로 확인하고, **소리는 확인하지 못했다고 사용자에게 말한다.**
- 파일은 UTF-8·LF로 쓴다 (`write_bytes(text.encode("utf-8"))`). 셸 here-doc에 한글을 넣으면 깨질 수 있어 패치 스크립트는 파일로 만들어 실행한다.

## 11. 🎬 타임라인 편집 화면 (2026-11-25)

- 화면: `components/timeline/index.html` 하나 (빌드 없음, Streamlit 컴포넌트 메시지를 직접 주고받음). `app.py`의 `_timeline = components.declare_component(...)`.
- 데이터: `tlv.payload(...)` — 모든 시간은 원본 기준. 플레이어는 프록시(원본 [a, b])를 재생하며 남길 구간(keeps) 밖은 건너뛰고, 자막은 `clip_events`(완성 영상 시간)를 `pieces`로 원본↔완성 시간을 바꿔 HTML로 겹쳐 그린다.
- 프록시: `static/proxy/<화면설정 지문>_<a>_<b>.mp4` (git 제외). `.streamlit/config.toml`의 `enableStaticServing = true`로 `/app/static/proxy/…`에서 읽는다. 이미 덮는 프록시가 있으면 다시 만들지 않는다(`find_proxy`).
- 편집 흐름: 컴포넌트가 `{op, nonce, …}`를 돌려줌 → `S.tl_pending`에 두고 `st.rerun()` → 다음 실행 **맨 앞(입력칸을 그리기 전)**에서 `apply_timeline_event`가 적용 (구간 입력칸 `s_<sel>`/`e_<sel>`도 바꿀 수 있게). 같은 nonce는 한 번만. 모든 편집은 `push_undo`/`undo_done`.
  - op: `sub_update`·`subs_times`(롤링)·`sub_split`·`sub_delete`·`sub_add`·`sub_merge`·`sub_speaker`·`sub_layer`·`keeps`·`seg`·`undo`. 자막은 (i, orig=[s, e, text])로 찾는다(그새 바뀌었으면 적용하지 않고 알림).
  - V1 조각을 고치면 `clip["keeps"]`(source="timeline") = 직접 다듬은 컷 → 템포 설정은 쉼. 템포를 다시 고르면 버려진다.
- 레이아웃: 위 구간·상태 → `tl_box`(타임라인, 아래 값이 다 정해진 뒤 채움) → `edit_panel` 한 칸만 그림. 안 그리는 칸의 값은 저장값에서 읽는다(스타일 `pj.subtitle_style`, 엔딩 `clip["ending"]`, 화면·밝기 `saved_frame/grade`). 영상 옵션 `opt_*`는 매 실행 `S[k] = S.get(k)`로 살려 둔다.
- **타임라인 위쪽 요소 수가 바뀌면 컴포넌트가 새로 그려져 확대·재생헤드가 초기화된다** → 늘었다 줄었다 하는 알림은 `st.container()` 한 칸 안에 (`clip_status`).
- 확인: 브라우저 창에서 직접(테스트 작업물 복사본 + 다른 포트로 `streamlit run`). AppTest는 컴포넌트를 그리지 않는다.

## 12. 🎨 자막 템플릿 · 캡컷 크기 (2026-12-01)

- `core/sub_templates.py`: 템플릿 **내용은 코드에 없다** — 작업 폴더의 `subtitle_templates.json`(git 제외, 없으면 기능 숨김)에서 읽는다. 남이 만든 템플릿 자료를 공개 저장소에 다시 배포하지 않기 위해서. 테스트는 만든 예시 묶음으로.
  - 값은 캡컷 화면 숫자 그대로 적고 `role_style`로 우리 스타일로 바꾼다. 메인 → `pj.subtitle_style`, 인트로 → 고정 문구 레이어, 포인트 → 자막 스타일 레이어 (레이어에 `template`·`template_role`). 다시 넣으면 같은 역할 레이어의 id·문구를 이어받아 `line_layers`가 풀리지 않게. `clip["template_prev_style"]` = 템플릿 빼기로 돌아갈 기본 자막 스타일.
- 캡컷 크기 ↔ px (`core/style.py`): 캡컷 크기 1 = em 6.4px(세로 1920), 획 두께 1 = em × 0.0042. 11-29 캡컷 초안 표지(`draft_cover.jpg`)에서 잰 값. 우리 크기(ASS Fontsize)는 libass가 OS/2 winAscent+winDescent 높이로 맞추므로 `line_ratio(font_file)`를 곱한다. 캡컷 보내기(`text_params`)·가져오기(`text_position`)도 같은 식 (전에는 px/12).
- 글꼴: `core/fontpack.py`가 템플릿 파일의 `downloads`를 `static/fonts/`에 받는다(woff/woff2는 ttf로 변환, zip은 `주소#안의 경로`). git 제외. `font_files()`가 이 폴더도 읽고, 타임라인 화면은 payload `fonts`로 `/app/static/fonts/…`를 FontFace로 불러온다. **'수정 금지' 글꼴은 웹 글꼴을 바꾸지 말고 저작권자 원본 주소를 적는다.** 자동으로 못 받는 것은 `manual`(안내 링크) + `fallback`(받기 전 대신 쓸 글꼴).
- **글꼴 파일에 굵게(bold)를 켜면 libass가 가짜 굵기를 덧입힌다** → 템플릿은 기본 bold=False (굵은 글꼴 파일을 고른다).
- 템플릿 만들기·가져오기: `from_current`(지금 기본 자막 + 인트로·포인트 레이어 → 캡컷 숫자, `role_from_style`은 `role_style`의 반대), `merge`(같은 id는 새 번호, 글꼴 표 등은 없는 것만), `remove`, `save`(작업 폴더). 넣기·빼기는 되돌리기에 쌓인다(`_undo_state`에 `subtitle_style` 포함).

## 13. ✎ 자막 줄마다 모양 (트랙 스타일 위에 덮기, 2026-12-01)

- `clip["line_styles"] = {line_key: {스타일 일부…, "effect"}}` → `ExportOptions.line_styles`. 트랙 스타일 = `_base_layer_id`(고른 자막 레이어 > 화자 색 > 기본 자막). 덮은 줄은 `override_id(base, ov)` = `"<base>~s<해시>"` 레이어를 `layer_list`가 만들어 ASS·캡컷·타임라인이 그대로 쓴다(같은 모양이면 레이어 하나). 레이어를 숨기거나 지웠으면 기본 자막 위에 덮는다.
- `LINE_MAPS`에 `line_styles` 포함 → 자막 시간 옮기기·나누기·합치기·캡컷 가져오기에서 같이 따라간다.
- 타임라인 op: `sub_style`(바꾼 칸만 보냄, `style: null` = 지우기, 글꼴 이름 → 이 PC 글꼴 파일), `sub_style_push`(트랙 스타일에 반영: 레이어면 그 레이어, 아니면 `pj.subtitle_style`·`main_effect` — 같은 트랙에서 똑같이 바꾼 줄도 지움), `sub_style_layer`(새 자막 스타일 레이어 + 그 줄에 지정). payload: 줄마다 `ov`, `font_list`, `effects`, styles마다 `effect`.

## 14. ✨ 글자 일부 꾸미기 (2026-12-01)

- `clip["line_spans"] = {line_key: [{"t": 글자, "n": 몇 번째로 나오는 글자인지, "style": {color·font_name·font_file·size·bold·italic·underline·outline·outline_color}}]}` → `ExportOptions.line_spans`. 위치가 아니라 글자로 찾는다(`spans.find`) — 문구를 고쳐 글자가 없어지면 그냥 무시.
- `core/spans.py`: `clip_events(..., marks=True)`일 때만 화면 나누기 전에 글자 앞뒤에 표시(`\ue000`+번호 글자 … `\ue001`, 유니코드 개인 영역)를 넣는다. 줄 나누기·시간 나누기는 표시를 글자로 세지 않는다(`subtitles._vlen`). `build_ass_layers(spans=표)`가 표시 → `{\fn\fs\1c…}` 태그로 바꾸고, 끝나면 **바꾼 칸만 원래 스타일 값으로 되돌린다**(`\r`은 효과 애니메이션까지 풀어서 안 씀). 테이프·올라오기(subfx) 레이어는 표시를 지운다.
- marks=True를 쓰는 곳: 내보내기(`export_clip`, SRT는 `spans.strip`), 타임라인 화면(payload `span_styles`, JS `spanMarkup`), 자막 목록 장면(`subtitle_frames`). 그 밖(`clip_subs`·캡컷 보내기)은 기본 marks=False라 글자만.
- 타임라인 op: `sub_span`(t, n, style — 같은 글자면 합치고, 겹치는 꾸밈은 지우고 새로), `sub_span_del`(j). `LINE_MAPS`에 `line_spans`.

## 15. 📦 배경 박스 조절 (2026-12-02)

- `SubtitleStyle.box_height`·`box_width`(캡컷 배경 높이·너비, 14 = 기본 여백 = 글자 크기 × 0.18)·`box_round`(0~100)·`box_mode`(line | block | full). 기본값이면 예전처럼 ASS 박스(BorderStyle 3), 하나라도 바꾸면 `style.drawn_box` → `subfx.box_events`가 둥근 네모 도형(`round_rect`, 베지어 모서리)으로 그리고 글자는 테두리 없이 그 위에 (테이프와 같은 길). 테이프 띠도 높이·너비로 여백이 바뀐다.
- 캡컷: `TextBackground(round_radius, height, width)` = 숫자 / 100. 템플릿: `box_h`·`box_w`·`box_round`·`box_mode`.
- **화면 입력칸은 키에 지금 값을 넣어(`sty_box_height~14`) 매번 새로 그리고, 값은 입력칸 상태가 아닌 그냥 저장값(`sty_box_height`)으로 둔다.** 처음에 보통 키로 만들었더니 (꺼진 팝오버 안이라) 브라우저가 칸을 최솟값 0으로 만들어 열어 보기만 해도 0이 저장됐다 (§10의 '입력칸이 최솟값으로 새로 만들어짐'과 같은 문제).

## 16. 🧠 내 편집 학습 (2026-12-07)

- `core/learn.py`: 작업 폴더의 모든 `history.json`(릴스마다 가장 최근 기록, `auto` 제외)과 `project.json`을 읽어 배운다. 무게 = 0.5^(지난 날 / 45). 숫자는 가중 중앙값, 켜고 끄는 칸·배속은 가중 최빈값. 내보낸 릴스 3편 미만이면 템포·배속은 배우지 않는다.
- 자막: 원래 SRT와 `subtitles_edited`를 **내보낸 구간 안에서만** 부호를 뺀 낱말로 맞춰 비교 → 따옴표만 뺀 낱말(3곳 이상 & 절반 이상이면 규칙), 두 번 이상 지운 짧은 말(말버릇), 세 번 이상 똑같이 고친 낱말. `clean_subs`는 말버릇을 줄 앞·뒤에서만 지운다.
- 적용: `apply_result` → `apply_to_candidates`(ai_start·ai_end 저장, 경계 차이·배속·템포 `preset: "learned"`), `clip_tempo` 기본값 = 배운 템포, AI 요청 앞에 `guide_text`(실제로 만든 후보·안 만든 후보·길이). `learned()`는 제작 기록이 학습보다 새로우면 다시 배운다(`refresh`, 몇 초).
- AI가 처음 준 구간 경계는 이 기능 전에는 남지 않아 `shift`는 새 후보가 쌓인 뒤부터 배운다 (3편 이상).
- 앱 함수 순서 주의: `page_history()`가 파일 중간에서 실행되므로 거기서 쓰는 함수(`learned`, `learn_panel`)는 그보다 위에 둔다.
