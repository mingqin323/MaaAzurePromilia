"""开发用：只把 assets/resource、interface.json、agent 同步到 install/。

MFA 运行时会占用 install/runtimes 下的 DLL，完整的 tools/install.py 会失败；
改了 pipeline / 图片 / agent 后跑这个即可，MFA 里重新加载资源就能生效。
"""

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INSTALL = ROOT / "install"


def main() -> None:
    if not INSTALL.exists():
        raise SystemExit("install/ 不存在，请先运行 tools/install.py")
    # 先删掉旧的 pipeline / image，避免已删除的文件残留
    for sub in ("pipeline", "image"):
        shutil.rmtree(INSTALL / "resource" / sub, ignore_errors=True)
    shutil.copytree(ROOT / "assets" / "resource", INSTALL / "resource", dirs_exist_ok=True)
    shutil.copy2(ROOT / "assets" / "interface.json", INSTALL / "interface.json")
    shutil.copytree(ROOT / "agent", INSTALL / "agent", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__"))
    print(f"synced -> {INSTALL}")


if __name__ == "__main__":
    main()
