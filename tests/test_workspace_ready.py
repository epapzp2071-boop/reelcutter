"""클라우드 작업 폴더가 꺼져 있을 때 (드라이브째 사라짐) 알아채기."""
from core import paths


def test_workspace_ready(tmp_path, monkeypatch):
    monkeypatch.setenv(paths.WORKSPACE_KEY, str(tmp_path / "ws"))
    assert paths.workspace_ready()                                  # 위 폴더가 있으면 만들 수 있다
    monkeypatch.setenv(paths.WORKSPACE_KEY, str(tmp_path / "없음" / "ReelCutter" / "workspace"))
    assert not paths.workspace_ready()
    monkeypatch.setenv(paths.WORKSPACE_KEY, "Q:\내 드라이브\ReelCutter\workspace")
    assert not paths.workspace_ready()


def test_cloud_app_guess(tmp_path, monkeypatch):
    pf = tmp_path / "pf"
    (pf / "Google" / "Drive File Stream").mkdir(parents=True)
    (pf / "Google" / "Drive File Stream" / "launch.bat").write_text("x")
    monkeypatch.setenv("ProgramFiles", str(pf))
    name, p = paths.cloud_app(paths.Path("G:\내 드라이브\ReelCutter\workspace"))
    assert name == "구글 드라이브" and p.name == "launch.bat"
    assert paths.cloud_app(paths.Path("D:\reelcutter\workspace")) is None
