"""Loopback-only, read-only HTTP views of local framework state."""

import csv
import io
import json
import os
import sys
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

try:
    import resource
except ImportError:
    resource = None

from .models import to_jsonable

if TYPE_CHECKING:
    from .framework import ReliabilityFramework


class ResourceSampler:
    """Report cumulative process CPU time and peak resident memory when available."""

    def snapshot(self) -> dict[str, Any]:
        process_times = os.times()
        result: dict[str, Any] = {
            "process_cpu_user_seconds": process_times.user,
            "process_cpu_system_seconds": process_times.system,
            "memory_status": "available" if resource is not None else "unavailable",
        }
        if resource is None:
            result["process_max_rss_bytes"] = None
            return result
        maximum_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        result["process_max_rss_bytes"] = int(
            maximum_rss if sys.platform == "darwin" else maximum_rss * 1024
        )
        return result


class FrameworkDashboard:
    """Expose the current framework summary and CSV/JSON downloads."""

    def __init__(self, framework: "ReliabilityFramework") -> None:
        self.framework = framework
        self.resources = ResourceSampler()

    def handle_request(self, handler: BaseHTTPRequestHandler) -> None:
        _handle_request(self, handler)

    def health(self) -> dict[str, Any]:
        health_checks = self.framework.health.check()
        return {
            "status": (
                "not_configured"
                if not health_checks
                else "healthy"
                if all(result.healthy for result in health_checks.values())
                else "unhealthy"
            ),
            "checks": to_jsonable(health_checks),
        }

    def metrics(self) -> dict[str, Any]:
        return {
            "counters": self.framework.metrics.snapshot(),
            "measurements": to_jsonable(self.framework.metrics.measurements()),
        }

    def summary(self) -> dict[str, Any]:
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "health": self.health(),
            "metrics": self.metrics(),
            "coordination": to_jsonable(
                self.framework.agents.coordination_metrics()
            ),
            "costs": self.framework.costs.report(),
            "energy": self.framework.energy.report(),
            "resources": self.resources.snapshot(),
            "limitations": [
                "Dashboard data is process-local and reflects only recorded framework state.",
                "Resource values are cumulative CPU time and peak RSS, not sampled utilization.",
                "Energy scenarios are simulations and are not facility measurements.",
            ],
        }

    def metrics_csv(self) -> str:
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(("kind", "name", "value", "unit", "source", "measured_at"))
        for name, value in sorted(self.framework.metrics.snapshot().items()):
            writer.writerow(("counter", name, value, "count", "Metrics", ""))
        for measurement in self.framework.metrics.measurements():
            writer.writerow((
                "measurement",
                measurement.name,
                measurement.value,
                measurement.unit,
                measurement.source,
                measurement.measured_at.isoformat(),
            ))
        return output.getvalue()

    def energy_csv(self) -> str:
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow((
            "scenario",
            "timestamp",
            "demand_kwh",
            "renewable_generation_kwh",
            "renewable_to_load_kwh",
            "battery_charge_input_kwh",
            "battery_discharge_output_kwh",
            "battery_state_of_charge_kwh",
            "grid_import_kwh",
            "generator_output_kwh",
            "unserved_kwh",
            "curtailed_renewable_kwh",
        ))
        for scenario in self.framework.energy.report()["scenarios"]:
            for interval in scenario["intervals"]:
                writer.writerow((
                    scenario["scenario_name"],
                    interval["timestamp"],
                    interval["demand_kwh"],
                    interval["renewable_generation_kwh"],
                    interval["renewable_to_load_kwh"],
                    interval["battery_charge_input_kwh"],
                    interval["battery_discharge_output_kwh"],
                    interval["battery_state_of_charge_kwh"],
                    interval["grid_import_kwh"],
                    interval["generator_output_kwh"],
                    interval["unserved_kwh"],
                    interval["curtailed_renewable_kwh"],
                ))
        return output.getvalue()


