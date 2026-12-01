"""Run the pre-registered implementation gate.

Quick smoke run (never writes the decision doc):

    python experiments/run_implementation_gate.py --quick

Official run: see docs/implementation-gate-protocol.md for the exact command.
Output is ASCII-only so it is safe on a Windows cp1252 console.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from decision_lab.gate import (  # noqa: E402
    MODEL_VERSION,
    POLICY_VERSION,
    GateConfig,
    gate_config_v2,
    quick_gate_config,
    quick_gate_config_v2,
    render_gate_markdown,
    run_gate,
)

PROTOCOL_PATH = ROOT / "docs" / "implementation-gate-protocol.md"
RESULT_PATH = ROOT / "docs" / "implementation-gate-result.md"
PROTOCOL_V2_PATH = ROOT / "docs" / "implementation-gate-protocol-v2.md"
RESULT_V2_PATH = ROOT / "docs" / "implementation-gate-result-v2.md"


def protocol_path_for(protocol: str) -> Path:
    """Resolved at call time so tests can redirect the module-level paths."""
    return PROTOCOL_V2_PATH if protocol == "v2" else PROTOCOL_PATH


def result_path_for(protocol: str) -> Path:
    """Resolved at call time so tests can redirect the module-level paths."""
    return RESULT_V2_PATH if protocol == "v2" else RESULT_PATH
CONFIG_FLAGS = (
    "portfolio_sizes",
    "portfolios_per_size",
    "realizations",
    "sensitivity_realizations",
    "sensitivity_shocks",
    "seed",
    "calibration_seed",
    "calibration_realizations",
    "risk_quantile_grid",
    "penalty_rate_grid",
    "bootstrap_resamples",
)


def _shown(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def official_config(protocol: str) -> GateConfig:
    return gate_config_v2() if protocol == "v2" else GateConfig()


def git_commit() -> str | None:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def git_worktree_dirty() -> bool | None:
    try:
        status = subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL
        )
        return bool(status.strip())
    except (OSError, subprocess.CalledProcessError):
        return None


def _normalized_bytes(path: Path) -> bytes:
    """File bytes with CRLF/CR normalised to LF, so checkouts hash identically."""
    return path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def source_fingerprint() -> str:
    """SHA-256 over src/ and experiments/ Python files, line endings normalised to LF."""
    digest = hashlib.sha256()
    source_paths = sorted((ROOT / "src").rglob("*.py")) + sorted(
        (ROOT / "experiments").rglob("*.py")
    )
    for path in source_paths:
        digest.update(path.relative_to(ROOT).as_posix().encode("utf-8"))
        digest.update(_normalized_bytes(path))
    return digest.hexdigest()


def file_sha256(path: Path) -> str | None:
    """SHA-256 of a text file with line endings normalised to LF (None if missing)."""
    if not path.exists():
        return None
    return hashlib.sha256(_normalized_bytes(path)).hexdigest()


RUN_HISTORY_HEADING = "## Run history"


def compose_decision_doc(markdown: str, history_entry: str, previous: str | None) -> str:
    """New decision doc that keeps the audit trail of the previous one.

    The protocol requires earlier runs to stay listed under "Run history", so the
    previous doc's history bullets are carried forward (oldest first, then
    ``history_entry``), and any hand-written sections after the history (for
    example "Analyst notes") are kept at the end, unchanged.
    """
    bullets: list[str] = []
    trailing = ""
    if previous:
        text = previous.replace("\r\n", "\n")
        marker = f"\n{RUN_HISTORY_HEADING}\n"
        if marker in text:
            tail = text.split(marker, 1)[1]
            next_section = tail.find("\n## ")
            history_block = tail if next_section == -1 else tail[:next_section]
            trailing = "" if next_section == -1 else tail[next_section + 1 :].strip("\n")
            bullets = [line for line in history_block.strip("\n").splitlines() if line.strip()]
    lines = [markdown.rstrip("\n"), "", RUN_HISTORY_HEADING, "", *bullets, history_entry]
    if trailing:
        lines += ["", trailing]
    return "\n".join(lines) + "\n"


def build_config(args: argparse.Namespace) -> GateConfig:
    if args.protocol == "v2":
        # v2 is fixed by its protocol; custom configuration flags are rejected in parse_args.
        return quick_gate_config_v2() if args.quick else gate_config_v2()
    if args.quick:
        return quick_gate_config()
    defaults = GateConfig()
    return GateConfig(
        portfolio_sizes=tuple(args.portfolio_sizes or defaults.portfolio_sizes),
        portfolios_per_size=args.portfolios_per_size or defaults.portfolios_per_size,
        realizations=args.realizations or defaults.realizations,
        sensitivity_realizations=(
            args.sensitivity_realizations
            if args.sensitivity_realizations is not None
            else defaults.sensitivity_realizations
        ),
        sensitivity_shocks=tuple(
            args.sensitivity_shocks if args.sensitivity_shocks is not None else defaults.sensitivity_shocks
        ),
        seed=args.seed if args.seed is not None else defaults.seed,
        calibration_seed=(
            args.calibration_seed if args.calibration_seed is not None else defaults.calibration_seed
        ),
        calibration_realizations=args.calibration_realizations or defaults.calibration_realizations,
        risk_quantile_grid=tuple(args.risk_quantile_grid or defaults.risk_quantile_grid),
        penalty_rate_grid=tuple(args.penalty_rate_grid or defaults.penalty_rate_grid),
        bootstrap_resamples=args.bootstrap_resamples or defaults.bootstrap_resamples,
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the MSME decision-lab implementation gate.")
    parser.add_argument("--portfolio-sizes", type=int, nargs="+")
    parser.add_argument("--portfolios-per-size", type=int)
    parser.add_argument("--realizations", type=int)
    parser.add_argument("--sensitivity-realizations", type=int)
    parser.add_argument("--sensitivity-shocks", type=int, nargs="*")
    parser.add_argument("--seed", type=int)
    parser.add_argument("--calibration-seed", type=int)
    parser.add_argument("--calibration-realizations", type=int)
    parser.add_argument("--risk-quantile-grid", type=float, nargs="+")
    parser.add_argument("--penalty-rate-grid", type=float, nargs="+")
    parser.add_argument("--bootstrap-resamples", type=int)
    parser.add_argument(
        "--protocol",
        choices=("v1", "v2"),
        default="v1",
        help="gate protocol: v1 (docs/implementation-gate-protocol.md) or v2 (cost-bounded, "
        "docs/implementation-gate-protocol-v2.md); v2 accepts no configuration flags",
    )
    parser.add_argument("--quick", action="store_true", help="tiny smoke configuration; never writes the decision doc")
    parser.add_argument("--out-dir", type=Path, default=ROOT / "reports" / "implementation-gate")
    parser.add_argument("--write-decision-doc", action="store_true")
    parser.add_argument(
        "--force",
        action="store_true",
        help="allow --write-decision-doc with a configuration other than the protocol's official one",
    )
    args = parser.parse_args(argv)
    if args.quick and args.write_decision_doc:
        parser.error("--quick never writes the decision doc; drop --write-decision-doc")
    if args.protocol == "v2":
        given = [flag for flag in CONFIG_FLAGS if getattr(args, flag) is not None]
        if given:
            parser.error(
                "--protocol v2 is fixed by docs/implementation-gate-protocol-v2.md; drop "
                + ", ".join("--" + flag.replace("_", "-") for flag in given)
            )
        if args.force:
            parser.error("--force is not allowed with --protocol v2")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    protocol_path = protocol_path_for(args.protocol)
    result_path = result_path_for(args.protocol)
    if args.write_decision_doc and not protocol_path.exists():
        print(
            f"ERROR: {_shown(protocol_path)} does not exist. The protocol must be "
            "written to disk before an official gate run (--write-decision-doc). Aborting."
        )
        return 2

    config = build_config(args)
    official = official_config(args.protocol)
    if args.write_decision_doc and config != official and not args.force:
        print(
            "ERROR: --write-decision-doc requires the official protocol configuration "
            f"(see {_shown(protocol_path)}). This configuration differs; "
            "pass --force to overwrite the decision doc anyway. Aborting."
        )
        return 2
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    mode = "quick" if args.quick else "custom"
    if not args.quick and config == official:
        mode = "official"
    prefix = "gate-v2" if args.protocol == "v2" else "gate"
    experiment_id = f"{prefix}-{mode}-seed-{config.seed}-{timestamp}"
    metadata = {
        "experiment_id": experiment_id,
        "mode": mode,
        "started_utc": timestamp,
        "commit_sha": git_commit(),
        "working_tree_dirty": git_worktree_dirty(),
        "source_sha256": source_fingerprint(),
        "protocol_version": args.protocol,
        "protocol_sha256": file_sha256(protocol_path),
        "policy_version": POLICY_VERSION,
        "model_version": MODEL_VERSION,
        "command": " ".join(["python", "experiments/run_implementation_gate.py", *(argv if argv is not None else sys.argv[1:])]),
    }
    print(f"Implementation gate: {experiment_id}")
    print(f"Config: {json.dumps(config.to_dict())}")
    started = time.perf_counter()
    pair_rows: list[dict] = []
    result = run_gate(config, metadata=metadata, progress=lambda m: print(m, flush=True), pair_rows=pair_rows)
    total = time.perf_counter() - started

    out_dir = args.out_dir / experiment_id
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "summary.json").write_text(
        json.dumps(result.model_dump(mode="json"), indent=2), encoding="utf-8"
    )
    markdown = render_gate_markdown(result)
    (out_dir / "report.md").write_text(markdown, encoding="utf-8")
    if pair_rows:
        with (out_dir / "pairs.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(pair_rows[0].keys()))
            writer.writeheader()
            writer.writerows(pair_rows)

    print("Elapsed seconds per phase:")
    for phase, seconds in result.elapsed_seconds.items():
        print(f"  {phase:12s} {seconds:8.1f}")
    print(f"Decision: {result.decision.decision}")
    for failure in result.decision.failures:
        print(f"  - {failure}")
    print(f"Ablation (optimizer_finance_only): {result.ablation.decision}")
    print(f"Outputs: {out_dir}")

    if args.write_decision_doc:
        previous = result_path.read_text(encoding="utf-8") if result_path.exists() else None
        entry = (
            f"- {timestamp}: `{metadata['command']}` -> {result.decision.decision} "
            f"(runtime {total:.0f} s, protocol SHA-256 `{metadata['protocol_sha256']}`, "
            f"source SHA-256 `{metadata['source_sha256']}`)."
        )
        result_path.write_text(compose_decision_doc(markdown, entry, previous), encoding="utf-8", newline="\n")
        try:
            shown = result_path.relative_to(ROOT).as_posix()
        except ValueError:
            shown = str(result_path)
        print(f"Decision doc written: {shown}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
