"""Copy the editable workspace without audio, exports or machine-local credentials."""

import shutil
import tempfile
from pathlib import Path

from .workspace import Workspace


def copy_workspace(workspace: Workspace, target: Path) -> Path:
    root = workspace.root
    target = target.resolve()
    if target.is_relative_to(root) or target.exists():
        raise ValueError("请选择工作区以外的新目录，已有目录不会被覆盖。")
    config = workspace.load_config()
    for source in config.sources:
        if target.is_relative_to(Path(source.path).resolve()):
            raise ValueError("不能在原始音乐目录中创建工作区。")
    # Stage alongside the destination so readers never see a partial copy.
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        staging = Path(temp) / "copy"
        staging.mkdir()
        for path in (
            workspace.config_path,
            workspace.export_state_path,
            workspace.tracks_dir,
            workspace.covers_dir,
        ):
            if path.is_symlink() or path.is_junction():
                raise ValueError("不能复制含符号链接或目录联接的工作区。")
            if path.is_dir():
                for item in path.rglob("*"):
                    if item.is_symlink() or item.is_junction():
                        raise ValueError("不能复制含符号链接或目录联接的工作区。")
                shutil.copytree(path, staging / path.name)
            else:
                shutil.copy2(path, staging / path.name)
        staging.rename(target)
    return target
