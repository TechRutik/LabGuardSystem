import subprocess
import sys
import time
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent
PROJECT_SERVICES = (
	("CAM01 face detection", PROJECT_ROOT / "cameras" / "cam01" / "detection.py"),
	(
		"CAM02 object detection",
		PROJECT_ROOT / "cameras" / "cam02" / "main.py"
	),
	("PC monitoring server", PROJECT_ROOT / "monitoring" / "pc_server.py"),
	("LabGuard website", None)
)


def main():
	children = []
	reported_exits = set()

	try:
		for name, script_path in PROJECT_SERVICES:
			if script_path is None:
				command = [sys.executable, "-m", "backend.app"]
			else:
				if not script_path.is_file():
					print(
						f"Skipping {name}; script not found: {script_path}",
						flush=True
					)
					continue

				command = [sys.executable, str(script_path)]

			print(f"Starting {name}...", flush=True)
			try:
				process = subprocess.Popen(
					command,
					cwd=PROJECT_ROOT
				)
			except OSError as error:
				print(
					f"Could not start {name}: {error}",
					flush=True
				)
				continue

			children.append((name, process))

		if not children:
			print("No project services could be started.", flush=True)
			return 1

		while len(reported_exits) < len(children):
			for name, process in children:
				exit_code = process.poll()
				if exit_code is not None and name not in reported_exits:
					print(f"{name} exited with code {exit_code}.")
					reported_exits.add(name)

			if len(reported_exits) < len(children):
				time.sleep(0.25)

		return int(any(process.returncode for _, process in children))

	except KeyboardInterrupt:
		print("Stopping LabGuard services...", flush=True)
		return 130

	finally:
		for _, process in children:
			if process.poll() is None:
				process.terminate()

		for _, process in children:
			try:
				process.wait(timeout=5)
			except subprocess.TimeoutExpired:
				process.kill()
				process.wait()


if __name__ == "__main__":
	raise SystemExit(main())
