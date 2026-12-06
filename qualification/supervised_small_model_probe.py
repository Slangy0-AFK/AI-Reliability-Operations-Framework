#!/usr/bin/env python3
"""Supervise short disposable 135M-model probes on a shared Linux host."""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from ai_reliability.host_monitor import _read_kib
from ai_reliability.resource_supervisor import ResourceStop, ResourceSupervisor


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=("zeta", "rag", "deeptrace"), required=True)
    for name in ("recall-repository", "zeta-repository", "model-directory"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--rag-repository", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--decode-mode", choices=("cached", "replay-equivalent"), default="cached")
    parser.add_argument("--prompt-format", choices=("raw", "chat"), default="raw")
    parser.add_argument("--max-new-tokens", type=int, default=12)
    args = parser.parse_args()
    if args.kind == "rag" and args.rag_repository is None:
        parser.error("--rag-repository is required for the RAG probe")
    recall = args.recall_repository.resolve(strict=True)
    zeta = args.zeta_repository.resolve(strict=True)
    model = args.model_directory.resolve(strict=True)
    framework = Path(__file__).resolve().parent.parent
    command = ["prlimit", "--as=2300000000", "--", sys.executable]
    if args.kind == "zeta":
        command.extend((str(recall / "pretrained_zeta_pilot.py"), "--model-directory", str(model),
                        "--model-size", "135m"))
    elif args.kind == "deeptrace":
        command.extend((str(recall / "pretrained_deeptrace_pilot.py"), "--model-directory", str(model),
                        "--prompt-format", args.prompt_format, "--max-new-tokens", str(args.max_new_tokens)))
    else:
        command.extend((str(framework / "qualification/model_lexical_probe.py"),
                        "--rag-repository", str(args.rag_repository.resolve(strict=True)),
                        "--recall-repository", str(recall), "--zeta-repository", str(zeta),
                        "--model-directory", str(model), "--decode-mode", args.decode_mode))
    environment = {
        "PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", ""),
        "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1", "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "TOKENIZERS_PARALLELISM": "false",
        "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
        "PYTHONPATH": os.pathsep.join(map(str, (framework, recall, zeta))),
    }
    started = time.monotonic()
    report = {
        "command": command, "startup_available_bytes": _read_kib(Path("/proc/meminfo"), "MemAvailable"),
        "startup_minimum_bytes": 3 * 1024**3, "stop_available_bytes": 2 * 1024**3,
        "max_tree_rss_bytes": 1600 * 1024**2, "child_address_space_bytes": 2_300_000_000,
    }
    with args.output.open("x") as output:
        try:
            if report["startup_available_bytes"] < report["startup_minimum_bytes"]:
                raise ResourceStop("insufficient host memory for guarded pilot")
            with ResourceSupervisor(
                [os.getpid()], disk_limits={args.output.parent: 2 * 1024**3},
                min_available_memory_bytes=report["stop_available_bytes"],
                max_tree_rss_bytes=report["max_tree_rss_bytes"], interval_seconds=0.2,
            ) as supervisor:
                process = subprocess.Popen(command, env=environment, stdout=subprocess.PIPE,
                                           stderr=subprocess.PIPE, text=True)
                peak_rss = 0
                minimum_available = report["startup_available_bytes"]
                reason = None
                try:
                    while True:
                        sample = supervisor.latest_sample
                        if sample:
                            peak_rss = max(peak_rss, sample.tree_rss_bytes)
                            minimum_available = min(minimum_available, sample.host_available_memory_bytes)
                        supervisor.check()
                        if time.monotonic() - started > 180:
                            raise ResourceStop("pilot time limit exceeded")
                        try:
                            stdout, stderr = process.communicate(timeout=0.2)
                            break
                        except subprocess.TimeoutExpired:
                            continue
                except ResourceStop as error:
                    reason = str(error)
                finally:
                    if process.poll() is None:
                        process.terminate()
                        try:
                            stdout, stderr = process.communicate(timeout=20)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            stdout, stderr = process.communicate()
                report.update(execution_status="PASS" if process.returncode == 0 and reason is None else "FAIL",
                              reason=reason, returncode=process.returncode, stdout=stdout, stderr=stderr,
                              sampled_peak_tree_rss_bytes=peak_rss,
                              sampled_minimum_available_bytes=minimum_available)
        except ResourceStop as error:
            report.update(execution_status="BLOCKED", reason=str(error))
        except OSError as error:
            report.update(execution_status="FAIL", reason=f"{type(error).__name__}: {error}")
        finally:
            report["elapsed_seconds"] = time.monotonic() - started
            json.dump(report, output, indent=2)
            output.write("\n")
    print(json.dumps(report, indent=2))
    if report["execution_status"] != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
