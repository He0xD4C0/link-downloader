"""Mac-specific application entry (GPL-3.0); shares the upstream download engine."""
import os
from pathlib import Path
import sys

# Finder does not inherit shell configuration. Use standard native Homebrew locations.
os.environ['PATH'] = '/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:' + os.environ.get('PATH', '/usr/bin:/bin')
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main():
    from app.config import DATA
    from macos.window import run
    import fcntl
    # Folder is private to this unofficial port. Use a kernel-released single-instance lock.
    data_dir = Path(DATA)
    data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(data_dir / 'app.lock', 'a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        return run()


if __name__ == '__main__':
    raise SystemExit(main())
