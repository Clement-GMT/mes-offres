"""Démarre Streamlit pour l'app Mac et s'arrête avec elle, même si elle plante."""
import os
import sys
import threading
from pathlib import Path


def attendre_la_fin():
    # L'app garde l'entrée standard ouverte : sa fermeture signifie que l'app a quitté.
    sys.stdin.buffer.read()
    os._exit(0)


threading.Thread(target=attendre_la_fin, daemon=True).start()

from streamlit.web import cli  # noqa: E402

sys.argv = [
    "streamlit", "run", str(Path(__file__).with_name("app.py")),
    "--server.headless", "true", "--server.address", "127.0.0.1", "--server.port", sys.argv[1],
    "--server.fileWatcherType", "none", "--browser.gatherUsageStats", "false",
]
cli.main()
