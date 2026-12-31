"""回归夹具：为依赖初始分组/脚本的历史用例预置基础数据。

产品首启为空态（0 分组 / 0 脚本），由 test_v216_features.py 单独覆盖；
其余历史用例只关心各自功能，这里在隔离目录里写入当前格式的基础 profiles.json。
"""
import json
from pathlib import Path

SEED_GROUPS = ["日常", "活动", "扩展", "归档"]
SEED_CHILDREN = {
    "日常": ["示例1", "示例2", "示例3", "示例4", "示例5"],
    "活动": [],
    "扩展": [],
    "归档": [],
}
SEED_PROFILE_NAMES = ["示例1", "示例2", "示例3", "示例4", "示例5"]


def seed_profiles_payload() -> dict:
    return {
        "nav": {
            "groups": list(SEED_GROUPS),
            "children": {k: list(v) for k, v in SEED_CHILDREN.items()},
            "expanded": {},
        },
        "profiles": {
            name: {"interval_ms": 200, "loop_enabled": False, "loop_count": 1, "rules": []}
            for name in SEED_PROFILE_NAMES
        },
    }


def write_seed_profiles(path: Path) -> None:
    """把基础 profiles.json 写到指定路径（APP_ROOT/profiles.json 或用户目录）"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(seed_profiles_payload(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
