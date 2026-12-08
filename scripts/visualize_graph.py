"""CLI entry point to launch the interactive Intent Ontology & Subgraph Visualizer."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from intent_graph.visualizer import run_visualizer_server  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Launch interactive Static Ontology & Intra-Sentence Subgraph Visualizer.")
    parser.add_argument(
        "--graph",
        type=Path,
        default=ROOT / "artifacts" / "static_ontology_graph.json",
        help="Path to static_ontology_graph.json",
    )
    parser.add_argument(
        "--sessions",
        type=Path,
        default=ROOT / "data" / "sessions" / "sessions.jsonl",
        help="Optional path to sessions.jsonl for quick sample utterances",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Host to bind (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Port to listen on (default: 8765)")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if not args.graph.exists():
        logger.error("Ontology graph JSON not found: %s", args.graph)
        sys.exit(1)
    run_visualizer_server(
        graph_path=args.graph,
        sessions_path=args.sessions if args.sessions.exists() else None,
        host=args.host,
        port=args.port,
    )


if __name__ == "__main__":
    main()
