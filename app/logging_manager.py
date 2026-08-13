import logging
from datetime import datetime
from pathlib import Path

class RunLogger:
    def __init__(self, base: Path):
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.run_dir = base / "runs" / stamp
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.execution = self._make("execution", self.run_dir / "execution.log", logging.INFO)
        self.debug = self._make("debug", self.run_dir / "debug.log", logging.DEBUG)
        self.test = self._make("test", self.run_dir / "test.log", logging.INFO)
    @staticmethod
    def _make(name, path, level):
        logger = logging.getLogger(f"{name}_{path.parent.name}")
        logger.setLevel(level); logger.handlers.clear()
        handler = logging.FileHandler(path, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(message)s"))
        logger.addHandler(handler)
        return logger
