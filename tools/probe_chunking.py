"""#63の小分け実行を比較する実験。製品のCLIや読み係は変更しない。"""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENDS = frozenset("。．！？!?")
LINES = frozenset(chr(n) for n in (10, 13, 11, 12, 28, 29, 30, 133, 8232, 8233))


def split_chunks(text, max_chars=4096, max_sentences=3):
    """空白も保持する位置つきの片。途中で切った文もその片では一文と数える。"""
    if not isinstance(text, str):
        raise TypeError("text must be str")
    if type(max_chars) is not int or max_chars < 1:
        raise ValueError("max_chars must be a positive integer")
    if type(max_sentences) is not int or not 1 <= max_sentences <= 3:
        raise ValueError("max_sentences must be 1..3")
    chunks, start, completed, pending = [], 0, 0, False
    for index, char in enumerate(text):
        if char in ENDS:
            completed += 1
            pending = False
        elif char in LINES:
            completed += int(pending)
            pending = False
        elif not char.isspace():
            pending = True
        end = index + 1
        if completed == max_sentences or end - start == max_chars:
            chunks.append({
                "start": start, "end": end, "text": text[start:end],
                "sentences": completed + int(pending),
            })
            start, completed, pending = end, 0, False
    if start < len(text):
        chunks.append({
            "start": start, "end": len(text), "text": text[start:],
            "sentences": completed + int(pending),
        })
    return chunks


def observations(results, vocabulary, breakdown):
    """観察だけを量で比較する。位置や意味の同等性を証明するものではない。"""
    totals = {}
    for result in results:
        for note in result.get("notes", []):
            name = note["type"]
            if vocabulary.get(name) != "観察" or name in breakdown:
                continue
            acc = totals.setdefault(name, {"count": 0, "chars": 0})
            acc["count"] += 1
            acc["chars"] += note.get("chars", len(note["text"]))
        for name, folded in result.get("notes_overflow_types", {}).items():
            if vocabulary.get(name) == "観察" and name not in breakdown:
                acc = totals.setdefault(name, {"count": 0, "chars": 0})
                acc["count"] += folded["count"]
                acc["chars"] += folded["chars"]
    return totals


