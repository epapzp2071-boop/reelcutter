"""클라우드 연동: 저장 위치 바꾸기, 작업물·원본 복사, 다른 PC에서 경로 다시 찾기, 캐시는 로컬."""
import json
import os

import pytest

from core import cache, history, paths, project, sync
from core.project import Project


@pytest.fixture
def env(tmp_path, monkeypatch):
    """PC1: 원래 작업 폴더 + 원본 폴더, 클라우드 폴더."""
    local = tmp_path / "PC1 프로그램" / "workspace"
    media = tmp_path / "다운로드"
    cloud = tmp_path / "OneDrive"
    for d in (local, media, cloud):
        d.mkdir(parents=True)
    monkeypatch.setenv(paths.WORKSPACE_KEY, str(local))
    monkeypatch.setenv(paths.CACHE_KEY, str(local))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "로컬"))
    video = media / "원본 영상.mp4"
    video.write_bytes(b"v" * 1000)
    (media / "원본 영상.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\n안녕\n", encoding="utf-8")
    (media / "인트로.mp4").write_bytes(b"i" * 300)
    pj = Project.for_video(video)
    pj.subtitles_srt = str(media / "원본 영상.srt")
    voice = pj.dir / "voice" / "녹음_a.wav"
    voice.parent.mkdir(parents=True)
    voice.write_bytes(b"w")
    pj.highlights = [{"id": "h1", "title": "첫 릴스", "start": 0, "end": 5,
                      "inserts": [{"file": str(media / "인트로.mp4"), "at": 0, "length": 1}],
                      "ending": {"enabled": True, "voice": str(voice)}}]
    pj.save()
    (pj.dir / "preview").mkdir()
    (pj.dir / "preview" / "p.mp4").write_bytes(b"p" * 50)               # 캐시: 클라우드로 안 옮김
    (pj.dir / "loudness.npy").write_bytes(b"n")
    out = pj.dir / "exports" / "첫 릴스" / "첫 릴스.mp4"
    out.parent.mkdir(parents=True)
    out.write_bytes(b"o")
    history.record(pj.dir, kind="mp4", clip_id="h1", clip=pj.highlights[0], seg_s=0, seg_e=5, title="첫 릴스",
                   options={}, style={}, mp4=out)
    return {"local": local, "media": media, "cloud": cloud, "pj": pj, "tmp": tmp_path}


def test_save_env_and_workspace(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text("LLM_PROVIDER=claude_cli\nREELCUTTER_WORKSPACE=old\n", encoding="utf-8")
    monkeypatch.delenv(paths.WORKSPACE_KEY, raising=False)
    monkeypatch.delenv(paths.CACHE_KEY, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "로컬"))
    assert paths.workspace() == paths.default_workspace() and paths.cache_root() == paths.default_workspace()
    paths.save_env(paths.WORKSPACE_KEY, str(tmp_path / "클라우드 작업"), f)
    assert f.read_text(encoding="utf-8").splitlines() == ["LLM_PROVIDER=claude_cli",
                                                           f"REELCUTTER_WORKSPACE={tmp_path / '클라우드 작업'}"]
    assert paths.workspace() == tmp_path / "클라우드 작업"
    assert paths.cache_root() == tmp_path / "로컬" / "ReelCutter" / "cache"     # 클라우드면 캐시는 로컬
    paths.save_env(paths.WORKSPACE_KEY, None, f)
    assert paths.workspace() == paths.default_workspace() and "REELCUTTER" not in f.read_text(encoding="utf-8")


