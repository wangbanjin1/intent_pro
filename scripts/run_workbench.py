"""Launch the unified Rule Modeling, Live Testing & Maintenance Workbench."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from intent_router.workbench import create_workbench_server  # noqa: E402


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description="Intent Pro Rule Modeling & Live Testing Workbench")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--configs", type=Path, default=ROOT / "configs")
    args = parser.parse_args()

    extra_samples = ROOT / "artifacts" / "reviews" / "step1_normalizer_review.json"
    server = create_workbench_server(
        configs_dir=args.configs,
        host=args.host,
        port=args.port,
        extra_samples_path=extra_samples if extra_samples.exists() else None,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
