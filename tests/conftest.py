"""Give audio tests a temporary PATH without changing the runtime package."""

import os
import shutil
from pathlib import Path

import pytest


@pytest.fixture(scope="session", autouse=True)
def test_audio_tools(tmp_path_factory):
    if not shutil.which("ffmpeg"):
        import imageio_ffmpeg

        folder = tmp_path_factory.mktemp("tools")
        target = folder / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
        shutil.copy2(Path(imageio_ffmpeg.get_ffmpeg_exe()), target)
        target.chmod(0o755)
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("PATH", str(folder), prepend=os.pathsep)
            yield
    else:
        yield