def test_copy_to_cloud_and_open_on_other_pc(env, monkeypatch):
    dst = sync.sync_workspace(env["cloud"])
    assert dst == env["cloud"] / "ReelCutter" / "workspace" and sync.sync_workspace(dst) == dst
    p = sync.plan(env["local"], dst, with_media=True)
    assert p["projects"][0]["status"] == "copy" and p["media_bytes"] == 1000 + 300 + os.path.getsize(env["pj"].subtitles_srt)
    seen = []
    rep = sync.copy_workspace(env["local"], dst, with_media=True, progress=lambda d, t, n: seen.append((d, t)))
    assert rep == {"copied": ["원본 영상"], "skipped": [], "media": 3} and seen[-1][0] == seen[-1][1]
    proj = dst / "원본 영상"
    assert (proj / "voice" / "녹음_a.wav").exists() and (proj / "exports" / "첫 릴스" / "첫 릴스.mp4").exists()
    assert not (proj / "preview").exists() and not (proj / "loudness.npy").exists()    # 캐시는 안 옮김
    media = env["cloud"] / "ReelCutter" / "원본" / "원본 영상"
    data = json.loads((proj / "project.json").read_text(encoding="utf-8"))
    assert data["source_video"] == str(media / "원본 영상.mp4") and data["subtitles_srt"] == str(media / "원본 영상.srt")
    h = data["highlights"][0]
    assert h["inserts"][0]["file"] == str(media / "인트로.mp4")
    assert h["ending"]["voice"] == str(proj / "voice" / "녹음_a.wav")             # 프로젝트 폴더 안 → 새 위치
    hist = json.loads((proj / "history.json").read_text(encoding="utf-8"))[0]
    assert hist["clip"]["inserts"][0]["file"] == str(media / "인트로.mp4")       # 기록 속 설정도
    assert (env["local"] / "원본 영상" / "project.json").exists()                  # 원래 것은 그대로
    assert sync.copy_workspace(env["local"], dst, with_media=True)["skipped"] == ["원본 영상"]   # 덮어쓰지 않음

    # ── 다른 PC: 클라우드 폴더가 다른 경로에 있다 (사용자 이름·드라이브가 다름) ──
    pc2 = env["tmp"] / "PC2" / "Users" / "other" / "OneDrive"
    pc2.parent.mkdir(parents=True)
    os.rename(env["cloud"], pc2)
    ws2 = sync.sync_workspace(pc2)
    monkeypatch.setenv(paths.WORKSPACE_KEY, str(ws2))
    monkeypatch.delenv(paths.CACHE_KEY)
    lst = project.list_projects()
    assert [x["name"] for x in lst] == ["원본 영상"]
    src = lst[0]["found"]
    assert src == pc2 / "ReelCutter" / "원본" / "원본 영상" / "원본 영상.mp4"     # 원본을 클라우드 기준으로 다시 찾음
    pj2 = Project.for_video(src)
    assert pj2.dir == ws2 / "원본 영상" and pj2.missing_files() == []                # SRT·끼워넣기·녹음 경로 자동 수정
    assert pj2.highlights[0]["ending"]["voice"] == str(ws2 / "원본 영상" / "voice" / "녹음_a.wav")
    assert pj2.cache_dir == env["tmp"] / "로컬" / "ReelCutter" / "cache" / "원본 영상"
    assert history.find_file(history.load(pj2.dir)[0]["mp4"], pj2.dir).exists()


def test_other_editor_warning(env, monkeypatch):
    pj = env["pj"]
    assert pj.other_editor() is None                                           # 이 PC가 저장
    (pj.dir / project.LOCK_FILE).write_text(json.dumps({"host": "다른PC", "time": __import__("time").time()}),
                                            encoding="utf-8")
    assert pj.other_editor() == "다른PC"
    (pj.dir / project.LOCK_FILE).write_text(json.dumps({"host": "다른PC", "time": 0}), encoding="utf-8")
    assert pj.other_editor() is None                                           # 오래전이면 경고 안 함


def test_cache_in_local_folder(env, monkeypatch):
    dst = sync.sync_workspace(env["cloud"])
    sync.copy_workspace(env["local"], dst, with_media=False)
    monkeypatch.setenv(paths.WORKSPACE_KEY, str(dst))
    monkeypatch.delenv(paths.CACHE_KEY)
    cr = paths.cache_root()
    (cr / "원본 영상" / "style_preview").mkdir(parents=True)
    (cr / "원본 영상" / "style_preview" / "a.png").write_bytes(b"x" * 10)
    u = cache.usage()
    assert u["style_preview"] == (1, 10) and u["exports"][0] == 1
    assert cache.clear(["style_preview"]) == (1, 10)


def test_select_projects_and_space_check(env, monkeypatch):
    dst = sync.sync_workspace(env["cloud"])
    assert sync.plan(env["local"], dst, True, names=[])["projects"] == []
    assert sync.copy_workspace(env["local"], dst, False, names=["없는 작업"])["copied"] == []
    monkeypatch.setattr(sync, "free_space", lambda p: 10)                   # 공간 부족 → 시작 전에 멈춤
    with pytest.raises(OSError, match="공간이 부족"):
        sync.copy_workspace(env["local"], dst, True)
    assert not (dst / "원본 영상").exists()


