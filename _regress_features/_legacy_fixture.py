"""回归夹具：为依赖旧版首启默认脚本/分组的旧用例预置同样的初始数据。

产品自 2.0.16 起首启为空态（0 分组 / 0 脚本），由 test_v216_features.py 单独覆盖；
其余历史用例只关心各自功能，这里在隔离目录里写入旧版随包 profiles.json 等价内容。
"""
import json
from pathlib import Path

LEGACY_GROUPS = ["日常", "活动", "扩展", "归档"]
LEGACY_CHILDREN = {
    "日常": ["示例1", "示例2", "示例3", "示例4", "示例5"],
    "活动": [],
    "扩展": [],
    "归档": [],
}
LEGACY_PROFILE_NAMES = ["示例1", "示例2", "示例3", "示例4", "示例5"]


def legacy_profiles_payload() -> dict:
    return {
        "nav": {
            "groups": list(LEGACY_GROUPS),
            "children": {k: list(v) for k, v in LEGACY_CHILDREN.items()},
            "expanded": {},
            "daily": list(LEGACY_CHILDREN["日常"]),
            "top": ["活动", "扩展", "归档"],
            "daily_expanded": False,
        },
        "profiles": {
            name: {"interval_ms": 200, "loop_enabled": False, "loop_count": 1, "rules": []}
            for name in LEGACY_PROFILE_NAMES
        },
    }


def write_legacy_profiles(path: Path) -> None:
    """把旧版默认 profiles.json 写到指定路径（APP_ROOT/profiles.json 或用户目录）"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(legacy_profiles_payload(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
