# k8s-cost-monitor

Analyzes a Kubernetes cluster to identify cost inefficiencies: oversized containers, missing resource limits, idle workloads, and suboptimal HPA configuration. Generates an HTML report with recommendations.

## What it detects

| Issue | Severity | Description |
|-------|----------|-------------|
| No resource requests/limits | HIGH | Pods that can starve other workloads |
| CPU/memory over-requested | MEDIUM | Containers requesting 5x+ actual usage |
| No HPA configured | MEDIUM | Deployments that can't auto-scale |
| Idle deployments | LOW | Deployments with 0 replicas or no traffic |
| `latest` image tag | LOW | Non-reproducible deployments |
| No PodDisruptionBudget | LOW | Risk during node maintenance |

## Requirements

- Python 3.10+
- `kubectl` configured and pointing at your cluster
- `metrics-server` installed in cluster (for resource usage data)

## Quick start

```bash
git clone https://github.com/YOUR_USERNAME/k8s-cost-monitor.git
cd k8s-cost-monitor
pip install -r requirements.txt

# Analyze current cluster (all namespaces)
python scripts/analyze.py

# Generate HTML report
python scripts/analyze.py --report html --output report.html

# Analyze specific namespace
python scripts/analyze.py -n production

# JSON output (for CI/automation)
python scripts/analyze.py --report json
```

## Deploy as a CronJob in your cluster

```bash
helm install k8s-cost-monitor ./helm/k8s-cost-monitor \
  --set schedule="0 8 * * 1" \
  --set slack.webhookUrl="https://hooks.slack.com/..."
```

## Sample output

```
══════════════════════════════════════════════
  K8s Cost Monitor — cluster: my-cluster
  Analyzed: 47 pods across 8 namespaces
══════════════════════════════════════════════

[HIGH]   production/api-deployment
         No memory limits set. Risk: OOM Kill other pods.
         Fix: Set resources.limits.memory

[MEDIUM] staging/worker-deployment
         CPU requested: 2000m | Actual avg: 45m (2.2% utilization)
         Estimated monthly waste: ~$18 (t3.medium)
         Fix: Set resources.requests.cpu to 100m

[LOW]    default/old-service
         0 ready replicas, no traffic in 14 days
         Fix: Scale down or remove

Total estimated monthly savings: ~$47
```