def test_copy_without_source_video(env, monkeypatch):
    """원본 영상만 빼고 옮기기: 다른 PC에서는 원본을 직접 골라 이어서 작업."""
    dst = sync.sync_workspace(env["cloud"])
    p = sync.plan(env["local"], dst, True, include_source=False)
    assert p["media_bytes"] == 300 + os.path.getsize(env["pj"].subtitles_srt)           # 인트로 + SRT (원본 1000 제외)
    rep = sync.copy_workspace(env["local"], dst, True, include_source=False)
    assert rep["media"] == 2
    media = env["cloud"] / "ReelCutter" / "원본" / "원본 영상"
    assert sorted(f.name for f in media.iterdir()) == ["원본 영상.srt", "인트로.mp4"]
    data = json.loads((dst / "원본 영상" / "project.json").read_text(encoding="utf-8"))
    assert data["source_video"] == str(env["media"] / "원본 영상.mp4")                  # 원본 경로는 그대로
    # 다른 PC: 원본은 사용자가 다른 곳에 둔 같은 파일을 고른다 → 이름·크기로 이어받고 자막·자료는 클라우드에서
    pc2_video = env["tmp"] / "외장하드" / "원본 영상.mp4"
    pc2_video.parent.mkdir()
    pc2_video.write_bytes(b"v" * 1000)
    import shutil
    shutil.rmtree(env["media"])
    monkeypatch.setenv(paths.WORKSPACE_KEY, str(dst))
    monkeypatch.delenv(paths.CACHE_KEY)
    assert project.list_projects()[0]["found"] is None                                 # 목록에는 '원본 없음'
    pj2 = Project.for_video(pc2_video)
    assert pj2.dir == dst / "원본 영상" and pj2.missing_files() == []
    assert pj2.subtitles_srt == str(media / "원본 영상.srt")


def test_google_drive_root_and_unwritable(tmp_path):
    g = tmp_path / "G드라이브"
    (g / "내 드라이브").mkdir(parents=True)
    (g / "다른 컴퓨터").mkdir()
    assert sync.sync_workspace(g) == g / "내 드라이브" / "ReelCutter" / "workspace"      # G:\ → G:\내 드라이브
    assert sync.sync_workspace(g / "내 드라이브") == g / "내 드라이브" / "ReelCutter" / "workspace"
    blocker = tmp_path / "파일"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(OSError, match="파일을 만들 수 없습니다"):
        sync.check_writable(blocker / "ReelCutter" / "workspace")


def test_find_source_in_other_project_folder(env, monkeypatch):
    """원본을 안 옮긴 다른 PC: 다른 작업의 원본이 있는 폴더나 골라 둔 영상의 폴더에서 같은 이름·크기로 찾는다."""
    dst = sync.sync_workspace(env["cloud"])
    sync.copy_workspace(env["local"], dst, True, include_source=False)
    pc2 = env["tmp"] / "D드라이브" / "영상 작업"
    pc2.mkdir(parents=True)
    import shutil
    shutil.rmtree(env["media"])
    monkeypatch.setenv(paths.WORKSPACE_KEY, str(dst))
    monkeypatch.delenv(paths.CACHE_KEY)
    assert project.list_projects()[0]["found"] is None                                 # 아직 이 PC에 없음
    (pc2 / "원본 영상.mp4").write_bytes(b"v" * 999)                                     # 이름만 같고 크기가 다름
    assert project.list_projects([pc2])[0]["found"] is None
    (pc2 / "원본 영상.mp4").write_bytes(b"v" * 1000)
    assert project.list_projects([pc2])[0]["found"] == pc2 / "원본 영상.mp4"           # 골라 둔 영상의 폴더에서 찾음
    other = Project.for_video(_video(pc2, "다른 영상.mp4"))                            # 이 PC에서 연 다른 작업
    other.save()
    found = {x["name"]: x["found"] for x in project.list_projects()}
    assert found["원본 영상"] == pc2 / "원본 영상.mp4"                                   # 다른 작업의 원본 폴더에서 찾음


def _video(folder, name):
    v = folder / name
    v.write_bytes(b"x" * 10)
    return v


def test_style_presets_copied_to_cloud(env):
    dst = sync.sync_workspace(env["cloud"])
    (env["local"] / "subtitle_styles.json").write_text(json.dumps({"A": {"size": 1}, "B": {"size": 2}}),
                                                       encoding="utf-8")
    dst.mkdir(parents=True)
    (dst / "subtitle_styles.json").write_text(json.dumps({"B": {"size": 9}}), encoding="utf-8")
    sync.copy_workspace(env["local"], dst, with_media=False)
    assert json.loads((dst / "subtitle_styles.json").read_text(encoding="utf-8")) == {"A": {"size": 1}, "B": {"size": 9}}


def test_layer_presets_copied_to_cloud(env):
    dst = sync.sync_workspace(env["cloud"])
    (env["local"] / "layer_presets.json").write_text(json.dumps({"문구": {"kind": "text", "text": "가"}}),
                                                     encoding="utf-8")
    sync.copy_workspace(env["local"], dst, with_media=False)
    assert json.loads((dst / "layer_presets.json").read_text(encoding="utf-8")) == {"문구": {"kind": "text", "text": "가"}}
