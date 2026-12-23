from __future__ import annotations


class ContractError(ValueError):
    """Error estructural de los contratos compartidos.

    El código es estable y en minúsculas/mayúsculas según ``UPPER_SNAKE``
    para que los subsistemas que consumen ``mason.contracts`` puedan
    convertirlo en sus propios diagnósticos sin depender de este paquete.
    """

    def __init__(self, code: str, message: str, *, field: str | None = None) -> None:
        self.code = code
        self.message = message
        self.field = field
        location = f" ({field})" if field else ""
        super().__init__(f"{code}{location}: {message}")
