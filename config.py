
import os
from dotenv import load_dotenv

load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

GEMINI_MODEL = os.getenv("GEMINI_MODEL") or "gemini-3.1-flash-lite"
WHATSAPP_LOJA = os.getenv("WHATSAPP", "").strip()
ENDERECO_LOJA = os.getenv("ENDERECO", "").strip()
AUTO_ENVIAR_RESPOSTAS = (os.getenv("AUTO_ENVIAR_RESPOSTAS", "false").strip().casefold() in {"1", "true", "sim", "s", "yes"})

PONTO_REFERENCIA = os.getenv(
    "REFERENCIA", ""
).strip()

RESPONSAVEIS_RETIRADA = os.getenv(
    "RESPONSAVEIS_RETIRADA", "Kauan ou Danilo"
).strip()

def validar_configuracao() -> None:
    """Valida configurações somente quando uma chamada externa for necessária."""
    if not GEMINI_API_KEY:
        raise RuntimeError(
            "Chave GEMINI_API_KEY não encontrada no arquivo .env. "
            "Use o modo de testes com um mock ou configure a chave antes de chamar a IA."
        )
