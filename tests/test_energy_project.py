import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_reliability.energy_project import EnergyProjectAdapter
from ai_reliability.errors import IntegrationError, IntegrationUnavailable
from ai_reliability.events import EventBus
from ai_reliability.observability import Metrics
from ai_reliability.qualification import QualificationRunner, QualificationStatus
from ai_reliability.registry import AdapterRegistry


class EnergyProjectAdapterTests(unittest.TestCase):
    def test_missing_optional_project_is_blocked(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter = EnergyProjectAdapter(Path(directory) / "missing")
            with self.assertRaises(IntegrationUnavailable):
                adapter.simulate({"version": "1"})
            self.assertEqual(adapter.qualify().status, QualificationStatus.BLOCKED)

    def test_invalid_input_and_malformed_output_are_explicit(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "energy_sim"
            path.mkdir()
            (path / "v1.py").write_text("")
            adapter = EnergyProjectAdapter(directory)
            with self.assertRaises(ValueError):
                adapter.simulate({"load_kw": [float("nan")]})
            with patch("ai_reliability.energy_project.subprocess.run") as run:
                run.return_value.returncode = 0
                run.return_value.stdout = '{"version":"1","value":NaN}'
                with self.assertRaises(IntegrationError):
                    adapter.simulate({"load_kw": [1]})

    @unittest.skipUnless(os.environ.get("TEST_ENERGY_PROJECT_REPO"), "real energy checkout not configured")
    def test_real_project_interface_and_observability(self):
        metrics = Metrics()
        events = EventBus()
        observed = []
        events.subscribe("energy.simulation.completed", observed.append)
        adapter = EnergyProjectAdapter(os.environ["TEST_ENERGY_PROJECT_REPO"], metrics=metrics, events=events)
        self.assertEqual(adapter.qualify().status, QualificationStatus.ADVISORY)
        self.assertEqual(metrics.snapshot()["energy.simulation.successes"], 1)
        self.assertEqual(observed[0].payload["evidence_kind"], "simulation")
        measurements = {item.name: item.value for item in metrics.measurements()}
        self.assertEqual(measurements["energy.simulated.grid_import"], 1)
        self.assertEqual(measurements["energy.simulated.operating_cost"], 0.5)
        request = {
            "version": "1", "load_kw": [2], "renewable_kw": [1],
            "retrofit": {"load_reduction_fraction": 0, "renewable_scale": 1},
            "battery": {"capacity_kwh": 0, "initial_soc_kwh": 0, "minimum_soc_kwh": 0,
                        "max_charge_kw": 0, "max_discharge_kw": 0,
                        "charge_efficiency": 1, "discharge_efficiency": 1},
            "grid": {"max_import_kw": 2, "max_export_kw": 0},
            "costs": {"capital_cost": 0, "fixed_operating_cost_per_hour": 0,
                      "import_cost_per_kwh": 0.5, "export_credit_per_kwh": 0},
        }
        result = adapter.simulate(request, trace_id="synthetic-correlation")
        self.assertEqual(result["totals"]["grid_import_kwh"], 1)
        self.assertEqual(observed[-1].trace_id, "synthetic-correlation")
        with self.assertRaises(IntegrationError):
            adapter.simulate({"version": "1"})
        registry = AdapterRegistry()
        registry.register(adapter.name, adapter)
        report = QualificationRunner(registry).run()
        energy = next(item for item in report["integrations"] if item["name"] == adapter.name)
        self.assertEqual(energy["status"], "ADVISORY")
        self.assertEqual(report["qualification_status"], "BLOCKED")


if __name__ == "__main__":
    unittest.main()
