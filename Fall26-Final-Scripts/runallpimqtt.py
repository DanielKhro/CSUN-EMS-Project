from __future__ import annotations

import socket
import subprocess
import sys
import time
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parent
LOG_DIR = PROJECT_DIR / "logs"

# EDIT THIS DIRECTORY if jetson_gru_deployment is not located directly inside
# the Main Scripts folder that contains this runallpi.py file.
GRU_DIR = PROJECT_DIR / "gru_deploymentv2"
GRU_SCRIPT = GRU_DIR / "run_gru_replay.py"
GRU_PYTHON = GRU_DIR / ".venv" / "bin" / "python"

# These programs are continuous services. They are started in this order but
# run together; run_all.py does not wait for one to finish before starting the
# next one.
SERVICES = [
    "BMS_mqtt.py",
    "ems_main.py",
    "pzems_mqtt.py",
    "hive_bridge.py",
]

GRU_ARGUMENTS = [
    "--today",
    "--match-current-time",
    "--max-steps",
    "96",
    "--live",
    "--publish",
    "--mqtt-broker",
    "127.0.0.1",
]

STARTUP_DELAY_SECONDS = 2
MQTT_HOST = "127.0.0.1"
MQTT_PORT = 1883
MQTT_WAIT_TIMEOUT_SECONDS = 90
MQTT_RETRY_INTERVAL_SECONDS = 2


def mqtt_is_available() -> bool:
    """Return True when the local MQTT broker accepts connections."""
    try:
        with socket.create_connection((MQTT_HOST, MQTT_PORT), timeout=2):
            return True
    except OSError:
        return False


def wait_for_mqtt() -> bool:
    """Wait for the local MQTT broker during a cold boot."""
    print(
        f"Waiting up to {MQTT_WAIT_TIMEOUT_SECONDS} seconds for MQTT "
        f"at {MQTT_HOST}:{MQTT_PORT}..."
    )
    deadline = time.monotonic() + MQTT_WAIT_TIMEOUT_SECONDS

    while time.monotonic() < deadline:
        if mqtt_is_available():
            print("MQTT broker is available.")
            return True

        print(
            f"MQTT is not ready. Retrying in "
            f"{MQTT_RETRY_INTERVAL_SECONDS} seconds..."
        )
        time.sleep(MQTT_RETRY_INTERVAL_SECONDS)

    return False


def stop_services(processes: list[tuple[str, subprocess.Popen]]) -> None:
    """Stop every service, giving each process time to exit cleanly."""
    for name, process in reversed(processes):
        if process.poll() is None:
            print(f"Stopping {name}...")
            process.terminate()

    for name, process in reversed(processes):
        if process.poll() is not None:
            continue
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            print(f"{name} did not stop; forcing it to close.")
            process.kill()
            process.wait()


def main() -> int:
    missing = [
        PROJECT_DIR / name
        for name in SERVICES
        if not (PROJECT_DIR / name).is_file()
    ]

    if not GRU_SCRIPT.is_file():
        missing.append(GRU_SCRIPT)
    if not GRU_PYTHON.is_file():
        missing.append(GRU_PYTHON)

    if missing:
        print("Missing required file(s):")
        for path in missing:
            print(f"  - {path}")
        print("Edit GRU_DIR near the top of runallpi.py if its folder moved.")
        return 1

    if not wait_for_mqtt():
        print(
            f"MQTT broker did not become available at "
            f"{MQTT_HOST}:{MQTT_PORT} within "
            f"{MQTT_WAIT_TIMEOUT_SECONDS} seconds."
        )
        return 1

    LOG_DIR.mkdir(exist_ok=True)
    processes: list[tuple[str, subprocess.Popen]] = []
    log_files = []

    # The existing Pi services use the interpreter that launched runallpi.py.
    # The GRU uses its own .venv Python directly, so no manual "source" command
    # is necessary. Each service also receives the correct working directory.
    service_commands = [
        (
            name,
            [sys.executable, "-u", str(PROJECT_DIR / name)],
            PROJECT_DIR,
        )
        for name in SERVICES
    ]
    service_commands.append(
        (
            "run_gru_replay.py",
            [str(GRU_PYTHON), "-u", str(GRU_SCRIPT), *GRU_ARGUMENTS],
            GRU_DIR,
        )
    )

    try:
        for name, command, working_directory in service_commands:
            log_path = LOG_DIR / f"{Path(name).stem}.log"
            log_file = log_path.open("a", encoding="utf-8", buffering=1)
            log_files.append(log_file)

            print(f"Starting {name}...")
            process = subprocess.Popen(
                command,
                cwd=working_directory,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                text=True,
            )
            processes.append((name, process))

            time.sleep(STARTUP_DELAY_SECONDS)
            return_code = process.poll()
            if return_code is not None:
                print(
                    f"{name} failed during startup with code {return_code}.\n"
                    f"Read the error in: {log_path}"
                )
                return 1

            print(f"{name} is running. Log: {log_path}")

        print("All energy-management services are running.")
        print("Press Ctrl+C to stop all services safely.")

        while True:
            for name, process in processes:
                return_code = process.poll()
                if return_code is not None:
                    print(f"{name} stopped unexpectedly with code {return_code}.")
                    return 1
            time.sleep(1)

    except KeyboardInterrupt:
        print("\nShutdown requested.")
        return 0
    finally:
        stop_services(processes)
        for log_file in log_files:
            log_file.close()


if __name__ == "__main__":
    raise SystemExit(main())