def _item(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return {
        "source": str(path), "copy": str(path), "bytes": path.stat().st_size,
        "kind": "不明", "notes": [],
    }


def experiment(max_chars=4096, rounds=2, budget_seconds=45, max_launches=96):
    """小さな作り物を同じ檻で比較する。生の実行記録はwork/だけに保存。"""
    sys.path.insert(0, str(ROOT))
    from unfold import pipeline, sandbox, worker

    work = ROOT / "work"
    work.mkdir(exist_ok=True)
    run = work / ("chunk-probe-" + uuid.uuid4().hex)
    data, runtime = run / "data", run / "runtime"
    data.mkdir(parents=True)
    code = runtime / "unfold"
    code.mkdir(parents=True)
    for source in (ROOT / "unfold").glob("*.py"):
        shutil.copyfile(source, code / source.name)
    shutil.copyfile(ROOT / "tools" / "chunk_probe_worker.py", code / "worker.py")
    source_commit = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    report = {
        "source_commit": source_commit, "platform": sys.platform,
        "tool_sha256": {
            name: hashlib.sha256((ROOT / "tools" / name).read_bytes()).hexdigest()
            for name in ("probe_chunking.py", "chunk_probe_worker.py")
            if (ROOT / "tools" / name).is_file()
        },
        "cpu_load_conditions": "not controlled or measured",
        "permissions": "existing AppContainer: source RX; run data M; no network capability",
        "max_chars": max_chars, "max_sentences": 3, "rounds": rounds,
        "budget_seconds": budget_seconds, "max_launches": max_launches,
        "power_throttling_opt_out": False, "rows": [],
        "scope": "synthetic UTF-8 only; raw roundtrip is not pipeline equivalence",
    }
    samples = {
        "ordinary.txt": "朝の文です。短い文です。次の文です。\n" * 6,
        "long-line.txt": "x" * 65536,
        "short-lines.md": "[a]: b\n" * 36,
        "boundary.md": "前置き。<!--" + "x" * (max_chars + 20) + "-->\n本文。\n",
    }
    started, original_here, launches = time.perf_counter(), sandbox._HERE, 0
    box = None
    try:
        sandbox._HERE = code
        setup = time.perf_counter()
        box, label = sandbox.open_box(data)
        report["sandbox"], report["setup_s"] = label, time.perf_counter() - setup
        if box is None:
            report["status"] = "not_run_sandbox_unavailable"
        else:
            for filename, text in samples.items():
                splitting = time.perf_counter()
                chunks = split_chunks(text, max_chars=max_chars)
                split_s = time.perf_counter() - splitting
                assert "".join(c["text"] for c in chunks) == text
                assert all(c["end"] - c["start"] <= max_chars for c in chunks)
                baseline = {}
                for repeat in range(rounds):
                    modes = ["whole", "same-process", "fresh-process"]
                    if repeat % 2:
                        modes.reverse()
                    for mode in modes:
                        # render/view create exclusively; each measurement needs fresh outputs.
                        folder = data / filename / str(repeat) / mode
                        whole = _item(folder / filename, text)
                        pieces = [
                            _item(folder / f"part-{i:05d}{Path(filename).suffix}", c["text"])
                            for i, c in enumerate(chunks)
                        ]
                        groups = [[whole]] if mode == "whole" else (
                            [pieces] if mode == "same-process" else [[p] for p in pieces]
                        )
                        row = {
                            "case": filename, "round": repeat + 1, "mode": mode,
                            "chars": len(text), "chunks": len(chunks),
                            "raw_roundtrip": True, "split_s": split_s,
                            "planned_launches": len(groups), "launches": 0,
                            "status": "complete", "worker_s": 0.0,
                            "cpu_s": 0.0, "max_worker_s": 0.0, "max_piece_s": 0.0,
                        }
                        results, before = [], time.perf_counter()
                        for group in groups:
                            remaining = budget_seconds - (time.perf_counter() - started)
                            if remaining <= .1 or launches >= max_launches:
                                row["status"] = "budget_stopped"
                                break
                            try:
                                launches += 1
                                row["launches"] += 1
                                returncode, stdout = box.run_worker(
                                    json.dumps({"items": group}, ensure_ascii=False),
                                    min(10, remaining),
                                )
                                if returncode:
                                    raise RuntimeError(f"worker exit {returncode}")
                                answer = json.loads(stdout)
                                if len(answer["reports"]) != len(group):
                                    raise RuntimeError("wrong report count")
                                for item, observed in zip(group, answer["reports"]):
                                    result = worker._accept(item, observed["result"])
                                    if any(n["type"] == "未完" for n in result["notes"]):
                                        raise RuntimeError("worker result rejected")
                                    results.append(result)
                                    row["max_piece_s"] = max(row["max_piece_s"], observed["elapsed_s"])
                                row["worker_s"] += answer["worker_s"]
                                row["cpu_s"] += answer["cpu_s"]
                                row["max_worker_s"] = max(row["max_worker_s"], answer["worker_s"])
                            except (OSError, ValueError, KeyError, RuntimeError,
                                    subprocess.TimeoutExpired) as error:
                                row["status"] = type(error).__name__
                                row["error"] = str(error)
                                break
                        row["wall_s"] = time.perf_counter() - before
                        row["outside_worker_s"] = row["wall_s"] - row["worker_s"]
                        row["including_split_s"] = row["wall_s"] + (split_s if mode != "whole" else 0)
                        row["observations"] = observations(
                            results, pipeline.NOTE_TYPES, pipeline.BREAKDOWN_TYPES
                        )
                        report["rows"].append(row)
                        if row["status"] == "complete" and mode == "whole":
                            baseline[repeat] = row["observations"]
                for row in report["rows"]:
                    if row["case"] == filename and row["status"] == "complete":
                        reference = baseline.get(row["round"] - 1)
                        row["observation_totals_match"] = (
                            None if reference is None else row["observations"] == reference
                        )
            report["status"] = "complete" if all(
                r["status"] == "complete" for r in report["rows"]
            ) else "partial"
    finally:
        if box is not None:
            box.close()
        sandbox._HERE = original_here
    report["total_s"] = time.perf_counter() - started
    report["launches"] = launches
    path = run / "result.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return path, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-chars", type=int, default=4096)
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--budget-seconds", type=float, default=45)
    parser.add_argument("--max-launches", type=int, default=96)
    args = parser.parse_args()
    if not (1 <= args.max_chars <= 65536 and 1 <= args.rounds <= 3
            and 1 <= args.budget_seconds <= 120 and 1 <= args.max_launches <= 300):
        parser.error("parameters exceed experiment limits")
    path, report = experiment(**vars(args))
    print(json.dumps({"result": str(path), **report}, ensure_ascii=False))


if __name__ == "__main__":
    main()
