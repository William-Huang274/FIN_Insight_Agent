"""Storage checks plus a short-lived, empty Docker bridge for pool detection."""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

GB = 10**9


def docker(*args):
    result = subprocess.run(["docker", *args], text=True, capture_output=True, timeout=35)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "Docker unavailable")
    return result.stdout.strip()


def disk(path, name):
    free = shutil.disk_usage(path).free
    print(f"{name}  {path}  {free/GB:.1f} GB free")
    if free < 12*GB:
        print("Low space. Allow room for image downloads, unpacking and future builds.", file=sys.stderr)
    return free >= 6*GB


def check():
    root = Path(__file__).resolve().parents[2]
    ok = disk(root, "Checkout")
    print(docker("compose", "version"))
    info = json.loads(docker("info", "--format", "{{json .}}"))
    print("Docker data root", info["DockerRootDir"])
    host = os.environ.get("DOCKER_HOST") or docker("context", "inspect", "--format", '{{.Endpoints.docker.Host}}')
    if not host.startswith(("unix://", "npipe://")):
        print("Remote daemon. Check free space and network pools on that host.")
        return False
    disk_root = None
    if os.name == "nt":
        settings = Path(os.environ["APPDATA"]) / "Docker"
        for name in ("settings-store.json", "settings.json"):
            path = settings / name
            if path.is_file():
                cfg = json.loads(path.read_text(encoding="utf-8-sig"))
                folder = cfg.get("dataFolder") or cfg.get("DataFolder")
                if isinstance(folder, str) and folder and Path(folder).is_dir():
                    disk_root = folder
                    break
        if not disk_root:
            import winreg
            try:
                key = r"Software\Microsoft\Windows\CurrentVersion\Lxss"
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as tree:
                    for i in range(winreg.QueryInfoKey(tree)[0]):
                        with winreg.OpenKey(tree, winreg.EnumKey(tree, i)) as distro:
                            if winreg.QueryValueEx(distro, "DistributionName")[0] != "docker-desktop":
                                continue
                            base = Path(winreg.QueryValueEx(distro, "BasePath")[0])
                            candidate = base.parent / "disk" / "docker_data.vhdx"
                            if candidate.is_file():
                                disk_root = candidate.parent
            except OSError:
                pass
    elif "Docker Desktop" not in info["OperatingSystem"] and Path(info["DockerRootDir"]).exists():
        disk_root = info["DockerRootDir"]
    if disk_root:
        ok = disk(disk_root, "Docker storage") and ok
    else:
        print("Check the Docker storage drive manually (Desktop > Settings > Resources).")
    subnet = os.getenv("FINSIGHT_DOCKER_SUBNET", "")
    args = []
    if subnet:
        network = ipaddress.IPv4Network(subnet)
        private = any(network.subnet_of(ipaddress.IPv4Network(s))
                      for s in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
        if not private or network.prefixlen > 27:
            raise ValueError("Choose an unused private IPv4 subnet, e.g. a /24.")
        args = ["--subnet", str(network)]
    name = "finsight-check-" + uuid.uuid4().hex
    try:
        ident = docker("network", "create", *args, name)
    except RuntimeError as error:
        print(error, file=sys.stderr)
        print("Check Docker network pools. For a conflict, choose a free private subnet and use "
              "FINSIGHT_DOCKER_SUBNET with deploy/network-subnet.yaml.", file=sys.stderr)
        return False
    try:
        print("Docker bridge available", subnet or "(automatic allocation)")
    finally:
        docker("network", "rm", ident)
    return ok


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        if not check():
            sys.exit(1)
    except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as error:
        sys.exit(str(error))
