"""Host entry point. Ubuntu's Python 3.10+ is sufficient; no pip install required."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qq_pilot.guardian import main

if __name__ == '__main__':
    try:
        main()
    except Exception:
        print('守护操作未完成；请检查固定容器配置和暂停记录。未输出私有内容。')
        raise SystemExit(1)
