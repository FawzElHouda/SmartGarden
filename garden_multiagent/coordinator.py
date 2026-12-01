"""Coordinator that arbitrates specialist proposals and protects plants."""


class GardenCoordinator:
    name = "Coordinateur"

    def decide(self, sensors: dict, proposals: dict) -> dict:
        irrigation = proposals["Irrigation"]["proposal"]
        climate = proposals["Climat"]["proposal"]
        water = proposals["Gestion de l’eau"]["proposal"]

        actions = {
            # This hard guard remains outside the LLM so it cannot run the pump
            # when the reservoir is critically low or rain is detected.
            "pump": (
                irrigation["request_pump"]
                and sensors["soil_moisture"] < 35
                and water["allow_pump"]
                and sensors["water_reserve"] >= 10
                and not sensors["rain"]
            ),
            "fan": climate["ventilate"] or sensors["temperature_c"] >= 40,
            "grow_light": climate["grow_light"],
        }
        reasons = []
        if actions["pump"]:
            reasons.append(f"sol sec ({sensors['soil_moisture']:g} %) : irrigation autorisée")
        elif sensors["rain"] and irrigation["request_pump"]:
            reasons.append("pluie détectée : irrigation suspendue")
        elif irrigation["request_pump"] and not water["allow_pump"]:
            reasons.append(
                "réserve sous 10 % : pompe bloquée"
                if sensors["water_reserve"] < 10
                else "agent eau : arrosage déconseillé"
            )
        else:
            reasons.append(f"sol assez humide ({sensors['soil_moisture']:g} %)")

        if actions["fan"]:
            reasons.append(f"canicule ({sensors['temperature_c']:g} °C) : ventilation activée")
        if actions["grow_light"]:
            reasons.append(f"faible lumière ({sensors['light_lux']:g} lux) : lampe activée")
        if water["low_reserve"]:
            reasons.append(f"réserve d’eau faible ({sensors['water_reserve']:g} %)")
        if not actions["fan"] and not actions["grow_light"]:
            reasons.append("température et lumière adaptées")
        return {"actions": actions, "reason": "; ".join(reasons) + "."}
