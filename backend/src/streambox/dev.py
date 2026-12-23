

import subprocess
import sys
import time

from streambox.core.config import get_settings


def main() -> None:
    settings = get_settings()

    commands = [
        [
            sys.executable,
            "-m",
            "uvicorn",
            "streambox.api.main:app",
            "--host",
            settings.api_host,
            "--port",
            str(settings.api_port),
            "--reload",
            "--app-dir",
            "backend/src",
        ],
        [sys.executable, "-m", "streambox.worker"],
        [sys.executable, "-m", "streambox.media"],
    ]

    processes: list[subprocess.Popen] = []

    try:
        for command in commands:
            print(f"Starting: {' '.join(command)}", flush=True)
            processes.append(subprocess.Popen(command))

        print("All StreamBox services started.", flush=True)

        while True:
            for process in processes:
                return_code = process.poll()

                if return_code is not None:
                    raise RuntimeError(
                        f"A StreamBox service stopped with exit code {return_code}."
                    )

            time.sleep(1)

    except KeyboardInterrupt:
        print("\nStopping StreamBox services...", flush=True)

    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()

        for process in processes:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    main()

