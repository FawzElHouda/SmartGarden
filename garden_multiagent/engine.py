"""Run garden agents locally at the Edge and collect per-agent performance."""

from __future__ import annotations

import math
import threading
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter

from .agents.climate import ClimateAgent
from .agents.irrigation import IrrigationAgent
from .agents.water import WaterAgent
from .coordinator import GardenCoordinator
from .llm_client import OllamaClient


LIMITS = {
    "soil_moisture": (0, 100),
    "temperature_c": (10, 45),
    "light_lux": (0, 30000),
    "water_reserve": (0, 100),
}


class InputError(ValueError):
    pass


class GardenEngine:
    def __init__(self, llm_client: OllamaClient | None = None) -> None:
        self.llm_client = llm_client or OllamaClient()
        self.agents = (
            IrrigationAgent(self.llm_client),
            ClimateAgent(self.llm_client),
            WaterAgent(self.llm_client),
        )
        self.coordinator = GardenCoordinator()
        self._lock = threading.Lock()
        self._cycle_lock = threading.Lock()
        self._cycles = 0
        self._agent_stats = {
            agent.name: {
                "calls": 0,
                "interventions": 0,
                "latency_total_ms": 0.0,
                "llm_calls": 0,
                "llm_successes": 0,
            }
            for agent in self.agents
        }
        self._coordinator_latency_total_ms = 0.0
        self._last_llm_summary = {
            "successful_agents": None,
            "total_agents": len(self.agents),
            "fallback_agents": [],
            "errors": [],
        }

    @staticmethod
    def validate(payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise InputError("Le corps doit être un objet JSON.")
        sensors = {}
        for key, (minimum, maximum) in LIMITS.items():
            value = payload.get(key)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise InputError(f"La mesure {key} doit être un nombre.")
            if not minimum <= value <= maximum:
                raise InputError(f"La mesure {key} doit être comprise entre {minimum} et {maximum}.")
            sensors[key] = float(value)
        rain = payload.get("rain", False)
        if not isinstance(rain, bool):
            raise InputError("La mesure rain doit être un booléen.")
        sensors["rain"] = rain
        return sensors

    def metrics(self) -> dict:
        with self._lock:
            cycles = self._cycles
            agent_rows = {}
            for name, stats in self._agent_stats.items():
                calls = stats["calls"]
                agent_rows[name] = {
                    "calls": calls,
                    "interventions": stats["interventions"],
                    "intervention_rate": round(stats["interventions"] / calls * 100, 1) if calls else 0.0,
                    "average_latency_ms": round(stats["latency_total_ms"] / calls, 4) if calls else 0.0,
                    "llm_calls": stats["llm_calls"],
                    "llm_successes": stats["llm_successes"],
                    "llm_success_rate": round(stats["llm_successes"] / stats["llm_calls"] * 100, 1)
                    if stats["llm_calls"] else 0.0,
                }
            coordinator_average = round(self._coordinator_latency_total_ms / cycles, 4) if cycles else 0.0
        return {"cycles": cycles, "messages": cycles * 6, "agents": agent_rows, "coordinator_average_latency_ms": coordinator_average}

    def llm_status(self) -> dict:
        with self._lock:
            last_cycle = dict(self._last_llm_summary)
        return {**self.llm_client.status(), **last_cycle}

    def run_cycle(self, payload: dict) -> dict:
        # Serialize separate browser/MQTT cycles while evaluating the three specialists together.
        with self._cycle_lock:
            return self._run_cycle(payload)

    def _run_cycle(self, payload: dict) -> dict:
        sensors = self.validate(payload)
        results = {}
        proposals = {}

        def evaluate_agent(agent):
            started = perf_counter()
            result = agent.evaluate(sensors)
            elapsed_ms = (perf_counter() - started) * 1000
            result["latency_ms"] = round(elapsed_ms, 4)
            return agent, result, elapsed_ms

        # Each specialist sends its own role-specific prompt to the local LLM.
        with ThreadPoolExecutor(max_workers=len(self.agents), thread_name_prefix="jardin-agent") as pool:
            agent_runs = list(pool.map(evaluate_agent, self.agents))

        for agent, result, elapsed_ms in agent_runs:
            results[agent.name] = result
            proposals[agent.name] = result
            with self._lock:
                stats = self._agent_stats[agent.name]
                stats["calls"] += 1
                stats["interventions"] += int(result["active"])
                stats["latency_total_ms"] += elapsed_ms
                stats["llm_calls"] += int(self.llm_client.enabled)
                stats["llm_successes"] += int(result["llm_used"])

        started = perf_counter()
        decision = self.coordinator.decide(sensors, proposals)
        coordinator_latency = (perf_counter() - started) * 1000
        with self._lock:
            self._cycles += 1
            self._coordinator_latency_total_ms += coordinator_latency
            errors = [
                f"{name} : {value['llm_error']}"
                for name, value in results.items()
                if value.get("llm_error")
            ]
            self._last_llm_summary = {
                "successful_agents": sum(bool(value["llm_used"]) for value in results.values()),
                "total_agents": len(self.agents),
                "fallback_agents": [name for name, value in results.items() if not value["llm_used"]],
                "errors": errors,
            }

        messages = [
            {"from": "Capteurs", "to": "Edge", "text": self._sensor_summary(sensors)},
            {"from": "Edge", "to": "Agents", "text": "mesures vérifiées et diffusées aux trois agents"},
        ]
        for agent in self.agents:
            messages.append({"from": agent.name, "to": "Coordinateur", "text": results[agent.name]["message"]})
        messages.append({"from": "Coordinateur", "to": "Équipements", "text": decision["reason"]})
        return {
            "sensors": sensors,
            "agents": results,
            "llm": self.llm_status(),
            "actions": decision["actions"],
            "reason": decision["reason"],
            "messages": messages,
            "metrics": self.metrics(),
            "coordinator_latency_ms": round(coordinator_latency, 4),
        }

    @staticmethod
    def _sensor_summary(sensors: dict) -> str:
        rain = "oui" if sensors["rain"] else "non"
        return (
            f"sol {sensors['soil_moisture']:g} % · température {sensors['temperature_c']:g} °C · "
            f"lumière {sensors['light_lux']:g} lux · réserve {sensors['water_reserve']:g} % · pluie {rain}"
        )
