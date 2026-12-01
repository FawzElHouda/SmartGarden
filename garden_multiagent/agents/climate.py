"""LLM specialist that manages greenhouse temperature and plant lighting."""

from ..llm_client import OllamaError


DECISION_SCHEMA = {
    "type": "object",
    "properties": {
        "ventilate": {"type": "boolean"},
        "grow_light": {"type": "boolean"},
        "reason": {"type": "string"},
    },
    "required": ["ventilate", "grow_light", "reason"],
    "additionalProperties": False,
}

SYSTEM_PROMPT = (
    "Tu es l’agent IA spécialisé dans le climat d’une serre. Active la ventilation "
    "à partir de 30 °C. Active la lampe horticole sous 2500 lux. Évalue les deux "
    "mesures indépendamment. Réponds en français avec un motif bref et uniquement "
    "selon le JSON imposé."
)


class ClimateAgent:
    name = "Climat"

    def __init__(self, llm_client=None) -> None:
        self.llm_client = llm_client

    def evaluate(self, sensors: dict) -> dict:
        llm_error = None
        model_reason = ""
        model_proposal = None
        try:
            if self.llm_client is None:
                raise OllamaError("client LLM non configuré")
            decision = self.llm_client.generate_json(SYSTEM_PROMPT, sensors, DECISION_SCHEMA)
            if (
                type(decision.get("ventilate")) is not bool
                or type(decision.get("grow_light")) is not bool
                or not isinstance(decision.get("reason"), str)
            ):
                raise OllamaError("réponse Climat incomplète")
            model_proposal = {
                "ventilate": decision["ventilate"],
                "grow_light": decision["grow_light"],
            }
            model_reason = decision["reason"].strip()[:140]
            llm_used = True
        except OllamaError as error:
            llm_error = str(error)
            llm_used = False

        # The model may return valid JSON but still ignore a threshold. Keep the
        # virtual equipment tied to measurements, and expose any correction.
        ventilate = sensors["temperature_c"] >= 30
        grow_light = sensors["light_lux"] < 2500
        policy = {"ventilate": ventilate, "grow_light": grow_light}
        corrected = llm_used and model_proposal != policy
        if corrected:
            model_text = f"ventilation {'ON' if model_proposal['ventilate'] else 'OFF'} ; lampe {'ON' if model_proposal['grow_light'] else 'OFF'}"
            edge_text = f"ventilation {'ON' if ventilate else 'OFF'} ; lampe {'ON' if grow_light else 'OFF'}"
            status = f"Seuils Edge appliqués : {edge_text}"
            reason = (
                f"Proposition LLM ({model_text}) corrigée par les seuils locaux : "
                f"ventilation à partir de 30 °C, lampe sous 2500 lux."
            )
        elif llm_used:
            status = "LLM confirmé : " + ("action proposée" if ventilate or grow_light else "climat adapté")
            reason = model_reason or "seuils de température et de lumière respectés"
        else:
            needs = []
            if ventilate:
                needs.append("ventilation")
            if grow_light:
                needs.append("lampe horticole")
            status = "Règles Edge : " + ("action proposée" if needs else "climat adapté")
            reason = "demande " + " et ".join(needs) if needs else "température et lumière adaptées"

        active = ventilate or grow_light
        return {
            "proposal": {"ventilate": ventilate, "grow_light": grow_light},
            "llm_proposal": model_proposal,
            "active": active,
            "status": status,
            "message": reason,
            "llm_used": llm_used,
            "llm_error": llm_error,
        }
