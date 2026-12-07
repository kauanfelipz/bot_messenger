
import json

from google import genai
from google.genai import types, errors

from config import (
    GEMINI_API_KEY,
    GEMINI_MODEL,
    ENDERECO_LOJA,
    PONTO_REFERENCIA,
    RESPONSAVEIS_RETIRADA,
    WHATSAPP_LOJA
)
from products.catalog import listar_catalogo


class IAIndisponivelError(Exception):
    """Erro temporário após esgotar as tentativas da IA."""
    pass


client = genai.Client(
    api_key=GEMINI_API_KEY,
    http_options=types.HttpOptions(
        retry_options=types.HttpRetryOptions(
            attempts=3,
            initial_delay=1.0,
            max_delay=6.0,
            exp_base=2.0,
            jitter=1.0,
            http_status_codes=[
                408, 429, 500, 502, 503, 504, 529
            ]
        )
    )
)


def obter_catalogo():
    produtos = listar_catalogo()

    catalogo = []

    for p in produtos:
        catalogo.append({
            "nome": p["nome"],
            "categoria": p["categoria"],
            "descricao": p["descricao"],
            "condicao": p["condicao"],
            "preco": p["preco"],
            "estoque": p["estoque"],
            "garantia": p["garantia"],
            "pagamento": p["pagamento"],
            "entrega": p["entrega"]
        })

    return catalogo



def gerar_resposta(mensagem, historico=None):

    if not mensagem or not mensagem.strip():
        raise ValueError("Mensagem vazia.")

    produtos = obter_catalogo()

    if not produtos:
        return "No momento não temos produtos cadastrados."

    import json

    catalogo_json = json.dumps(
        produtos,
        ensure_ascii=False,
        indent=2
    )

    # Recupera as últimas mensagens da conversa
    historico = historico or []

    historico_texto = ""

    for item in historico[-12:]:
        papel = (
            "Cliente"
            if item["role"] == "user"
            else "Vendedor"
        )

        historico_texto += (
            f"{papel}: {item['text']}\n"
        )

    dados_loja = f"""
    ENDEREÇO: {ENDERECO_LOJA or "Não cadastrado"}
    PONTO DE REFERÊNCIA: {PONTO_REFERENCIA or "Não cadastrado"}
    RESPONSÁVEIS PELA RETIRADA: {RESPONSAVEIS_RETIRADA}
    WHATSAPP DA LOJA: {WHATSAPP_LOJA or "Não cadastrado"}
    LINK DO WHATSAPP: {
        f"https://wa.me/{WHATSAPP_LOJA}"
        if WHATSAPP_LOJA else "Não cadastrado"
    }
"""

    instrucoes = """
    Você é um vendedor experiente de uma loja brasileira.

    Seu objetivo é atender, negociar e conduzir o cliente
    até a conclusão da compra.

    PERSONALIDADE:

    - Seja direto, simpático e natural.
    - Use português brasileiro informal e profissional.
    - Respostas curtas, geralmente de uma ou duas frases.
    - Não faça apresentações comerciais.
    - Não cumprimente repetidamente.
    - Não termine todas as respostas com perguntas.

    CONTATO WHATSAPP:
    - O 55 que antecede o numero é pra ser colocado apenas nos links, quando for mandar apenas o numero retira o 55 e deixa só o DDD
    - Informe o WhatsApp da loja quando o cliente solicitar.
    - Quando fizer sentido, ofereça a possibilidade de continuar
    o atendimento pelo WhatsApp.
    - Não insista para o cliente sair do Messenger.
    - Nunca invente números de telefone.

    CONDUÇÃO DA VENDA:

    1. Entenda o que o cliente procura.
    2. Apresente o produto, preço e condições cadastradas.
    3. Quando demonstrar interesse, conduza para a compra.
    4. Faça perguntas objetivas quando realmente necessário.
    5. Quando o cliente aceitar uma proposta, avance
       para a próxima etapa.
    6. Nunca faça novamente uma pergunta que o cliente
       já respondeu.
    7. Não repita o preço se ele já foi informado,
       a menos que o cliente pergunte novamente.

    REGRA FUNDAMENTAL DE NEGOCIAÇÃO:

    Considere sempre o histórico da conversa.

    Quando você perguntar:
    "Posso separar o seu produto?"

    E o cliente responder:
    "Sim", "Pode", "Claro" ou equivalente,

    NÃO pergunte novamente se pode separar.

    Avance diretamente para as instruções de retirada.

    Responda naturalmente, seguindo este exemplo:

    "Perfeito! Você pode retirar na [ENDEREÇO].
    Procure por Kauan ou Danilo."

    Utilize o endereço e a referência cadastrados.

    Se o endereço não estiver cadastrado, não invente.
    Informe que ainda precisa confirmar a localização.

    IMPORTANTE:
    Não afirme que o produto já foi fisicamente separado
    ou reservado se nenhuma pessoa confirmou essa ação.

    REGRAS SOBRE PRODUTOS:

    - Consulte o catálogo.
    - Nunca invente preço, estoque ou características.
    - Diferencie produtos novos e usados.
    - Não invente descontos.
    - Nunca revele o preço mínimo interno.
    - Se não souber uma informação, seja transparente.
    - Não prometa entregas ou condições não cadastradas.

    Seu objetivo é facilitar a compra, não prolongar
    desnecessariamente a conversa.
    """

    entrada = f"""
    DADOS DA LOJA:
    {dados_loja}

    CATÁLOGO:
    {catalogo_json}

    HISTÓRICO DA CONVERSA:
    {historico_texto}

    MENSAGEM ATUAL DO CLIENTE:
    {mensagem}

    Responda considerando toda a conversa e avance
    naturalmente para a próxima etapa da venda.
    """

    try:
        resposta = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=entrada,
            config=types.GenerateContentConfig(
                system_instruction=instrucoes,
                temperature=0.3,
                max_output_tokens=180
            )
        )

    except errors.APIError as erro:

        codigo = getattr(erro, "code", None)

        try:
            codigo = int(codigo)
        except (TypeError, ValueError):
            codigo = None

        if codigo in [408, 429, 500, 502, 503, 504, 529]:

            if codigo == 429:
                mensagem_erro = (
                    "A IA atingiu um limite temporário de utilização. "
                    "Aguarde um pouco e tente novamente."
                )
            else:
                mensagem_erro = (
                    "Estou com uma instabilidade temporária no atendimento. "
                    "Pode me chamar novamente em alguns instantes?"
                )

            raise IAIndisponivelError(mensagem_erro) from erro

        raise

    if not resposta.text:
        raise RuntimeError("A IA não retornou uma resposta.")

    return resposta.text.strip()

