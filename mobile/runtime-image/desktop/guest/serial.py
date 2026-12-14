"""Keep the existing private Android serial protocol, with desktop Linux tools."""
import base64
import os
import platform
import re
import subprocess
import sys
import tempfile
import termios
import time
from pathlib import Path

VERSION = f"debian12-desktop-{platform.machine()}-v1"
REQUEST_ID_RE = re.compile(r"[a-zA-Z0-9_]+")


def encode(value):
    return base64.b64encode(value).decode() if value else "-"


WORKSPACE_DEVICE = Path("/dev/disk/by-id/virtio-cyrene-workspace")


def mount_workspace(initialize):
    """Only the host's unpublished first-boot disk may ever be formatted."""
    if os.path.ismount("/workspace"):
        return
    deadline = time.monotonic() + 30
    while not WORKSPACE_DEVICE.is_block_device():
        if time.monotonic() >= deadline:
            raise OSError("Missing workspace disk")
        time.sleep(0.1)
    if initialize:
        # Never repeat mkfs if systemd restarts the serial process in this boot.
        Path("/run/cyrene-workspace-init").touch(exist_ok=False)
        subprocess.run(["mkfs.ext4", "-q", "-F", "-L", "CYRENE_DATA", str(WORKSPACE_DEVICE)], check=True)
    subprocess.run(["mount", "-t", "ext4", "-o", "noatime,discard",
                    str(WORKSPACE_DEVICE), "/workspace"], check=True)
    if not os.path.ismount("/workspace"):
        raise OSError("Workspace mount failed")
    if initialize:
        os.sync()


def main():
    tty = termios.tcgetattr(0)
    tty[3] &= ~(termios.ECHO | termios.ICANON)
    termios.tcsetattr(0, termios.TCSANOW, tty)
    # Never publish a blank changes disk if the early-boot hook was missing.
    if not any(line.split()[1:3] == ["/", "overlay"] for line in Path("/proc/mounts").read_text().splitlines()):
        print("CYRENE_CHANGES_FAILED", flush=True)
        return
    try:
        mount_workspace("cyrene_init_workspace=1" in Path("/proc/cmdline").read_text().split())
    except (OSError, subprocess.CalledProcessError):
        print("CYRENE_WORKSPACE_FAILED", flush=True)
        return
    subprocess.run(["ip", "addr", "replace", "10.0.2.15/24", "dev", "eth0"], check=False)
    subprocess.run(["ip", "link", "set", "eth0", "up"], check=False)
    subprocess.run(["ip", "route", "replace", "default", "via", "10.0.2.2", "dev", "eth0"], check=False)
    try:
        with open("/etc/resolv.conf", "w", encoding="utf-8") as stream:
            stream.write("nameserver 10.0.2.3\n")
    except OSError:
        pass
    tmp_dir = "/run" if os.path.isdir("/run") else None
    network = "ready"
    print(f"CYRENE_VM_READY {VERSION} {network} ready", flush=True)
    for line in sys.stdin:
        fields = line.strip().split(" ", 2)
        if len(fields) != 3 or not REQUEST_ID_RE.fullmatch(fields[1]):
            continue
        operation, request_id, payload = fields
        if operation == "CYRENE_PING":
            print(f"CYRENE_PONG {request_id} {VERSION} {network} ready", flush=True)
        elif operation == "CYRENE_SHUTDOWN":
            subprocess.run(["/opt/cyrene-mobile/desktop-control", "stop"], check=False)
            os.sync()
            subprocess.run(["systemctl", "poweroff"], check=False)
            return
        elif operation == "CYRENE_EXEC":
            try:
                command = base64.b64decode(payload, validate=True)
                if len(command) > 256 * 1024:
                    raise ValueError("command too large")
                with tempfile.TemporaryFile(dir=tmp_dir) as stdout, tempfile.TemporaryFile(dir=tmp_dir) as stderr:
                    result = subprocess.run(["/bin/sh"], input=command, stdout=stdout, stderr=stderr, cwd="/workspace")
                    stdout.seek(0)
                    stderr.seek(0)
                    output, errors = stdout.read(393216), stderr.read(393216)
                code = result.returncode
            except (ValueError, OSError) as error:
                code, output, errors = 126, b"", str(error).encode()
            print(f"CYRENE_RESULT {request_id} {code} {encode(output)} {encode(errors)}", flush=True)


if __name__ == "__main__":
    main()
