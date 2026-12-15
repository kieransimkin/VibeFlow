"""Entry point for the lightweight standalone tray build."""
from multiprocessing import freeze_support
import sys

from danceflow_vibeflow.moves_tray import main

if __name__ == "__main__":
    freeze_support()
    raise SystemExit(main(sys.argv[2:] if sys.argv[1:2] == ["--vibeflow"] else sys.argv[1:]))
