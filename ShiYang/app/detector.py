import cv2
import numpy as np


def load_template(path) -> np.ndarray:
    # 用 fromfile + imdecode 而非 imread，避免 Windows 中文目录读取失败
    data = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None
    if img is None:
        raise FileNotFoundError(f"模板图无法读取（仅支持常见图片格式）: {path}")
    return img


def find_template(screen: np.ndarray, template: np.ndarray, threshold: float = 0.85):
    """归一化互相关模板匹配，命中返回 (score, x, y, w, h)，否则返回 None"""
    if screen.shape[0] < template.shape[0] or screen.shape[1] < template.shape[1]:
        return None
    result = cv2.matchTemplate(screen, template, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(result)
    if max_val < threshold:
        return None
    h, w = template.shape[:2]
    return float(max_val), int(max_loc[0]), int(max_loc[1]), w, h


def match_any_template(
    screen: np.ndarray,
    templates: list[np.ndarray],
    threshold: float = 0.85,
    thresholds: list[float] | None = None,
):
    """多条识别图满足任意一张即算命中，返回相似度最高的命中 (score, x, y, w, h, 模板序号)

    thresholds 与 templates 一一对应，用于给每张图单独设阈值；缺省或对应项为空时回退到 threshold。
    """
    best = None
    for idx, template in enumerate(templates):
        thr = threshold
        if thresholds is not None and idx < len(thresholds) and thresholds[idx] is not None:
            thr = float(thresholds[idx])
        hit = find_template(screen, template, thr)
        if hit and (best is None or hit[0] > best[0]):
            best = (*hit, idx)
    return best
