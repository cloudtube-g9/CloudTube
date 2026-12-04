"""Worker 進入點：在 /opt/cloudtube 執行 `python -m worker`（contracts.md 第 7 節）。

worker/ 內的模組彼此用平的名稱 import（例如 `import common`），
所以先把 worker/ 加進 sys.path，再交給 worker_main.main()。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from worker_main import main  # noqa: E402

main()
