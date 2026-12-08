# Bot Messenger

Assistente de atendimento com catálogo, histórico de conversas, negociação,
Gemini e automação Playwright.

## Estado atual

O projeto agora possui um núcleo de atendimento testável sem navegador:

- mensagens recebidas com `external_id` e deduplicação persistente;
- estados `recebida`, `processando`, `processada` e `falha`;
- outbox transacional para respostas;
- retries manuais seguros no envio;
- leitura automática das mensagens pendentes visíveis ao abrir a conversa;
- modos `automatico`, `pausado`, `humano`, `aguardando_humano` e `encerrado`;
- SQLite em WAL com `busy_timeout`;
- migração compatível com o banco legado;
- auditoria de alterações de negociação;
- testes automatizados com mock da IA.
- escopo de anúncio: modelo específico ou coleção agrupada;
- preço, disponibilidade e condições de pagamento respondidos pelo banco antes da IA;
- bloqueio de respostas genéricas, catálogo fora do anúncio e exposição de
  preço mínimo interno.

O monitor do Marketplace varre automaticamente a caixa de conversas. Na
primeira varredura ele abre as conversas visíveis para atender mensagens que já
chegaram; depois reabre somente quando o preview da conversa muda. Em cada
abertura, lê o título do anúncio, importa o histórico e responde somente a
última mensagem do cliente que ficou depois da última resposta do vendedor.
Por segurança, somente conversas cujo preview indica uma mensagem com menos de
48 horas entram na fila; conversas sem horário interpretável também são
ignoradas.
Há pausas operacionais entre abrir, ler, preparar/enviar e trocar de conversa
para a página terminar de carregar cada atendimento antes de seguir para o
próximo.
Com `AUTO_ENVIAR_RESPOSTAS=true`, mensagens pendentes são enviadas sem
confirmação no terminal. O modo de uma conversa aberta continua disponível no
código para diagnóstico, mas não é necessário pressionar ENTER nem abrir uma
conversa manualmente.

### Regras de catálogo e negociação

O título do anúncio define o escopo da conversa. Um título com modelo, como
`Processador Ryzen 5 5500` ou `Amplificador DS800x4`, limita o atendimento a
um produto. Um título agrupado, como `Amplificadores Taramps`, seleciona apenas
os modelos da marca/categoria e pode listá-los individualmente.

Perguntas objetivas de preço, estoque, disponibilidade e menor valor são
resolvidas diretamente pelo SQLite. O preço cadastrado é o valor cheio do
cartão. Pix e dinheiro recebem o desconto configurado em
`DESCONTO_PIX_DINHEIRO_PERCENTUAL` (5% por padrão), sem ultrapassar o piso
interno cadastrado. O `preco_minimo` nunca é enviado ao Gemini nem revelado ao
cliente; ele só limita o desconto calculado pelo código.

No cartão, o sistema calcula automaticamente a quantidade de parcelas sem
juros mais próxima de `VALOR_ALVO_PARCELA_CARTAO` (R$ 100 por padrão),
respeitando `MAX_PARCELAS_SEM_JUROS` (12 por padrão). Por exemplo, um produto
de R$ 280 aparece como até 3x sem juros de R$ 93,33.

Quando o cliente pergunta apenas o preço, a resposta mostra cartão e
Pix/dinheiro. Quando informa uma modalidade específica, a resposta mostra
somente aquela modalidade. A pergunta por menor valor usa o preço calculado
para Pix/dinheiro, nunca o piso interno diretamente.

A loja trabalha exclusivamente com vendas. Propostas de troca, permuta,
celular ou produto usado como entrada são recusadas antes da chamada ao
Gemini, com uma resposta fixa. A IA também recebe essa regra no prompt e não
pode inventar parcelamentos, juros ou descontos adicionais.

O atendimento não informa a quantidade de unidades por padrão. Quando o
cliente pergunta sobre estoque, responde apenas disponibilidade; se houver
exatamente uma unidade, avisa que é a última. A quantidade exata só aparece
quando o cliente pergunta explicitamente.
Respostas da IA que pedem identificação apesar de o produto estar disponível,
mencionam produtos fora do escopo ou tentam expor regras internas são
descartadas e substituídas por uma resposta segura baseada no banco.

Durante a execução, não é necessário editar o `.env` para controlar o envio:
digite `p` e ENTER para pausar o automático, `a` e ENTER para reativar ou `s`
e ENTER para encerrar. A pausa vale somente para a execução atual.

Quando o envio estiver pausado, cada resposta pendente da outbox apresenta três
opções: `s` confirma o envio, `r` pede uma nova resposta usando o histórico
atual da conversa e `n` mantém a sugestão guardada. Itens em revisão após uma
queda ou falha também exigem essa decisão antes de uma nova tentativa.

## Preparação

```bash
cp .env.example .env
# edite GEMINI_API_KEY e os dados da loja
# ajuste DESCONTO_PIX_DINHEIRO_PERCENTUAL se necessário
# VALOR_ALVO_PARCELA_CARTAO=100
# MAX_PARCELAS_SEM_JUROS=12
```

Inicialize o banco:

```bash
.venv/bin/python -c "from database.database import inicializar_banco; inicializar_banco()"
```

`BOT_DB_PATH` pode apontar para outro arquivo SQLite, o que é útil para testes
e ambientes separados.

Backup consistente:

```bash
.venv/bin/python -m database.backup
```

## Testes automatizados

Os testes não fazem chamadas à Gemini nem abrem o navegador:

```bash
.venv/bin/python -m unittest discover -s tests -v
```

Eles cobrem schema, migração, negociação, histórico, idempotência, outbox,
modo humano, cálculo comercial e injeção de um cliente Gemini falso.

A pesquisa de produtos usa o pacote opcional `ddgs` quando ele estiver
instalado e usa o Bing RSS como fallback público. O fluxo continua exigindo
confirmação humana antes de cadastrar e salva as fontes no SQLite.

## Uso manual

Gerenciador de catálogo:

```bash
.venv/bin/python catalogo_cli.py
```

Menu de testes interativos:

```bash
.venv/bin/python test_sistema.py
```

Monitor assistido do Marketplace:

```bash
.venv/bin/python -m browser.atendimento
```

Para validar a leitura sem risco de envio, use:

```bash
.venv/bin/python -m browser.atendimento --somente-leitura
```

Nesse modo a sugestão é gerada e marcada para revisão, mas nunca é digitada
nem enviada no Messenger.

Ao iniciar, deixe o perfil persistente conectado ao Messenger. O processo
entra na caixa do Marketplace sozinho e mantém a página aberta para detectar
novos previews. Durante a execução, digite `p` e ENTER para pausar o envio, `a`
e ENTER para reativar ou `s` e ENTER para encerrar.

O perfil persistente do navegador fica em `kakajotta_auto/` e está ignorado
pelo Git. Nunca compartilhe essa pasta: ela pode conter cookies e sessão.

## Fluxo programático sem canal

```python
from database.database import inicializar_banco, registrar_cliente, criar_conversa
from services.atendimento import receber_e_processar

inicializar_banco()
cliente = registrar_cliente("Cliente de teste", "teste", "cliente-1")
conversa = criar_conversa(cliente)

resultado = receber_e_processar(
    conversa,
    "Tenho interesse no produto",
    external_id="mensagem-1",
    gerador=lambda texto, historico: "Resposta controlada para teste",
)
print(resultado)
```

Para um canal real, o adaptador deve fornecer um identificador estável de
mensagem. O texto e o nome do cliente não substituem esse identificador.
