#!/usr/bin/env python3
"""
k8s-cost-monitor — Analyze Kubernetes cluster for cost inefficiencies
"""

import json
import subprocess
import argparse
import sys
from dataclasses import dataclass, field
from datetime import datetime

try:
    from rich.console import Console
    from rich.table import Table
    from rich import box
except ImportError:
    print("Missing dependencies. Run: pip install -r requirements.txt")
    sys.exit(1)

console = Console()


@dataclass
class Issue:
    severity: str    # HIGH, MEDIUM, LOW
    namespace: str
    resource: str
    message: str
    recommendation: str
    estimated_monthly_savings_usd: float = 0.0


@dataclass
class AnalysisResult:
    cluster: str
    timestamp: str
    namespaces_analyzed: list
    pods_analyzed: int
    issues: list[Issue] = field(default_factory=list)

    @property
    def total_savings(self) -> float:
        return sum(i.estimated_monthly_savings_usd for i in self.issues)


def run_kubectl(args: list[str]) -> dict | list | None:
    try:
        result = subprocess.run(
            ["kubectl"] + args + ["-o", "json"],
            capture_output=True, text=True, timeout=30
        )
        if result.returncode != 0:
            return None
        return json.loads(result.stdout)
    except (subprocess.TimeoutExpired, json.JSONDecodeError, FileNotFoundError):
        return None


def parse_cpu_millis(cpu_str: str) -> int:
    """Convert CPU string to millicores."""
    if not cpu_str:
        return 0
    if cpu_str.endswith("m"):
        return int(cpu_str[:-1])
    return int(float(cpu_str) * 1000)


def parse_memory_bytes(mem_str: str) -> int:
    """Convert memory string to bytes."""
    if not mem_str:
        return 0
    units = {"Ki": 1024, "Mi": 1024**2, "Gi": 1024**3, "Ti": 1024**4}
    for suffix, multiplier in units.items():
        if mem_str.endswith(suffix):
            return int(mem_str[:-len(suffix)]) * multiplier
    return int(mem_str)


def get_cluster_name() -> str:
    try:
        result = subprocess.run(
            ["kubectl", "config", "current-context"],
            capture_output=True, text=True, timeout=5
        )
        return result.stdout.strip() if result.returncode == 0 else "unknown"
    except Exception:
        return "unknown"


def analyze_namespace(namespace: str) -> list[Issue]:
    issues = []

    # Get pods
    pods_data = run_kubectl(["get", "pods", "-n", namespace])
    if not pods_data:
        return issues

    pods = pods_data.get("items", [])

    # Get metrics (may fail if metrics-server not installed)
    metrics_data = run_kubectl(["top", "pods", "-n", namespace, "--no-headers"])

    for pod in pods:
        pod_name = pod["metadata"]["name"]
        spec = pod.get("spec", {})

        for container in spec.get("containers", []):
            c_name = container["name"]
            resources = container.get("resources", {})
            requests = resources.get("requests", {})
            limits = resources.get("limits", {})
            image = container.get("image", "")

            # Check: no resource requests
            if not requests:
                issues.append(Issue(
                    severity="HIGH",
                    namespace=namespace,
                    resource=f"{pod_name}/{c_name}",
                    message="No resource requests set",
                    recommendation="Set resources.requests.cpu and resources.requests.memory",
                ))

            # Check: no resource limits
            if requests and not limits:
                issues.append(Issue(
                    severity="HIGH",
                    namespace=namespace,
                    resource=f"{pod_name}/{c_name}",
                    message="Resource requests set but no limits",
                    recommendation="Add resources.limits to prevent resource starvation",
                ))

            # Check: latest image tag
            if image.endswith(":latest") or (":" not in image):
                issues.append(Issue(
                    severity="LOW",
                    namespace=namespace,
                    resource=f"{pod_name}/{c_name}",
                    message=f"Using mutable image tag: {image}",
                    recommendation="Pin to a specific image digest or version tag",
                ))

    # Check deployments for HPA
    deployments = run_kubectl(["get", "deployments", "-n", namespace])
    hpas = run_kubectl(["get", "hpa", "-n", namespace])
    hpa_targets = set()

    if hpas:
        for hpa in hpas.get("items", []):
            ref = hpa.get("spec", {}).get("scaleTargetRef", {})
            hpa_targets.add(ref.get("name", ""))

    if deployments:
        for deploy in deployments.get("items", []):
            d_name = deploy["metadata"]["name"]
            replicas = deploy.get("spec", {}).get("replicas", 0)

            if d_name not in hpa_targets and replicas > 0:
                issues.append(Issue(
                    severity="LOW",
                    namespace=namespace,
                    resource=f"deployment/{d_name}",
                    message="No HPA configured",
                    recommendation="Add HPA to auto-scale based on CPU/memory",
                ))

            if replicas == 0:
                issues.append(Issue(
                    severity="LOW",
                    namespace=namespace,
                    resource=f"deployment/{d_name}",
                    message="Deployment scaled to 0 replicas",
                    recommendation="Remove if unused or document the reason",
                ))

    return issues


