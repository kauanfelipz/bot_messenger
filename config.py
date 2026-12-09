
import os
from dotenv import load_dotenv

load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

GEMINI_MODEL = os.getenv("GEMINI_MODEL") or "gemini-3.1-flash-lite"
GEMINI_AUDIO_MODEL = os.getenv("GEMINI_AUDIO_MODEL", "").strip() or "gemini-2.5-flash"
ATENDER_AUDIO_MESSENGER = os.getenv("ATENDER_AUDIO_MESSENGER", "").strip().casefold() in {
    "1", "true", "sim", "s", "yes",
}
WHATSAPP_LOJA = os.getenv("WHATSAPP", "").strip()
ENDERECO_LOJA = os.getenv("ENDERECO", "").strip()
AUTO_ENVIAR_RESPOSTAS = (os.getenv("AUTO_ENVIAR_RESPOSTAS", "false").strip().casefold() in {"1", "true", "sim", "s", "yes"})
DESCONTO_PIX_DINHEIRO_PERCENTUAL = os.getenv(
    "DESCONTO_PIX_DINHEIRO_PERCENTUAL", "5"
).strip() or "5"
VALOR_ALVO_PARCELA_CARTAO = os.getenv(
    "VALOR_ALVO_PARCELA_CARTAO", "100"
).strip() or "100"
MAX_PARCELAS_SEM_JUROS = os.getenv(
    "MAX_PARCELAS_SEM_JUROS", "12"
).strip() or "12"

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
