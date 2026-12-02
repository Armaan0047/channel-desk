import os
import socket
import threading
import time
import webbrowser
import uvicorn
from db import PRIVATE

pid = PRIVATE / "server.pid"


def ready():
    for _ in range(100):
        try:
            with socket.create_connection(("127.0.0.1", 8765), timeout=0.3):
                webbrowser.open("http://127.0.0.1:8765")
                return
        except OSError:
            time.sleep(0.2)


if __name__ == "__main__":
    import msvcrt

    instance = (PRIVATE / "instance.lock").open("a+b")
    try:
        msvcrt.locking(instance.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        webbrowser.open("http://127.0.0.1:8765")
        raise SystemExit(0)
    import app
    import asyncio

    server = uvicorn.Server(
        uvicorn.Config(
            app.app,
            host="127.0.0.1",
            port=8765,
            access_log=False,
            timeout_graceful_shutdown=5,
        )
    )

    async def watch():
        while not server.should_exit:
            if (PRIVATE / "stop").exists():
                server.should_exit = True
            await asyncio.sleep(0.4)

    async def run():
        task = asyncio.create_task(watch())
        try:
            await server.serve()
        finally:
            task.cancel()

    (PRIVATE / "stop").unlink(missing_ok=True)
    threading.Thread(target=ready, daemon=True).start()
    asyncio.run(run())
