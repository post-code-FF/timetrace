"""Standard I/O worker launched by the release build of the Tauri shell."""
import sys

from timetrace.service import run_service

if __name__ == "__main__":
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(run_service(sys.stdin, sys.stdout))
