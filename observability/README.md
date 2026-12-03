# Local observability

This folder provisions the local Grafana dashboard for the Cloudflare Logpush
pipeline.

- `grafana/dashboards.yaml` mounts as Grafana’s dashboard provider config.
- `grafana/dashboards/cloudflare-http-requests.json` is the provisioned
  dashboard.

The `grafana/otel-lgtm` image already provisions the `Prometheus`, `Loki`,
`Tempo`, and `Pyroscope` datasources with UIDs `prometheus`, `loki`, `tempo`,
and `pyroscope`. The dashboard uses those UIDs directly.

Start the stack from the repository root:

```sh
make pipelines-up
make pipelines-wait
```

`compose.pipelines.yaml` is a separate Compose project, so stopping it cannot
remove the app/caddy containers. The first Grafana startup can take 10–30
minutes because it migrates its SQLite database on slow disks. The `/data`
volume is persisted, so later starts are fast.

Grafana: <http://127.0.0.1:3000> (`admin` / `admin` locally).