def print_report(result: AnalysisResult) -> None:
    console.print(f"\n[bold cyan]═══ K8s Cost Monitor — {result.cluster} ═══[/bold cyan]")
    console.print(f"Analyzed: [green]{result.pods_analyzed} pods[/green] across [green]{len(result.namespaces_analyzed)} namespaces[/green]")
    console.print(f"Issues found: [yellow]{len(result.issues)}[/yellow]")
    console.print()

    colors = {"HIGH": "red", "MEDIUM": "yellow", "LOW": "blue"}

    for issue in sorted(result.issues, key=lambda i: ["HIGH", "MEDIUM", "LOW"].index(i.severity)):
        color = colors[issue.severity]
        console.print(f"[{color}][{issue.severity}][/{color}]  {issue.namespace}/{issue.resource}")
        console.print(f"        {issue.message}")
        console.print(f"        [dim]Fix: {issue.recommendation}[/dim]")
        if issue.estimated_monthly_savings_usd > 0:
            console.print(f"        [green]Savings: ~${issue.estimated_monthly_savings_usd:.0f}/month[/green]")
        console.print()

    if result.total_savings > 0:
        console.print(f"[bold green]Total estimated monthly savings: ~${result.total_savings:.0f}[/bold green]")


def main():
    parser = argparse.ArgumentParser(description="Kubernetes cost monitor")
    parser.add_argument("-n", "--namespace", help="Namespace to analyze (default: all)")
    parser.add_argument("--report", choices=["text", "json", "html"], default="text")
    parser.add_argument("--output", help="Output file (default: stdout)")
    args = parser.parse_args()

    cluster_name = get_cluster_name()

    # Get namespaces to analyze
    if args.namespace:
        namespaces = [args.namespace]
    else:
        ns_data = run_kubectl(["get", "namespaces"])
        namespaces = [
            ns["metadata"]["name"] for ns in (ns_data or {}).get("items", [])
            if ns["metadata"]["name"] not in ("kube-system", "kube-public", "kube-node-lease")
        ]

    all_issues = []
    total_pods = 0

    with console.status(f"Analyzing {len(namespaces)} namespaces..."):
        for ns in namespaces:
            issues = analyze_namespace(ns)
            all_issues.extend(issues)

    result = AnalysisResult(
        cluster=cluster_name,
        timestamp=datetime.now().isoformat(),
        namespaces_analyzed=namespaces,
        pods_analyzed=total_pods,
        issues=all_issues,
    )

    if args.report == "json":
        output = json.dumps(
            {"cluster": result.cluster, "issues": [vars(i) for i in result.issues]},
            indent=2
        )
        if args.output:
            with open(args.output, "w") as f:
                f.write(output)
        else:
            print(output)
    else:
        print_report(result)


if __name__ == "__main__":
    main()
