import pytest

from instagram_analyzer.settings import DEFAULT_DATA_DIR
from make_captures import check_data_dir


def test_refuses_real_data_folder():
    # 경로만 비교하고 실제 폴더는 열지 않는다
    for folder in (DEFAULT_DATA_DIR, DEFAULT_DATA_DIR / "raw", DEFAULT_DATA_DIR / ".." / "data"):
        with pytest.raises(SystemExit, match="data/"):
            check_data_dir(folder)


def test_refuses_folder_with_files(tmp_path):
    assert check_data_dir(tmp_path / "new") == (tmp_path / "new").resolve()
    (tmp_path / "file").touch()
    with pytest.raises(SystemExit, match="비어"):
        check_data_dir(tmp_path)
