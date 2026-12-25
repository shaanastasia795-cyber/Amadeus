"""Ground conversations in the local Summer Wind scene, independently of webcam input."""

from math import atan2, cos, hypot, pi, radians, sin, tan


_ROOM = (
    "你所在的虚拟 Lab 是秋叶原的未来道具研究所。你站在前厅过道，能转身，不能走动或操作物品。"
    "南墙是入口和厨房，灶上有铝壶。西侧有橄榄绿沙发、挂钟、写着时间跳跃机的白板和冰箱，"
    "茶几上有香蕉、怀表和沙漏。东窗旁有蓝白落地扇、纱帘和玻璃风铃，窗外有牵牛花，"
    "同侧电脑桌上有 IBN 5100 和笔记本电脑。向北穿过棉帘是实验区，吊灯下的实验台上有"
    "显像管显示器、世界线变动率计、电话微波炉和示波器。"
    "只在相关时自然提及。勿据此推断来电者的真实环境或时间。"
)
_LIGHT = {"day": "午后", "amber": "夕照", "night": "深夜"}
_SHOTS = {"home": "实验台", "window": "窗边", "lounge": "沙发", "kitchen": "厨房"}
_DIRECTIONS = ("北", "东北", "东", "东南", "南", "西南", "西", "西北")

# Landmark centres in V3 Blender metres. +Y points to the workbench. The actor's
# anchor matches web/lab/camera.js. Only these local names can enter a prompt.
_ACTOR = (.28, 3.10, 1.05)
_POINTS = {
    "你自己": _ACTOR,
    "入户门": (-1.47, .09, 1.10), "水槽": (-.13, .43, .81), "炉灶和铝壶": (.92, .41, 1.10),
    "沙发": (-2.06, 2.22, .63), "茶几和香蕉": (-.96, 2.14, .48), "熊猫靠枕": (-1.70, 1.09, .23),
    "白板": (-2.41, 2.89, 1.63), "挂钟": (-2.39, 2.21, 2.23), "冰箱": (-1.80, 3.77, .83),
    "落地扇": (1.86, 1.39, .75), "东窗": (2.48, 1.43, 1.57), "风铃": (2.29, 1.91, 2.02),
    "IBN 5100": (2.05, 3.09, .91), "笔记本电脑": (2.10, 3.81, .94),
    "西侧棉帘": (-1.95, 4.49, 1.24), "东侧棉帘": (1.95, 4.49, 1.24),
    "实验台": (0, 5.82, .74), "吊灯": (.04, 6.10, 2.02), "百叶窗": (-.08, 7.19, 1.78),
    "世界线变动率计": (-1.29, 6.17, .85), "显像管显示器": (-.68, 6.13, 1.01),
    "电话微波炉": (.47, 6.10, 1.04), "示波器": (1.30, 6.14, .89),
}
_LIMITS = {"x": (-2.48, 2.48), "y": (.08, 7.34), "h": (1, 1.6),
           "yaw": (-pi, pi), "pitch": (-1.33, 1.19), "fov": (34, 118), "aspect": (.05, 20)}


def _in_frame(x, y, h, yaw, pitch, fov, aspect):
    """Project landmarks with the YXZ lens used by camera.js, at message time only."""
    c, s, up, forward = cos(yaw), sin(yaw), sin(pitch), cos(pitch)
    scale = tan(radians(fov) / 2)
    ax, ay, _ = _ACTOR
    candidates = {"左侧": [], "中央": [], "右侧": []}
    for name, (px, py, ph) in _POINTS.items():
        dx, dy, dz = px - x, py - y, ph - h
        distance = -s * dx + c * dy
        depth = forward * distance + up * dz
        if depth <= .026:
            continue
        u = (c * dx + s * dy) / (depth * scale * aspect)
        v = (forward * dz - up * distance) / (depth * scale)
        if abs(u) > 1 or abs(v) > 1:
            continue
        # The curtains flank the passage. The avatar can also hide distant props.
        if (y - 4.49) * (py - 4.49) < 0 and abs(x + dx * (4.49 - y) / dy) > 1.61:
            continue
        t = ((ax - x) * dx + (ay - y) * dy) / max(dx * dx + dy * dy, 1e-8)
        if 0 < t < .99 and h + dz * t < 1.62 and hypot(x + t * dx - ax, y + t * dy - ay) < .18:
            continue
        side = "左侧" if u < -.16 else "右侧" if u > .16 else "中央"
        candidates[side].append((hypot(u, v) + .08 * depth, name))
    return "，".join(side + "有" + "、".join(name for _, name in sorted(items)[:3])
                    for side, items in candidates.items() if items)


def _view(x, y, h, yaw, pitch, fov, aspect):
    ax, ay, _ = _ACTOR
    position = _DIRECTIONS[round(atan2(x - ax, y - ay) * 4 / pi)]
    towards = _DIRECTIONS[round(-yaw * 4 / pi)]
    tilt = "，仰视" if pitch > .45 else "，俯视" if pitch < -.45 else ""
    frame = _in_frame(x, y, h, yaw, pitch, fov, aspect)
    detail = f"估计画面{frame}，可能有遮挡。" if frame else "没有定位到画面内的具体物件。"
    return (f"镜头在你{position}方约{hypot(x - ax, y - ay):.1f}米处，朝{towards}{tilt}。"
            f"你面向镜头。{detail}")


def lab_prompt(payload=None) -> str:
    """Use a fixed room description even when WebGL or view metadata is unavailable."""
    if not isinstance(payload, dict) or payload.get("mode") not in ("lab", "call"):
        return _ROOM
    light = payload.get("light")
    if not isinstance(light, str) or light not in _LIGHT:
        return _ROOM
    info = f"{_ROOM}\n当前 Lab 光照为{_LIGHT[light]}。"
    if payload.get("moving") is True:
        return info + "正在切换视角。"
    if payload["mode"] == "call":
        return info + "通话近景，你身后是实验区，左手边是窗户一侧，右手边是沙发一侧。"
    if not all(type(payload.get(key)) in (int, float) and low <= payload[key] <= high
               for key, (low, high) in _LIMITS.items()):
        return info
    shot = payload.get("shot")
    label = _SHOTS[shot] + "机位" if isinstance(shot, str) and shot in _SHOTS else "自由视角"
    return info + f"Lab 漫游，{label}。" + _view(**{k: payload[k] for k in _LIMITS})
