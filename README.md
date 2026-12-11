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

O monitor do Marketplace inicia em standby: na primeira varredura, abre apenas
conversas cuja última atividade tem menos de 2 horas e ignora o restante. Em
cada conversa usa até seis mensagens recentes como contexto, mas processa
somente a mensagem mais recente do cliente; não percorre nem reenvia a conversa
inteira. Depois, aguarda mudanças nos previews. Conversas sem horário
interpretável também são ignoradas. O modo opcional de processamento do backlog
usa a janela maior de 12 horas.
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
os modelos da marca/categoria. A lista mostra os itens em estoque com um
`Nome - R$ 000,00` por linha. Se o cliente pedir um modelo que não consta no
anúncio, a resposta informa que ele não está disponível.

Perguntas objetivas de preço, estoque, disponibilidade e menor valor são
resolvidas diretamente pelo SQLite. O preço cadastrado é o valor cheio do
cartão. Pix e dinheiro recebem o desconto configurado em
`DESCONTO_PIX_DINHEIRO_PERCENTUAL` (5% por padrão), sem ultrapassar o piso
interno cadastrado. O `preco_minimo` nunca é enviado ao Gemini nem revelado ao
cliente; ele só limita o desconto calculado pelo código.

Quando o cliente pede uma opção mais simples ou mais em conta, o atendimento
seleciona até dois produtos disponíveis do escopo do anúncio, ordenados pelo
preço, e apresenta apenas nome e valor para facilitar a escolha. Se o pedido
indicar um tipo de produto (por exemplo, aparelho de som), acessórios ficam
fora da comparação.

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

O atendimento também conhece os serviços informados pela empresa: manutenção
de som automotivo em fontes, amplificadores, processadores de áudio,
multimídias e aparelhos Pioneer; especialização em Stetsom, Taramps, Usina,
Soundigital e JFA; venda de baterias automotivas convencionais e EFB.
Orçamentos de manutenção são feitos após avaliar o aparelho na empresa, não
por WhatsApp. A garantia de três meses vale para as manutenções.
O horário de atendimento é de segunda a sexta, das 8h às 18h, e aos sábados,
das 8h às 12h. A IA deve orientar clientes indecisos com perguntas curtas
sobre uso e necessidade, sem exigir que saibam o nome do modelo. Fora do
expediente, pedidos de retirada são encaminhados ao WhatsApp para combinar o
horário.
O bot envia à IA todo o histórico local da conversa. Na primeira abertura,
importa as mensagens que o Messenger já deixou carregadas, sem fazer scroll,
e responde apenas a última mensagem ainda sem resposta. Depois de uma
despedida, reações e confirmações curtas são marcadas como tratadas sem gerar
nova resposta; uma pergunta ou mudança de plano retoma o atendimento.
Para combinar dia ou horário de retirada de uma compra, o bot orienta o
cliente a chamar no WhatsApp da loja configurado em `WHATSAPP`. O horário
específico só é confirmado por esse canal; perguntas sobre o horário geral de
funcionamento continuam recebendo a resposta normal.

Quando faltar uma informação confirmada, o bot registra a pergunta uma vez
por anúncio e mostra a dúvida no terminal. Para responder as dúvidas pendentes,
execute `.venv/bin/python conhecimento_cli.py`. A resposta informada pelo
operador fica salva no SQLite e é usada em perguntas iguais do mesmo anúncio.
Antes de salvar, confirme o conteúdo; o bot não trata respostas do operador
como fatos de outro produto ou anúncio.
Serviços ficam em uma tabela própria, sem exigir preço ou estoque como um
produto. No `catalogo_cli.py`, as opções 9–14 permitem cadastrar, listar,
pesquisar, editar, arquivar e restaurar serviços.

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
Depois que o canal confirma a resposta, ela é salva no histórico da conversa e
removida da outbox. Se a aplicação reiniciar, compara a resposta pendente com o
histórico visível do Marketplace; ao encontrar qualquer resposta do vendedor
depois da mensagem original, registra a confirmação e limpa a outbox, mesmo se
o texto tiver sido editado manualmente. Itens antigos já marcados como enviados
também são removidos na inicialização. Se um erro impedir o processamento, a
conversa volta a ser tentada após um intervalo enquanto as demais continuam
sendo atendidas. Quando faltar informação no cadastro, o cliente recebe uma
resposta dizendo que a equipe vai confirmar, em vez de o bot inventar dados.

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

## Uso manual

Gerenciador de catálogo:

```bash
.venv/bin/python catalogo_cli.py
```

Use a opção **1** para cadastrar um produto com pesquisa ou a **8** para atualizar
a descrição de um produto do catálogo. Informe a marca e o código completo do
modelo para ajudar a distinguir versões. Se a busca falhar ou trouxer outra
variante, cole até cinco links públicos separados por espaço. Você também pode
digitar **L** na confirmação para refazer a pesquisa com suas referências.
Páginas de fabricantes e manuais em PDF podem servir de fonte. Revise a descrição
e as fontes antes de confirmar. Os links usados ficam registrados no SQLite.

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

### Mensagens de voz

Ative `ATENDER_AUDIO_MESSENGER=true` no `.env`. A transcrição usa a chave
`GEMINI_API_KEY` existente. `GEMINI_AUDIO_MODEL` seleciona um modelo que aceite
áudio e usa `gemini-2.5-flash` por padrão. Para testar com uma conversa de
teste específica, execute:

```bash
.venv/bin/python -m browser.atendimento --somente-leitura --conversa-aberta
```

Abra a conversa de teste na janela do navegador e receba uma mensagem escrita
e um clipe de voz. Confira a transcrição no histórico e a resposta em revisão
na outbox. Para isolar o teste, é possível apontar `BOT_DB_PATH` para uma cópia
local do banco que contenha o catálogo.

O Playwright pode acionar o controle de reprodução do clipe para carregar o áudio.
O bot mantém o arquivo em memória e envia os bytes ao Gemini. O banco guarda a
transcrição e o identificador da mensagem. Se a captura falhar ou a fala não for
inteligível, a sugestão pede que o cliente reenvie ou escreva a mensagem. Em uma
falha de conexão com o Gemini, a mensagem fica pendente para outra tentativa.

Execute a suíte, incluindo a captura de um `blob:` em um Chromium Playwright
instalado localmente, com:

```bash
TESTAR_PLAYWRIGHT=1 .venv/bin/python -m unittest discover -s tests
```

### Monitoramento da caixa

Ao iniciar, deixe o perfil persistente conectado ao Messenger. O processo
entra na caixa do Marketplace sozinho e mantém a página aberta para detectar
novos previews. Durante a execução, digite `p` e ENTER para pausar o envio, `a`
e ENTER para reativar ou `s` e ENTER para encerrar.

Respostas antigas guardadas na outbox não são enviadas automaticamente no
standby; use o comando `r` para recuperá-las. Se quiser que a inicialização
também processe conversas que já estavam na caixa, execute com
`--processar-pendentes-iniciais`.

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
