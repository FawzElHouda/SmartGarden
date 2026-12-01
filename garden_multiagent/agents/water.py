"""LLM specialist that protects the greenhouse water reserve."""

from ..llm_client import OllamaError


DECISION_SCHEMA = {
    "type": "object",
    "properties": {
        "allow_pump": {"type": "boolean"},
        "low_reserve": {"type": "boolean"},
        "reason": {"type": "string"},
    },
    "required": ["allow_pump", "low_reserve", "reason"],
    "additionalProperties": False,
}

SYSTEM_PROMPT = (
    "Tu es l’agent IA spécialisé dans la réserve d’eau d’une serre. Sous 10 %, "
    "interdis toujours la pompe. De 10 % inclus à 20 % exclus, autorise la pompe "
    "mais signale que la réserve est faible. À partir de 20 %, autorise la pompe "
    "et signale que la réserve est suffisante. Applique exactement ces seuils à "
    "water_reserve ; n’invente pas une économie d’eau lorsque la réserve est à "
    "20 % ou plus. La pluie est gérée par le coordinateur. "
    "Réponds en français avec un motif bref et uniquement selon le JSON imposé."
)


class WaterAgent:
    name = "Gestion de l’eau"

    def __init__(self, llm_client=None) -> None:
        self.llm_client = llm_client

    def evaluate(self, sensors: dict) -> dict:
        reserve = sensors["water_reserve"]
        llm_error = None
        model_proposal = None
        try:
            if self.llm_client is None:
                raise OllamaError("client LLM non configuré")
            decision = self.llm_client.generate_json(SYSTEM_PROMPT, sensors, DECISION_SCHEMA)
            if (
                type(decision.get("allow_pump")) is not bool
                or type(decision.get("low_reserve")) is not bool
                or not isinstance(decision.get("reason"), str)
            ):
                raise OllamaError("réponse Gestion de l’eau incomplète")
            model_proposal = {
                "allow_pump": decision["allow_pump"],
                "low_reserve": decision["low_reserve"],
            }
            # Keep decisions consistent with the explicit reserve thresholds even
            # if the small local model proposes a contradictory boolean.
            allow_pump = reserve >= 10
            low = reserve < 20
            llm_used = True
        except OllamaError as error:
            llm_error = str(error)
            allow_pump = reserve >= 10
            low = reserve < 20
            llm_used = False

        blocked = not allow_pump
        if reserve < 10:
            reason = "réserve critique : pompe bloquée"
        elif low:
            reason = "réserve faible : arrosage autorisé avec prudence"
        else:
            reason = "réserve suffisante"
        expected = {"allow_pump": allow_pump, "low_reserve": low}
        corrected = llm_used and model_proposal != expected
        if corrected:
            status = f"Seuil Edge appliqué : {'pompe bloquée' if blocked else 'réserve suffisante' if not low else 'réserve faible'}"
            reason = f"Proposition LLM corrigée par le seuil local : {reason}"
        elif llm_used:
            status = "LLM confirmé : " + ("pompe bloquée" if blocked else "réserve faible" if low else "réserve suffisante")
        else:
            status = "Règles Edge : " + ("pompe bloquée" if blocked else "réserve faible" if low else "réserve suffisante")
        return {
            "proposal": {"allow_pump": allow_pump, "low_reserve": low},
            "llm_proposal": model_proposal,
            "active": low,
            "status": status,
            "message": f"réserve à {reserve:g} % : {reason}",
            "llm_used": llm_used,
            "llm_error": llm_error,
        }
