"""一次性脚本：给 pipeline 里每个 next 列表开头插入 "[JumpBack]Common_Reconnect"（已存在则跳过），
并给领取类节点（*_Claim / *_Chest）加上 max_hit，防止网络异常时无限重试。"""

import re
import sys
from pathlib import Path

PIPELINE = Path(__file__).resolve().parents[2] / "assets" / "resource" / "pipeline"
RECONNECT = '"[JumpBack]Common_Reconnect"'


def patch(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    out = []
    lines = text.splitlines(keepends=True)
    i = 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        m = re.match(r'^(\s*)"next": \[\s*$', line)
        if m and i + 1 < len(lines) and RECONNECT not in lines[i + 1]:
            indent = m.group(1) + "    "
            out.append(f"{indent}{RECONNECT},\n")
        i += 1
    text = "".join(out)
    # 领取类节点加 max_hit
    text = re.sub(
        r'(\n(\s*)"(Reward_\w*(?:Claim|Chest))": \{\n)(?!\s*"max_hit")',
        lambda mm: f'{mm.group(1)}{mm.group(2)}    "max_hit": 20,\n',
        text,
    )
    path.write_text(text, encoding="utf-8")
    print(f"patched {path.name}")


if __name__ == "__main__":
    for name in sys.argv[1:]:
        patch(PIPELINE / name)
