"""#63の比較専用入口。実験用の読み取り専用コードの写しから起動する。"""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from unfold import pipeline  # noqa: E402
from unfold import detect, hidden, unclear, reconcile, render, unfold, view  # noqa: E402,F401


def main():
    request = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    started, cpu = time.perf_counter(), time.process_time()
    reports = []
    for item in request["items"]:
        before = time.perf_counter()
        result = pipeline.run(item)
        result.pop("parts", None)
        result.pop("dropped", None)
        reports.append({"elapsed_s": time.perf_counter() - before, "result": result})
    response = {
        "reports": reports,
        "worker_s": time.perf_counter() - started,
        "cpu_s": time.process_time() - cpu,
    }
    sys.stdout.buffer.write(json.dumps(response, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    main()
