
import os
from dotenv import load_dotenv
load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

GEMINI_MODEL = os.getenv(
    "GEMINI_MODEL",
    "gemini-3.1-flash-lite"
)
WHATSAPP_LOJA = os.getenv("WHATSAPP", "").strip()
ENDERECO_LOJA = os.getenv("ENDERECO", "").strip()

PONTO_REFERENCIA = os.getenv(
    "REFERENCIA", ""
).strip()

RESPONSAVEIS_RETIRADA = os.getenv(
    "RESPONSAVEIS_RETIRADA", "Kauan ou Danilo"
).strip()

if not GEMINI_API_KEY:
    raise RuntimeError(
        "Chave GEMINI_API_KEY não encontrada no arquivo .env"
    )
