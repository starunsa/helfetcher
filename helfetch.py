#!/usr/bin/env python3
"""
Helm Chart Version Fetcher
Fetches chartVersion and appVersion from:
  1. Local chart directory (Chart.yaml)
  2. Local .tgz chart archive
  3. Remote Helm repo (index.yaml)
  4. OCI registry (via helm CLI)
"""

import os
import sys
import yaml
import tarfile
import argparse
import subprocess
import tempfile
import requests
from pathlib import Path
from urllib.parse import urljoin


# ── ANSI colours ──────────────────────────────────────────────
GREEN  = "\033[92m"
YELLOW = "\033[93m"
RED    = "\033[91m"
CYAN   = "\033[96m"
BOLD   = "\033[1m"
RESET  = "\033[0m"


def print_result(source: str, chart_name: str, chart_version: str, app_version: str):
    print(f"\n{BOLD}{CYAN}{'─' * 50}{RESET}")
    print(f"{BOLD}Source      :{RESET} {source}")
    print(f"{BOLD}Chart Name  :{RESET} {chart_name}")
    print(f"{BOLD}Chart Ver   :{RESET} {GREEN}{chart_version}{RESET}")
    print(f"{BOLD}App Ver     :{RESET} {YELLOW}{app_version}{RESET}")
    print(f"{CYAN}{'─' * 50}{RESET}")


def parse_chart_yaml(data: dict, source: str):
    chart_name    = data.get("name", "unknown")
    chart_version = data.get("version", "N/A")
    app_version   = data.get("appVersion", "N/A")
    print_result(source, chart_name, chart_version, app_version)
    return {"name": chart_name, "chartVersion": chart_version, "appVersion": app_version}


# ── 1. Local directory ────────────────────────────────────────
def from_local_dir(chart_path: str):
    chart_yaml = Path(chart_path) / "Chart.yaml"
    if not chart_yaml.exists():
        print(f"{RED}✗ Chart.yaml not found in {chart_path}{RESET}")
        sys.exit(1)
    with open(chart_yaml) as f:
        data = yaml.safe_load(f)
    return parse_chart_yaml(data, f"local dir → {chart_path}")


# ── 2. Local .tgz archive ─────────────────────────────────────
def from_tgz(tgz_path: str):
    if not Path(tgz_path).exists():
        print(f"{RED}✗ File not found: {tgz_path}{RESET}")
        sys.exit(1)
    with tarfile.open(tgz_path, "r:gz") as tar:
        chart_yaml_member = next(
            (m for m in tar.getmembers() if m.name.endswith("Chart.yaml")), None
        )
        if not chart_yaml_member:
            print(f"{RED}✗ Chart.yaml not found inside archive{RESET}")
            sys.exit(1)
        f = tar.extractfile(chart_yaml_member)
        data = yaml.safe_load(f.read())
    return parse_chart_yaml(data, f"tgz archive → {tgz_path}")


# ── 3. Remote Helm repo (HTTP/HTTPS) ─────────────────────────
def from_repo(repo_url: str, chart_name: str, version: str = None):
    index_url = urljoin(repo_url.rstrip("/") + "/", "index.yaml")
    print(f"  Fetching index from: {index_url}")
    try:
        resp = requests.get(index_url, timeout=15)
        resp.raise_for_status()
    except requests.RequestException as e:
        print(f"{RED}✗ Failed to fetch repo index: {e}{RESET}")
        sys.exit(1)

    index = yaml.safe_load(resp.text)
    entries = index.get("entries", {})

    if chart_name not in entries:
        available = list(entries.keys())
        print(f"{RED}✗ Chart '{chart_name}' not found in repo.{RESET}")
        print(f"  Available charts: {available}")
        sys.exit(1)

    versions = entries[chart_name]

    if version:
        match = next((v for v in versions if v.get("version") == version), None)
        if not match:
            available_versions = [v.get("version") for v in versions]
            print(f"{RED}✗ Version '{version}' not found. Available: {available_versions}{RESET}")
            sys.exit(1)
        data = match
    else:
        # latest (first entry in index)
        data = versions[0]

    return parse_chart_yaml(data, f"repo → {repo_url}")


# ── 4. OCI registry (via helm CLI) ───────────────────────────
def from_oci(oci_ref: str):
    try:
        subprocess.run(["helm", "version", "--short"], capture_output=True, check=True)
    except (subprocess.CalledProcessError, FileNotFoundError):
        print(f"{RED}✗ helm CLI not found. Install Helm to use OCI support.{RESET}")
        sys.exit(1)

    with tempfile.TemporaryDirectory() as tmpdir:
        result = subprocess.run(
            ["helm", "pull", oci_ref, "--destination", tmpdir],
            capture_output=True, text=True
        )
        if result.returncode != 0:
            print(f"{RED}✗ helm pull failed:\n{result.stderr}{RESET}")
            sys.exit(1)

        tgz_files = list(Path(tmpdir).glob("*.tgz"))
        if not tgz_files:
            print(f"{RED}✗ No .tgz found after helm pull{RESET}")
            sys.exit(1)

        return from_tgz(str(tgz_files[0]))


# ── CLI ───────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(
        description="Fetch chartVersion and appVersion from a Helm chart",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Local chart directory
  python helm_version_fetcher.py --dir ./my-chart

  # Local .tgz archive
  python helm_version_fetcher.py --tgz ./nginx-1.2.3.tgz

  # Remote Helm repo (latest version)
  python helm_version_fetcher.py --repo https://charts.bitnami.com/bitnami --chart nginx

  # Remote Helm repo (specific version)
  python helm_version_fetcher.py --repo https://charts.bitnami.com/bitnami --chart nginx --version 15.0.0

  # OCI registry
  python helm_version_fetcher.py --oci oci://registry-1.docker.io/bitnamicharts/nginx
        """
    )

    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--dir",  metavar="PATH",    help="Local chart directory")
    group.add_argument("--tgz",  metavar="FILE",    help="Local .tgz chart archive")
    group.add_argument("--repo", metavar="URL",     help="Remote Helm repo URL")
    group.add_argument("--oci",  metavar="OCI_REF", help="OCI registry reference")

    parser.add_argument("--chart",   metavar="NAME",    help="Chart name (required with --repo)")
    parser.add_argument("--version", metavar="VERSION", help="Specific chart version (optional with --repo)")

    args = parser.parse_args()

    if args.repo and not args.chart:
        parser.error("--chart is required when using --repo")

    if args.dir:
        from_local_dir(args.dir)
    elif args.tgz:
        from_tgz(args.tgz)
    elif args.repo:
        from_repo(args.repo, args.chart, args.version)
    elif args.oci:
        from_oci(args.oci)


if __name__ == "__main__":
    main()
