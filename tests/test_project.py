"""다른 위치·다른 PC로 옮긴 프로젝트 이어받기."""
import json
from pathlib import Path

import pytest

import core.project as project
from core.project import Project, relocated_path, same_file


@pytest.fixture
def ws(tmp_path, monkeypatch):
    w = tmp_path / "workspace"
    monkeypatch.setenv("REELCUTTER_WORKSPACE", str(w))      # 작업 위치 (core.paths)
    monkeypatch.setenv("REELCUTTER_CACHE", str(w))
    return w


def make_files(base: Path, video_bytes=b"v" * 100):
    (base / "자료").mkdir(parents=True)
    (base / "원본 영상.mp4").write_bytes(video_bytes)
    (base / "원본 영상.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\n안녕\n", encoding="utf-8")
    (base / "자료" / "인트로.mp4").write_bytes(b"i")
    (base / "커피.png").write_bytes(b"p")
    return base / "원본 영상.mp4"


def saved_project(ws, video):
    pj = Project.for_video(video)
    base = video.parent
    pj.subtitles_srt = str(base / "원본 영상.srt")
    pj.manual_cuts = [[1.0, 2.0]]
    pj.highlights = [{"id": "h1", "title": "첫 손님", "start": 0, "end": 20,
                      "inserts": [{"file": str(base / "자료" / "인트로.mp4"), "at": 0, "length": 2}],
                      "overlays": [{"file": str(base / "커피.png"), "start": 3, "end": 5}]}]
    pj.save()
    return pj


def test_same_path_resumes(ws, tmp_path):
    v = make_files(tmp_path / "PC1")
    saved_project(ws, v)
    pj = Project.for_video(v)
    assert pj.manual_cuts == [[1.0, 2.0]] and pj.moved_from is None and pj.source_size == 100


def test_moved_folder_resumes_and_relocates(ws, tmp_path):
    old = make_files(tmp_path / "PC1" / "영상")
    saved_project(ws, old)
    new = make_files(tmp_path / "PC2" / "다른 폴더")         # 같은 파일들을 다른 위치에
    for f in (tmp_path / "PC1").rglob("*"):                 # 예전 위치는 사라짐 (다른 PC)
        if f.is_file():
            f.unlink()
    pj = Project.for_video(new)
    assert pj.name == "원본 영상" and pj.manual_cuts == [[1.0, 2.0]]
    assert pj.moved_from and pj.source_video == str(new) and pj.relocated == 3
    assert pj.missing_files() == []
    assert Path(pj.highlights[0]["inserts"][0]["file"]) == (new.parent / "자료" / "인트로.mp4").resolve()
    pj.save()
    again = Project.for_video(new)                           # 저장 후 다시 열면 그냥 이어받기
    assert again.moved_from is None


def test_find_in_folder_for_scattered_files(ws, tmp_path):
    old = make_files(tmp_path / "PC1")
    saved_project(ws, old)
    new_dir = tmp_path / "PC2"
    new_dir.mkdir()
    new = new_dir / "원본 영상.mp4"
    new.write_bytes(b"v" * 100)                              # 영상만 옮김, 나머지는 다른 곳에
    other = tmp_path / "흩어진 자료" / "하위"
    other.mkdir(parents=True)
    (other / "인트로.mp4").write_bytes(b"i")
    (other / "커피.png").write_bytes(b"p")
    for f in (tmp_path / "PC1").rglob("*"):
        if f.is_file():
            f.unlink()
    pj = Project.for_video(new)
    assert pj.relocated == 0 and len(pj.missing_files()) == 3
    assert pj.find_in_folder(tmp_path / "흩어진 자료") == 2
    assert [label for label, _ in pj.missing_files()] == ["자막 SRT"]
    srt = tmp_path / "원본 영상.srt"
    srt.write_text("x", encoding="utf-8")
    assert pj.replace_path(pj.missing_files()[0][1], str(srt)) == 1 and pj.missing_files() == []


def test_different_video_same_name_does_not_overwrite(ws, tmp_path):
    v1 = make_files(tmp_path / "A")
    saved_project(ws, v1)
    v2 = make_files(tmp_path / "B", video_bytes=b"x" * 999)  # 이름 같고 크기 다름 = 다른 영상
    pj = Project.for_video(v2)
    assert pj.name == "원본 영상 (2)" and pj.manual_cuts == []
    pj.save()
    first = json.loads((ws / "원본 영상" / "project.json").read_text(encoding="utf-8"))
    assert first["manual_cuts"] == [[1.0, 2.0]]               # 기존 작업 그대로
    assert Project.for_video(v2).name == "원본 영상 (2)"      # 다시 열어도 자기 프로젝트


def test_old_project_without_size_resumes_by_name(ws, tmp_path):
    v = make_files(tmp_path / "A")
    pj = saved_project(ws, v)
    p = pj.dir / "project.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    data.pop("source_size")
    data["source_video"] = "C:/예전/PC/원본 영상.mp4"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    assert Project.for_video(v).manual_cuts == [[1.0, 2.0]]


def test_helpers(tmp_path):
    a = tmp_path / "x" / "a.srt"
    a.parent.mkdir()
    a.write_text("1", encoding="utf-8")
    assert relocated_path(Path("C:/old/x/a.srt"), Path("C:/old"), tmp_path) == a.resolve()
    assert relocated_path(Path("C:/old/x/none.srt"), Path("C:/old"), tmp_path) is None
    b = tmp_path / "a.srt"
    b.write_text("1", encoding="utf-8")
    assert same_file(a, b) and same_file(Path("C:/사라진/a.srt"), a)
    b.write_text("22", encoding="utf-8")
    assert not same_file(a, b)


def test_style_presets(tmp_path, monkeypatch):
    from core import paths
    from core.project import delete_style_preset, load_style_presets, save_style_preset
    monkeypatch.setenv(paths.WORKSPACE_KEY, str(tmp_path / "ws"))
    assert load_style_presets() == {}
    save_style_preset(" 메이플 ", {"font_name": "Maplestory Light", "size": 100})
    save_style_preset("크게", {"size": 130})
    save_style_preset("메이플", {"font_name": "Maplestory Light", "size": 96})     # 같은 이름은 덮어씀
    assert load_style_presets() == {"메이플": {"font_name": "Maplestory Light", "size": 96}, "크게": {"size": 130}}
    delete_style_preset("크게")
    assert list(load_style_presets()) == ["메이플"]
    with pytest.raises(ValueError):
        save_style_preset("  ", {})


def test_layer_presets(tmp_path, monkeypatch):
    from core import paths
    from core.project import delete_layer_preset, load_layer_presets, save_layer_preset
    monkeypatch.setenv(paths.WORKSPACE_KEY, str(tmp_path / "ws"))
    L = {"id": "abc123", "kind": "text", "name": "제목", "text": "*꿀팁* 하나", "start": None, "end": None,
         "style": {"size": 98, "position": 72.0}}
    save_layer_preset("인트로 문구", L)
    p = load_layer_presets()
    assert list(p) == ["인트로 문구"] and "id" not in p["인트로 문구"]               # id는 불러올 때 새로
    assert p["인트로 문구"]["text"] == "*꿀팁* 하나" and p["인트로 문구"]["style"]["size"] == 98
    delete_layer_preset("인트로 문구")
    assert load_layer_presets() == {}
    with pytest.raises(ValueError):
        save_layer_preset(" ", L)
