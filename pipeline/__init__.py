"""Personal Vlog 标准化可复用剪辑与遥测 HUD 引擎。

严格遵循工作区红线：
1. 原始素材目录（00_raw / raw_dir）绝对只读，扫描自动跳过 .lrv 与隐藏文件。
2. 彻底禁用后期数字 ND 运动模糊（严禁 tmix / 径向模糊）与无缓动阶跃突加速，默认全片 1.0x 原速。
3. 导出版本递增命名（-v1/-v2），绝不覆盖历史版本。
4. HUD 叠加前必须通过 >= 2 个视觉物理事件点完成时间同步核验，且先调色后叠 HUD。
"""

from __future__ import annotations

__version__ = "1.0.0"

__all__ = ["__version__"]
