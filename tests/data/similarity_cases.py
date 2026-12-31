"""Synthetic pairs. Keep the held-out labels independent from threshold tuning."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Pair:
    name: str
    left: str
    right: str
    duplicate: bool | None
    leakage: bool
    preserve: bool
    split: str = "test"


BASE = ("El archivo municipal abre sus puertas cada lunes y viernes durante todo el año "
        "para que los lectores puedan consultar los mapas históricos de la comarca. "
        "Los visitantes deben devolver el material antes del cierre de la sala de lectura. "
        "La cuota de acceso es de 150 euros por temporada. "
        "El personal puede reservar mesas junto a la ventana para visitantes con cita previa.")
CJK = "夏天的早晨图书馆打开大门读者们安静地走进阅览室在靠窗的位置阅读昨天送来的书籍和本周最新的报纸杂志享受一段美好的时光"
QUOTE = "«El agua vuelve a su cauce cuando se retiran las piedras del río»"
DEV = ("Los pescadores prepararon las redes y los remos al amanecer. La tripulación partió "
       "rumbo al sur con provisiones para varios días y encontró buen tiempo en altamar.")
CASES = (
    Pair("header", "Boletín norte\n" + DEV, "Edición revisada\n" + DEV, True, True, True, "dev"),
    Pair("control", DEV, "Las semillas de calabaza germinan en otoño en la huerta del abuelo.", False, False, True, "dev"),
    Pair("translation", BASE, "The municipal archive opens every Monday and Friday so that readers "
         "can consult the historical maps of the region and return them before closing.", False, False, True),
    Pair("quote", "La historia de la presa comienza en primavera junto al bosque.\n" + QUOTE,
         "Una poeta recuerda el viaje que hizo a pie desde las montañas.\n" + QUOTE, False, False, True),
    Pair("cjk", CJK, "新版" + CJK, True, True, True),
    Pair("negation", BASE, BASE.replace("puede reservar", "no puede reservar"), None, True, True),
    Pair("amount", BASE, BASE.replace("150", "180"), None, True, True),
    Pair("short", "Dónde", "Cuando", None, False, True),
    Pair("edition", BASE, BASE.replace("municipal", "local"), True, True, True),
    Pair("passage", BASE, BASE + "\n" + " ".join(f"nota{n}" for n in range(120)), False, True, True),
)
