#!/usr/bin/env python3
"""
Helm Release Version Fetcher
Connects to a Kubernetes cluster via kubeconfig and fetches
chartVersion + appVersion for all deployed Helm releases across all namespaces.
"""

import os
import sys
import json
import base64
import gzip
import argparse
import yaml
from pathlib import Path

# ── ANSI colours ──────────────────────────────────────────────
GREEN  = "\033[92m"
YELLOW = "\033[93m"
RED    = "\033[91m"
CYAN   = "\033[96m"
BOLD   = "\033[1m"
DIM    = "\033[2m"
RESET  = "\033[0m"


def decode_helm_release(secret_data: str) -> dict:
    """Decode a Helm release secret (base64 → gzip → JSON)."""
    try:
        decoded = base64.b64decode(secret_data)
        # Helm v3 double-encodes: base64(gzip(base64(json)))
        try:
            inner = base64.b64decode(decoded)
            decompressed = gzip.decompress(inner)
        except Exception:
            decompressed = gzip.decompress(decoded)
        return json.loads(decompressed)
    except Exception:
        return {}


def fetch_releases(kubeconfig: str = None, context: str = None):
    """
    Fetch all Helm releases from the cluster by reading
    Helm's own secrets (type=helm.sh/release.v1) across all namespaces.
    """
    try:
        from kubernetes import client, config
    except ImportError:
        print(f"{RED}✗ kubernetes package missing. Run: pip install kubernetes{RESET}")
        sys.exit(1)

    # Load kubeconfig
    try:
        if kubeconfig:
            config.load_kube_config(config_file=kubeconfig, context=context)
        else:
            try:
                config.load_incluster_config()
                print(f"{DIM}  Using in-cluster config{RESET}")
            except config.ConfigException:
                config.load_kube_config(context=context)
    except Exception as e:
        print(f"{RED}✗ Failed to load kubeconfig: {e}{RESET}")
        sys.exit(1)

    v1 = client.CoreV1Api()

    print(f"\n{BOLD}Fetching Helm releases across all namespaces...{RESET}\n")

    try:
        secrets = v1.list_secret_for_all_namespaces(
            field_selector="type=helm.sh/release.v1"
        )
    except Exception as e:
        print(f"{RED}✗ Failed to list secrets: {e}{RESET}")
        sys.exit(1)

    releases = []

    for secret in secrets.items:
        raw = secret.data.get("release", "")
        if not raw:
            continue

        release_data = decode_helm_release(raw)
        if not release_data:
            continue

        chart_meta = release_data.get("chart", {}).get("metadata", {})
        info       = release_data.get("info", {})

        releases.append({
            "namespace"    : secret.metadata.namespace,
            "release_name" : release_data.get("name", secret.metadata.name),
            "chart_name"   : chart_meta.get("name", "unknown"),
            "chart_version": chart_meta.get("version", "N/A"),
            "app_version"  : chart_meta.get("appVersion", "N/A"),
            "status"       : info.get("status", "unknown"),
        })

    return releases


