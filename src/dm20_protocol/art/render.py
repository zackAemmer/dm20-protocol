"""Runs pxl (crsolver/claude-pxl) on the server through ``driver.mjs``.

pxl is a Node program with no dependencies. It is looked for in ``DM20_PXL_DIR``, then
``/opt/dm20/pxl`` (where ``deploy/install.sh`` puts it), then the workspace locations
the pixel-art guide uses. Art code is JavaScript, so the driver runs under Node's
permission model: it can read pxl and the job folder, write only the job folder, and
start no processes. A drawing that loops forever is stopped after ``TIMEOUT_SECONDS``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Optional

PXL_PIN = "21fee41"
TIMEOUT_SECONDS = 20
DRIVER = Path(__file__).with_name("driver.mjs")
_PXL_CANDIDATES = ("/opt/dm20/pxl", "~/claude-pxl", "/home/claude/claude-pxl")
_NODE_CANDIDATES = ("/opt/dm20/node/bin/node",)


class PxlUnavailable(RuntimeError):
    """pxl or Node is missing on this machine."""


def find_pxl() -> Optional[Path]:
    for candidate in (os.environ.get("DM20_PXL_DIR"), *_PXL_CANDIDATES):
        if candidate:
            path = Path(candidate).expanduser()
            if (path / "src" / "index.ts").is_file():
                return path
    return None


def find_node() -> Optional[str]:
    for candidate in (os.environ.get("DM20_NODE"), *_NODE_CANDIDATES):
        if candidate and Path(candidate).is_file():
            return candidate
    return shutil.which("node")


def available() -> bool:
    return find_pxl() is not None and find_node() is not None


def run_driver(job: dict[str, Any], workdir: Path) -> dict[str, Any]:
    """Run one driver job. ``workdir`` holds the job's files and receives its output.

    Returns the driver's JSON. Raises PxlUnavailable when pxl or Node is missing, and
    RuntimeError (with a message for the DM) when the run times out or prints nothing.
    """
    pxl, node = find_pxl(), find_node()
    if not pxl or not node:
        missing = "pxl" if not pxl else "Node"
        raise PxlUnavailable(
            f"{missing} is not installed on this server, so it cannot draw. "
            "Use the workspace fallback in the pixel-art guide (build with local pxl, send with image_base64)"
        )
    workdir = Path(workdir).resolve()
    job_path = workdir / "job.json"
    job_path.write_text(json.dumps(job), encoding="utf-8")
    command = [
        node,
        "--permission",
        f"--allow-fs-read={pxl.resolve()}",
        f"--allow-fs-read={DRIVER.resolve()}",
        f"--allow-fs-read={workdir}",
        f"--allow-fs-write={workdir}",
        "--max-old-space-size=384",
        str(DRIVER.resolve()),
        str(pxl.resolve()),
        str(job_path),
    ]
    try:
        done = subprocess.run(
            command, capture_output=True, text=True, timeout=TIMEOUT_SECONDS, cwd=str(workdir),
            env={"PATH": os.environ.get("PATH", ""), "HOME": str(workdir), "NODE_NO_WARNINGS": "1"},
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"the drawing took longer than {TIMEOUT_SECONDS} s to build (an endless loop?)")
    except OSError as exc:
        raise PxlUnavailable(f"Node could not be started ({exc})")
    try:
        return json.loads(done.stdout)
    except json.JSONDecodeError:
        detail = (done.stderr or done.stdout or "no output").strip().splitlines()
        raise RuntimeError("pxl stopped without a result: " + " ".join(detail[-3:])[:400])
