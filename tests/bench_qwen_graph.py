"""Qwen 3.5 建图基准测试 — 空图谱 → FG300 生产。

逐个测试 3 个 FC 全通过的 Qwen 模型，每次清空图谱从零建图。
用法：python tests/bench_qwen_graph.py
"""

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent
SETTINGS_PATH = PROJECT_ROOT / "config" / "settings.yaml"
DB_DIR = PROJECT_ROOT / "data" / "db"
DB_FILE = DB_DIR / "ui_graph.db"
LOGS_DIR = PROJECT_ROOT / "data" / "logs"
RESULTS_DIR = PROJECT_ROOT / "data" / "bench_results"

MODELS = ["qwen3.5-27b", "qwen3.5-35b", "qwen3.5-122b"]
TASK = "到基地里的舰队生产里给我生产一个FG300多功能型"

# 从最终 summary banner 提取结果的正则
RE_RESULT = re.compile(r"Result:\s*(Success|Failed)")
RE_STEPS = re.compile(r"Steps:\s*(\d+)")
RE_TIME = re.compile(r"Time:\s*([\d.]+)s")
RE_TOKENS = re.compile(r"Tokens:\s*([\d,]+)")
RE_REASON = re.compile(r"Reason:\s*(.+)")


def switch_planner(model_card: str):
    """修改 settings.yaml 的 planner 字段。"""
    text = SETTINGS_PATH.read_text(encoding="utf-8")
    text = re.sub(
        r"(planner:\s*)(\S+)",
        rf"\g<1>{model_card}",
        text,
        count=1,
    )
    SETTINGS_PATH.write_text(text, encoding="utf-8")
    print(f"  planner → {model_card}")


def clear_graph():
    """删除 ui_graph.db 及其 WAL 文件，确保空图谱。"""
    for suffix in ["", "-shm", "-wal"]:
        p = Path(str(DB_FILE) + suffix)
        if p.exists():
            p.unlink()
    print("  graph db cleared")


def clear_recall():
    """清空 recall.jsonl。"""
    recall = LOGS_DIR / "recall.jsonl"
    if recall.exists():
        recall.write_text("", encoding="utf-8")
    print("  recall log cleared")


def run_task(model_card: str) -> dict:
    """运行一次建图任务，返回解析后的结果。"""
    log_file = RESULTS_DIR / f"{model_card}.log"

    print(f"\n{'=' * 60}")
    print(f"  Testing: {model_card}")
    print(f"{'=' * 60}")

    # 准备环境
    switch_planner(model_card)
    clear_graph()
    clear_recall()

    print(f"  Running task: {TASK}")
    print(f"  Log: {log_file}")
    print()

    start = time.time()
    proc = subprocess.run(
        [sys.executable, "main.py", TASK],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        timeout=600,  # 10 分钟超时
        encoding="utf-8",
        errors="replace",
    )
    elapsed = time.time() - start

    output = proc.stdout + "\n" + proc.stderr
    log_file.write_text(output, encoding="utf-8")

    # 实时打印（截取最后 50 行作为预览）
    lines = output.strip().split("\n")
    preview = lines[-50:] if len(lines) > 50 else lines
    for line in preview:
        print(f"    {line}")

    # 解析结果
    result = {
        "model": model_card,
        "success": False,
        "steps": 0,
        "time": elapsed,
        "tokens": 0,
        "reason": "",
        "wall_time": elapsed,
    }

    m = RE_RESULT.search(output)
    if m:
        result["success"] = m.group(1) == "Success"

    m = RE_STEPS.search(output)
    if m:
        result["steps"] = int(m.group(1))

    m = RE_TIME.search(output)
    if m:
        result["time"] = float(m.group(1))

    m = RE_TOKENS.search(output)
    if m:
        result["tokens"] = int(m.group(1).replace(",", ""))

    m = RE_REASON.search(output)
    if m:
        result["reason"] = m.group(1).strip()

    return result


def print_comparison(results: list):
    """打印横向对比表。"""
    print(f"\n{'=' * 70}")
    print(f"  Qwen 3.5 建图基准测试结果")
    print(f"{'=' * 70}")
    print(f"  任务: {TASK}")
    print()
    print(f"  {'模型':<22} {'结果':<8} {'步数':>4} {'耗时':>8} {'Tokens':>10} {'Wall':>8}")
    print(f"  {'-'*22} {'-'*8} {'-'*4} {'-'*8} {'-'*10} {'-'*8}")

    for r in results:
        status = "✅ 完成" if r["success"] else "❌ 失败"
        print(
            f"  {r['model']:<22} {status:<8} {r['steps']:>4} "
            f"{r['time']:>7.1f}s {r['tokens']:>10,} {r['wall_time']:>7.1f}s"
        )
        if r["reason"]:
            print(f"    └─ {r['reason'][:60]}")

    print(f"{'=' * 70}")


def main():
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    # 备份当前 settings
    settings_backup = SETTINGS_PATH.read_text(encoding="utf-8")

    results = []
    try:
        for model in MODELS:
            try:
                r = run_task(model)
                results.append(r)
            except subprocess.TimeoutExpired:
                print(f"  TIMEOUT: {model} exceeded 10 minutes")
                results.append({
                    "model": model, "success": False, "steps": 0,
                    "time": 600, "tokens": 0, "reason": "timeout",
                    "wall_time": 600,
                })
            except Exception as e:
                print(f"  ERROR: {model} — {e}")
                results.append({
                    "model": model, "success": False, "steps": 0,
                    "time": 0, "tokens": 0, "reason": str(e)[:80],
                    "wall_time": 0,
                })
    finally:
        # 恢复 settings
        SETTINGS_PATH.write_text(settings_backup, encoding="utf-8")
        print("\n  settings.yaml restored to original")

    print_comparison(results)

    # 保存对比结果
    summary_path = RESULTS_DIR / "summary.txt"
    import io
    buf = io.StringIO()
    old_stdout = sys.stdout
    sys.stdout = buf
    print_comparison(results)
    sys.stdout = old_stdout
    summary_path.write_text(buf.getvalue(), encoding="utf-8")
    print(f"  Summary saved to {summary_path}")


if __name__ == "__main__":
    main()