def print_table(releases: list):
    if not releases:
        print(f"{YELLOW}No Helm releases found in cluster.{RESET}")
        return

    # Sort by namespace then release name
    releases.sort(key=lambda r: (r["namespace"], r["release_name"]))

    # Column widths
    col_ns    = max(len("NAMESPACE"),     max(len(r["namespace"])     for r in releases))
    col_rel   = max(len("RELEASE"),       max(len(r["release_name"])  for r in releases))
    col_chart = max(len("CHART"),         max(len(r["chart_name"])    for r in releases))
    col_cv    = max(len("CHART VERSION"), max(len(r["chart_version"]) for r in releases))
    col_av    = max(len("APP VERSION"),   max(len(r["app_version"])   for r in releases))
    col_st    = max(len("STATUS"),        max(len(r["status"])        for r in releases))

    sep = f"{'─' * (col_ns + col_rel + col_chart + col_cv + col_av + col_st + 15)}"

    header = (
        f"{BOLD}"
        f"{'NAMESPACE':<{col_ns}}  "
        f"{'RELEASE':<{col_rel}}  "
        f"{'CHART':<{col_chart}}  "
        f"{'CHART VERSION':<{col_cv}}  "
        f"{'APP VERSION':<{col_av}}  "
        f"{'STATUS':<{col_st}}"
        f"{RESET}"
    )

    print(f"{CYAN}{sep}{RESET}")
    print(header)
    print(f"{CYAN}{sep}{RESET}")

    for r in releases:
        status_color = GREEN if r["status"] == "deployed" else YELLOW
        print(
            f"{r['namespace']:<{col_ns}}  "
            f"{r['release_name']:<{col_rel}}  "
            f"{r['chart_name']:<{col_chart}}  "
            f"{GREEN}{r['chart_version']:<{col_cv}}{RESET}  "
            f"{YELLOW}{r['app_version']:<{col_av}}{RESET}  "
            f"{status_color}{r['status']:<{col_st}}{RESET}"
        )

    print(f"{CYAN}{sep}{RESET}")
    print(f"\n{BOLD}Total releases: {len(releases)}{RESET}")


def export_results(releases: list, output_file: str):
    ext = Path(output_file).suffix.lower()
    if ext == ".json":
        with open(output_file, "w") as f:
            json.dump(releases, f, indent=2)
    elif ext in (".yaml", ".yml"):
        with open(output_file, "w") as f:
            yaml.dump(releases, f, default_flow_style=False)
    elif ext == ".csv":
        import csv
        with open(output_file, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=releases[0].keys())
            writer.writeheader()
            writer.writerows(releases)
    else:
        print(f"{YELLOW}Unknown extension '{ext}', defaulting to JSON.{RESET}")
        with open(output_file, "w") as f:
            json.dump(releases, f, indent=2)
    print(f"\n{GREEN}✓ Results exported to: {output_file}{RESET}")


# ── CLI ───────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(
        description="Fetch chartVersion and appVersion from all Helm releases in a cluster",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Use default kubeconfig (~/.kube/config)
  python helm_version_fetcher.py

  # Use a specific kubeconfig file
  python helm_version_fetcher.py --kubeconfig /path/to/kubeconfig

  # Use a specific context from kubeconfig
  python helm_version_fetcher.py --context my-cluster-context

  # Export results to JSON / YAML / CSV
  python helm_version_fetcher.py --output releases.json
  python helm_version_fetcher.py --output releases.csv
  python helm_version_fetcher.py --output releases.yaml
        """
    )

    parser.add_argument(
        "--kubeconfig", metavar="PATH",
        default=os.environ.get("KUBECONFIG", str(Path.home() / ".kube" / "config")),
        help="Path to kubeconfig file (default: ~/.kube/config or $KUBECONFIG)"
    )
    parser.add_argument(
        "--context", metavar="CONTEXT",
        help="Kubeconfig context to use (default: current context)"
    )
    parser.add_argument(
        "--output", metavar="FILE",
        help="Export results to file (.json / .yaml / .csv)"
    )

    args = parser.parse_args()

    # Show which kubeconfig + context is being used
    kube_path = args.kubeconfig
    print(f"{BOLD}Kubeconfig :{RESET} {kube_path}")
    if args.context:
        print(f"{BOLD}Context    :{RESET} {args.context}")

    releases = fetch_releases(
        kubeconfig=kube_path if Path(kube_path).exists() else None,
        context=args.context
    )

    print_table(releases)

    if args.output and releases:
        export_results(releases, args.output)


if __name__ == "__main__":
    main()


# Default kubeconfig (~/.kube/config)
python helm_version_fetcher.py

# Specific kubeconfig file
python helm_version_fetcher.py --kubeconfig /path/to/kubeconfig

# Specific context (useful for Rancher multi-cluster)
python helm_version_fetcher.py --context rke2-production

# Export to file
python helm_version_fetcher.py --output releases.json
python helm_version_fetcher.py --output releases.csv
python helm_version_fetcher.py --output releases.yaml
