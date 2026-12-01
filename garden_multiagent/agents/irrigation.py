"""LLM specialist that estimates when plants need irrigation."""

from ..llm_client import OllamaError


DECISION_SCHEMA = {
    "type": "object",
    "properties": {
        "request_pump": {"type": "boolean"},
        "reason": {"type": "string"},
    },
    "required": ["request_pump", "reason"],
    "additionalProperties": False,
}

SYSTEM_PROMPT = (
    "Tu es l’agent IA spécialisé uniquement en irrigation d’une serre. "
    "Tu reçois des mesures de capteurs validées. Demande la pompe si l’humidité "
    "du sol est inférieure à 35 %, sinon ne la demande pas. La pluie et la "
    "réserve d’eau seront vérifiées par le coordinateur et l’agent eau. "
    "Réponds en français avec un motif bref et uniquement selon le JSON imposé."
)


class IrrigationAgent:
    name = "Irrigation"

    def __init__(self, llm_client=None) -> None:
        self.llm_client = llm_client

    def evaluate(self, sensors: dict) -> dict:
        llm_error = None
        model_reason = ""
        model_request_pump = None
        try:
            if self.llm_client is None:
                raise OllamaError("client LLM non configuré")
            decision = self.llm_client.generate_json(SYSTEM_PROMPT, sensors, DECISION_SCHEMA)
            if type(decision.get("request_pump")) is not bool or not isinstance(decision.get("reason"), str):
                raise OllamaError("réponse Irrigation incomplète")
            model_request_pump = decision["request_pump"]
            model_reason = decision["reason"].strip()[:140]
            llm_used = True
        except OllamaError as error:
            llm_error = str(error)
            llm_used = False

        soil = sensors["soil_moisture"]
        # Keep the scenario outcome repeatable: the LLM proposes, while the local
        # Edge threshold decides whether the soil is dry enough to irrigate.
        request_pump = soil < 35
        corrected = llm_used and model_request_pump != request_pump
        if corrected:
            model_text = "demander la pompe" if model_request_pump else "laisser la pompe arrêtée"
            edge_text = "demande la pompe" if request_pump else "laisse la pompe arrêtée"
            status = f"Seuil Edge appliqué : {edge_text}"
            reason = f"Le LLM proposait de {model_text}; le seuil local à 35 % {edge_text} (sol {soil:g} %)."
        elif llm_used:
            status = "LLM confirmé : " + ("demande pompe" if request_pump else "pas de pompe")
            reason = model_reason or ("sol sec : demande de pompe" if request_pump else "humidité du sol suffisante")
        else:
            status = "Règles Edge : " + ("demande pompe" if request_pump else "pas de pompe")
            reason = "sol sec : demande de pompe" if request_pump else "humidité du sol suffisante"

        return {
            "proposal": {"request_pump": request_pump},
            "llm_proposal": {"request_pump": model_request_pump} if llm_used else None,
            "active": request_pump,
            "status": status,
            "message": reason,
            "llm_used": llm_used,
            "llm_error": llm_error,
        }
