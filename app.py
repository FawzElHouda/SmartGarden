"""Local server for the smart garden multi-agent Edge simulator."""

from __future__ import annotations

import json
import os
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from garden_multiagent.engine import GardenEngine, InputError
from garden_multiagent.llm_client import OllamaClient, load_llm_env
from garden_multiagent.mqtt_adapter import MqttAdapter, load_mqtt_env

ROOT = Path(__file__).resolve().parent
load_mqtt_env(ROOT / "mqtt.env")
load_llm_env(ROOT / "llm.env")
HOST = os.environ.get("EDGE_HOST", "127.0.0.1")
PORT = int(os.environ.get("EDGE_PORT", "8765"))
GARDEN_ENGINE = GardenEngine(llm_client=OllamaClient())
MQTT_ADAPTER = MqttAdapter(GARDEN_ENGINE)


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def log_message(self, fmt: str, *args) -> None:
        print("[jardin-edge] " + fmt % args)

    def send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        if urlparse(self.path).path != "/api/garden/simulate":
            self.send_error(404, "API inconnue")
            return
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
            if content_length <= 0 or content_length > 4096:
                self.send_json(413, {"error": "Taille JSON invalide (maximum 4 Ko)."})
                return
            payload = json.loads(self.rfile.read(content_length).decode("utf-8"))
            result = GARDEN_ENGINE.run_cycle(payload)
            MQTT_ADAPTER.publish_result(result)
            self.send_json(200, result)
        except (UnicodeDecodeError, json.JSONDecodeError):
            self.send_json(400, {"error": "JSON invalide."})
        except InputError as error:
            self.send_json(400, {"error": str(error)})

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/garden/health":
            self.send_json(200, {
                "status": "ok",
                "service": "garden-edge",
                "metrics": GARDEN_ENGINE.metrics(),
                "llm": GARDEN_ENGINE.llm_status(),
                "mqtt": MQTT_ADAPTER.status(),
            })
            return
        if path == "/api/garden/metrics":
            self.send_json(200, GARDEN_ENGINE.metrics())
            return
        if path == "/":
            self.send_response(302)
            self.send_header("Location", "/edge-multiagent-demo/")
            self.end_headers()
            return
        super().do_GET()


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    MQTT_ADAPTER.start()
    if HOST in {"0.0.0.0", "::"}:
        print(f"Jardin intelligent Edge en écoute sur le réseau, port {PORT}.")
    else:
        print(f"Jardin intelligent Edge : http://{HOST}:{PORT}/edge-multiagent-demo/")
    if MQTT_ADAPTER.enabled:
        print(f"MQTT activé : {MQTT_ADAPTER.host}:{MQTT_ADAPTER.port}")
    else:
        print("MQTT désactivé : les capteurs virtuels restent disponibles.")
    if GARDEN_ENGINE.llm_client.enabled:
        print(
            f"LLM local activé : Ollama {GARDEN_ENGINE.llm_client.model} "
            f"({GARDEN_ENGINE.llm_client.base_url})."
        )
        print("Si Ollama ou le modèle est absent, les agents affichent leur secours par règles.")
    else:
        print("LLM désactivé : les agents utilisent les règles de secours.")
    print("Garde cette fenêtre ouverte. Ctrl+C arrête le serveur.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nArrêt du simulateur de jardin.")
    finally:
        MQTT_ADAPTER.stop()
        server.server_close()


if __name__ == "__main__":
    main()
