"""Shared worker logging and identification."""

import os
import socket


def threading_name(): return f"worker-{socket.gethostname()}-{os.getpid()}"


def log(msg): print(f"[{threading_name()}] {msg}", flush=True)
