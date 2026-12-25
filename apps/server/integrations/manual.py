from .base import Adapter


class ManualChannel(Adapter):
    """The person acts in the official channel and brings back the proof."""

    def __init__(self):
        super().__init__(
            name="manual",
            provider="Canal oficial operado por una persona",
            mode="manual",
            capabilities=["preparar", "exportar soporte", "registrar evidencia", "conciliar"],
            requirements="Ninguno. Funciona sin internet.",
            formats="PDF, XLSX, CSV",
            limitations="Cauce no transmite, no firma y no mueve dinero. Registra lo que ya ocurrió con su comprobante.",
        )
