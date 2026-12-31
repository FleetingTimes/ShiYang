"""打包后剔除确定用不到的依赖文件，缩小便携版体积。

只删除与本项目功能无关的二进制与翻译资源：
- OpenCV 的 VideoCapture/VideoWriter 专用 ffmpeg DLL（本项目只做静态模板匹配与图片编解码）
- Qt 自带的多语言 .qm 翻译文件（界面为中文，且不依赖 Qt 自带翻译）
"""
import sys
from pathlib import Path

UNNEEDED_DLLS = ("opencv_videoio_ffmpeg",)


def slim(dist_dir="dist/ShiYang", move_to=None) -> tuple[int, int]:
    """返回 (剔除文件数, 节省字节数)；move_to 非空时把文件移出而非删除。"""
    root = Path(dist_dir)
    if not root.is_dir():
        return 0, 0
    archive = Path(move_to) if move_to else None
    removed, freed = 0, 0
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        low = path.name.lower()
        drop = any(token in low for token in UNNEEDED_DLLS) or (
            low.endswith(".qm") and "translations" in [p.lower() for p in path.parts]
        )
        if drop:
            try:
                size = path.stat().st_size
                if archive is not None:
                    dest = archive / path.relative_to(root)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    path.replace(dest)
                else:
                    path.unlink()
                removed += 1
                freed += size
            except OSError:
                continue
    return removed, freed


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "dist/ShiYang"
    move_to = sys.argv[2] if len(sys.argv) > 2 else None
    n, total = slim(target, move_to)
    print(f"[slim] removed {n} files, saved {total / 1024 / 1024:.1f} MB")
