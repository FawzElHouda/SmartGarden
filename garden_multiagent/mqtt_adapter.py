"""Optional MQTT bridge for real garden sensors and Home Assistant discovery."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any


def load_mqtt_env(path: Path) -> None:
    """Load MQTT_KEY=value settings without overriding shell environment values."""
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("\"'")
        if key.startswith("MQTT_") and key:
            os.environ.setdefault(key, value)


def _enabled(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


class MqttAdapter:
    """Receive sensor JSON, run the agents and publish states to MQTT."""

    def __init__(self, engine: Any) -> None:
        self.engine = engine
        self.enabled = _enabled(os.environ.get("MQTT_ENABLED"))
        self.host = os.environ.get("MQTT_HOST", "127.0.0.1").strip()
        self.port = self._read_port(os.environ.get("MQTT_PORT", "1883"))
        self.username = os.environ.get("MQTT_USERNAME", "")
        self.password = os.environ.get("MQTT_PASSWORD", "")
        self.client_id = os.environ.get("MQTT_CLIENT_ID", "jardin-edge").strip() or "jardin-edge"
        self.sensor_topic = os.environ.get("MQTT_SENSOR_TOPIC", "jardin/serre/capteurs").strip(" /")
        self.state_topic = os.environ.get("MQTT_STATE_TOPIC", "jardin/serre/etat").strip(" /")
        self.availability_topic = os.environ.get("MQTT_AVAILABILITY_TOPIC", "jardin/serre/disponibilite").strip(" /")
        self.discovery_prefix = os.environ.get("MQTT_DISCOVERY_PREFIX", "homeassistant").strip(" /")
        self.tls_enabled = _enabled(os.environ.get("MQTT_TLS"))
        self._client: Any = None
        self._connected = False
        self._error: str | None = None
        self._lock = threading.Lock()
        self._last_state: str | None = None
        self._latest_state: dict | None = None
        self._last_source: str | None = None
        self._revision = 0
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    @staticmethod
    def _read_port(value: str) -> int:
        try:
            port = int(value)
        except ValueError:
            return 1883
        return port if 1 <= port <= 65535 else 1883

    def status(self) -> dict:
        with self._lock:
            connected = self._connected
            error = self._error
            latest_state = self._latest_state
            source = self._last_source
            revision = self._revision
        return {
            "enabled": self.enabled,
            "connected": connected,
            "host": self.host,
            "port": self.port,
            "sensor_topic": self.sensor_topic,
            "state_topic": self.state_topic,
            "discovery_prefix": self.discovery_prefix,
            "tls": self.tls_enabled,
            "error": error,
            "last_source": source,
            "revision": revision,
            "latest_state": latest_state,
        }

    def start(self) -> None:
        if not self.enabled:
            return
        if not all((self.host, self.sensor_topic, self.state_topic, self.availability_topic, self.discovery_prefix)):
            self._set_error("MQTT_HOST, les topics et le préfixe Home Assistant sont requis.")
            return
        if len({self.sensor_topic, self.state_topic, self.availability_topic}) != 3:
            self._set_error("Les topics capteurs, état et disponibilité doivent être différents.")
            return
        try:
            import paho.mqtt.client as mqtt
        except ImportError:
            self._set_error("Paho MQTT absent. Installe requirements-mqtt.txt puis redémarre.")
            return

        try:
            client = mqtt.Client(
                mqtt.CallbackAPIVersion.VERSION2,
                client_id=self.client_id,
                protocol=mqtt.MQTTv311,
            )
            if self.username:
                client.username_pw_set(self.username, self.password or None)
            if self.tls_enabled:
                client.tls_set()
            client.will_set(self.availability_topic, payload="offline", qos=1, retain=True)
            client.on_connect = self._on_connect
            client.on_connect_fail = self._on_connect_fail
            client.on_disconnect = self._on_disconnect
            client.on_message = self._on_message
            client.connect_timeout = 5
            self._client = client
            self._stop_event.clear()
            self._set_error("Connexion au broker MQTT en cours…")
            self._thread = threading.Thread(
                target=self._network_loop,
                args=(client,),
                name="jardin-mqtt",
                daemon=True,
            )
            self._thread.start()
        except Exception as error:  # Broker or library setup errors must not stop simulation.
            self._set_error(f"Connexion MQTT impossible : {error}")
            print(f"[mqtt] {self._error}")

    def stop(self) -> None:
        client = self._client
        if client is None:
            return
        self._stop_event.set()
        try:
            if self._connected:
                info = client.publish(self.availability_topic, payload="offline", qos=1, retain=True)
                info.wait_for_publish(timeout=1)
            client.disconnect()
            if self._thread is not None:
                self._thread.join(timeout=4)
        except Exception as error:
            print(f"[mqtt] Arrêt MQTT : {error}")
        finally:
            with self._lock:
                self._connected = False
            self._client = None
            self._thread = None

    def _network_loop(self, client: Any) -> None:
        while not self._stop_event.is_set():
            try:
                client.connect(self.host, self.port, keepalive=45)
                if self._stop_event.is_set():
                    client.disconnect()
                    return
                client.loop_forever()
            except Exception as error:
                if not self._stop_event.is_set():
                    self._set_error(f"Connexion MQTT impossible : {error}")
                    print(f"[mqtt] {self._error}")
            if not self._stop_event.wait(4):
                continue

    def _set_error(self, message: str | None) -> None:
        with self._lock:
            self._error = message

    def _on_connect(self, client: Any, userdata: Any, flags: Any, reason_code: Any, properties: Any) -> None:
        if reason_code != 0:
            with self._lock:
                self._connected = False
                self._error = f"Le broker a refusé la connexion : {reason_code}"
            print(f"[mqtt] {self._error}")
            return

        with self._lock:
            self._connected = True
            self._error = None
        client.subscribe(self.sensor_topic, qos=1)
        client.subscribe(f"{self.discovery_prefix}/status", qos=0)
        client.publish(self.availability_topic, payload="online", qos=1, retain=True)
        self._publish_discovery(client)
        self._publish_last_state(client)
        print(f"[mqtt] Connecté à {self.host}:{self.port}, écoute {self.sensor_topic}")

    def _on_connect_fail(self, client: Any, userdata: Any) -> None:
        self._set_error(f"Broker MQTT inaccessible sur {self.host}:{self.port}.")

    def _on_disconnect(
        self,
        client: Any,
        userdata: Any,
        disconnect_flags: Any,
        reason_code: Any,
        properties: Any,
    ) -> None:
        with self._lock:
            self._connected = False
            self._error = None if reason_code == 0 else f"Broker MQTT déconnecté : {reason_code}"

    def _on_message(self, client: Any, userdata: Any, message: Any) -> None:
        if message.topic == f"{self.discovery_prefix}/status":
            if message.payload.decode("utf-8", errors="replace").strip().lower() == "online":
                self._publish_discovery(client)
                self._publish_last_state(client)
            return
        if message.topic != self.sensor_topic:
            return
        try:
            payload = json.loads(message.payload.decode("utf-8"))
            result = self.engine.run_cycle(payload)
            self.publish_result(result, source="mqtt")
            print("[mqtt] Cycle exécuté depuis les mesures réelles.")
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
            print(f"[mqtt] Mesure ignorée : {error}")

    def publish_result(self, result: dict, source: str = "simulation") -> None:
        state = {
            "sensors": result.get("sensors", {}),
            "actions": result.get("actions", {}),
            "reason": result.get("reason", ""),
            "llm": result.get("llm", {}),
            "agents": {
                name: {"active": value.get("active", False), "status": value.get("status", "")}
                for name, value in result.get("agents", {}).items()
            },
            "messages": result.get("messages", []),
            "metrics": result.get("metrics", {}),
        }
        encoded = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            self._last_state = encoded
            self._latest_state = state
            self._last_source = source
            self._revision += 1
            connected = self._connected
        if connected and self._client is not None:
            self._client.publish(self.state_topic, payload=encoded, qos=1, retain=True)

    def _publish_last_state(self, client: Any) -> None:
        with self._lock:
            encoded = self._last_state
        if encoded:
            client.publish(self.state_topic, payload=encoded, qos=1, retain=True)

    def _publish_discovery(self, client: Any) -> None:
        device = {
            "identifiers": ["jardin_edge_multiagent"],
            "name": "Jardin Edge",
            "manufacturer": "Prototype éducatif",
            "model": "Passerelle Python multi-agent",
            "sw_version": "1.0",
        }
        origin = {"name": "Jardin Edge multi-agent", "sw": "1.0"}
        common = {
            "state_topic": self.state_topic,
            "availability_topic": self.availability_topic,
            "payload_available": "online",
            "payload_not_available": "offline",
            "expire_after": 180,
            "device": device,
            "origin": origin,
        }
        sensors = [
            ("soil_moisture", "Humidité du sol", "{{ value_json.sensors.soil_moisture }}", {"unit_of_measurement": "%", "state_class": "measurement", "icon": "mdi:water-percent"}),
            ("temperature", "Température de la serre", "{{ value_json.sensors.temperature_c }}", {"device_class": "temperature", "unit_of_measurement": "°C", "state_class": "measurement"}),
            ("light", "Lumière de la serre", "{{ value_json.sensors.light_lux }}", {"device_class": "illuminance", "unit_of_measurement": "lx", "state_class": "measurement"}),
            ("water_reserve", "Réserve d’eau", "{{ value_json.sensors.water_reserve }}", {"unit_of_measurement": "%", "state_class": "measurement", "icon": "mdi:water"}),
        ]
        binary_sensors = [
            ("pump", "Pompe d’irrigation", "{{ 'ON' if value_json.actions.pump else 'OFF' }}", "mdi:water-pump"),
            ("fan", "Ventilation", "{{ 'ON' if value_json.actions.fan else 'OFF' }}", "mdi:fan"),
            ("grow_light", "Lampe horticole", "{{ 'ON' if value_json.actions.grow_light else 'OFF' }}", "mdi:lightbulb-on"),
        ]
        for object_id, name, template, options in sensors:
            self._publish_config(client, "sensor", object_id, {**common, "name": name, "value_template": template, **options})
        for object_id, name, template, icon in binary_sensors:
            config = {
                **common,
                "name": name,
                "value_template": template,
                "payload_on": "ON",
                "payload_off": "OFF",
                "icon": icon,
            }
            self._publish_config(client, "binary_sensor", object_id, config)

    def _publish_config(self, client: Any, component: str, object_id: str, config: dict) -> None:
        config = {"unique_id": f"jardin_edge_{object_id}", **config}
        topic = f"{self.discovery_prefix}/{component}/jardin_edge/{object_id}/config"
        client.publish(topic, payload=json.dumps(config, ensure_ascii=False), qos=1, retain=True)



