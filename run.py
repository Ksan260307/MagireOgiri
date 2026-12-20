"""インストールせずに起動するための入り口: python run.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from magireogiri.cli import main  # noqa: E402

raise SystemExit(main())