class DashboardServer:
    """Serve framework snapshots on IPv4 loopback only; all supported routes are GET-only."""

    def __init__(self, framework: "ReliabilityFramework", *, port: int = 0) -> None:
        if not isinstance(port, int) or isinstance(port, bool) or not 0 <= port <= 65535:
            raise ValueError("port must be an integer from 0 to 65535")
        dashboard = FrameworkDashboard(framework)

        class RequestHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                dashboard.handle_request(self)

            def do_POST(self) -> None:
                self.reject_method()

            def do_PUT(self) -> None:
                self.reject_method()

            def do_DELETE(self) -> None:
                self.reject_method()

            def reject_method(self) -> None:
                self.send_response(HTTPStatus.METHOD_NOT_ALLOWED)
                self.send_header("Allow", "GET")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, format: str, *args: Any) -> None:
                return

        self.dashboard = dashboard
        self._server = ThreadingHTTPServer(("127.0.0.1", port), RequestHandler)
        self._server.daemon_threads = True

    @property
    def address(self) -> tuple[str, int]:
        host, port = self._server.server_address[:2]
        return str(host), int(port)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.address[1]}/"

    def serve_forever(self) -> None:
        self._server.serve_forever()

    def shutdown(self) -> None:
        self._server.shutdown()

    def server_close(self) -> None:
        self._server.server_close()


def _send_response(
    handler: BaseHTTPRequestHandler,
    status: HTTPStatus,
    body: bytes,
    content_type: str,
    *,
    attachment: str | None = None,
) -> None:
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    if attachment:
        handler.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
    if content_type.startswith("text/html"):
        handler.send_header("Content-Security-Policy", "default-src 'none'")
    handler.end_headers()
    handler.wfile.write(body)


def _handle_request(
    dashboard: FrameworkDashboard, handler: BaseHTTPRequestHandler
) -> None:
    path = urlsplit(handler.path).path
    if path == "/":
        body = (
            "<!doctype html><html><head><meta charset=\"utf-8\">"
            "<title>AI Reliability Dashboard</title></head><body>"
            "<h1>AI Reliability Dashboard</h1>"
            "<p>Loopback-only, read-only view of local framework state.</p>"
            "<ul><li><a href=\"/api/summary\">JSON summary</a></li>"
            "<li><a href=\"/api/health\">Health</a></li>"
            "<li><a href=\"/api/metrics\">Metrics</a></li>"
            "<li><a href=\"/api/energy\">Energy scenarios</a></li>"
            "<li><a href=\"/export/summary.json\">Download summary JSON</a></li>"
            "<li><a href=\"/export/metrics.csv\">Download metrics CSV</a></li>"
            "<li><a href=\"/export/energy.csv\">Download energy CSV</a></li></ul>"
            "</body></html>"
        ).encode("utf-8")
        _send_response(handler, HTTPStatus.OK, body, "text/html; charset=utf-8")
        return

    if path in {"/api/summary", "/export/summary.json"}:
        summary = dashboard.summary()
        body = json.dumps(summary, indent=2, sort_keys=True).encode("utf-8")
        attachment = "framework-summary.json" if path.startswith("/export/") else None
        _send_response(
            handler,
            HTTPStatus.OK,
            body,
            "application/json; charset=utf-8",
            attachment=attachment,
        )
        return
    if path == "/api/health":
        body = json.dumps(dashboard.health(), indent=2, sort_keys=True).encode("utf-8")
        _send_response(handler, HTTPStatus.OK, body, "application/json; charset=utf-8")
        return
    if path == "/api/metrics":
        body = json.dumps(dashboard.metrics(), indent=2, sort_keys=True).encode("utf-8")
        _send_response(handler, HTTPStatus.OK, body, "application/json; charset=utf-8")
        return
    if path == "/api/energy":
        body = json.dumps(
            dashboard.framework.energy.report(), indent=2, sort_keys=True
        ).encode("utf-8")
        _send_response(handler, HTTPStatus.OK, body, "application/json; charset=utf-8")
        return
    if path == "/export/metrics.csv":
        body = dashboard.metrics_csv().encode("utf-8")
        _send_response(
            handler, HTTPStatus.OK, body, "text/csv; charset=utf-8",
            attachment="framework-metrics.csv",
        )
        return
    if path == "/export/energy.csv":
        body = dashboard.energy_csv().encode("utf-8")
        _send_response(
            handler, HTTPStatus.OK, body, "text/csv; charset=utf-8",
            attachment="energy-scenarios.csv",
        )
        return
    _send_response(
        handler,
        HTTPStatus.NOT_FOUND,
        b"Not found\n",
        "text/plain; charset=utf-8",
    )
