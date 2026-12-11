# Recuperação segura da outbox

Este patch adiciona recuperação global de respostas guardadas na outbox e reconciliação com o histórico visível antes de qualquer reenvio.

## Arquivos

- `database/database.py`: acrescenta `listar_outbox_para_recuperacao()` e `reabrir_outbox_para_envio()`.
- `browser/atendimento.py`: ao iniciar o monitoramento, procura respostas pendentes em todas as conversas, associa somente por identificador completo e único, abre a conversa, verifica se a resposta já consta no histórico e então envia ou solicita confirmação.
- `tests/test_outbox_recovery.py`: testes do novo acesso à outbox e da reabertura explícita de itens em revisão.

## Instalação

Faça backup do projeto e do banco antes de substituir arquivos.

Copie os arquivos mantendo os caminhos:

```bash
cp database/database.py database/database.py.bak
cp browser/atendimento.py browser/atendimento.py.bak
```

Extraia o ZIP e copie:

```bash
cp outbox_recovery_patch/database/database.py database/database.py
cp outbox_recovery_patch/browser/atendimento.py browser/atendimento.py
cp outbox_recovery_patch/tests/test_outbox_recovery.py tests/test_outbox_recovery.py
```

Execute os testes:

```bash
.venv/bin/python -m unittest discover -s tests -v
```

Depois inicie normalmente:

```bash
.venv/bin/python browser/atendimento.py
```

## Como funciona

- Na inicialização, consulta itens `pendente`, `falha` e `revisao`.
- Associa a outbox à conversa somente quando o identificador completo e único confere. Se não encontrar, deixa o item intacto.
- Abre a conversa e procura uma mensagem do vendedor com o mesmo texto.
- Se já estiver no histórico, marca a outbox como `enviada` sem reenviar.
- Se estiver `revisao`, ou tiver falhado após uma tentativa, pede confirmação explícita antes de tentar novamente.
- Itens `pendente` ainda não tentados seguem o modo de envio configurado.
- Conversas fora da janela operacional já usada pelo projeto não recebem novo envio; os itens permanecem guardados.
- O comando `r` dentro do monitoramento permite tentar recuperar a outbox novamente.
- Quando o envio está pausado, uma sugestão pendente pode ser confirmada com
  `s`, refeita com `r` ou mantida com `n`. A nova resposta é salva na mesma
  outbox antes de qualquer envio.

## Política comercial

- A loja aceita somente vendas; trocas, permutas e produtos como entrada são
  recusados antes de consultar o Gemini.
- `preco` é o preço cheio do cartão.
- `DESCONTO_PIX_DINHEIRO_PERCENTUAL` define o desconto de Pix e dinheiro e
  vale 5 por padrão.
- O cartão calcula parcelas sem juros próximas de
  `VALOR_ALVO_PARCELA_CARTAO` (R$ 100 por padrão), limitado por
  `MAX_PARCELAS_SEM_JUROS` (12 por padrão). Assim, R$ 280 resulta em até 3x de
  R$ 93,33.
- `preco_minimo` é um piso interno. Ele pode limitar o desconto, mas nunca é
  enviado ao Gemini ou exibido ao cliente.
- Pergunta genérica de preço mostra cartão e Pix/dinheiro; pergunta com uma
  modalidade explícita mostra somente aquela modalidade.

O cálculo fica centralizado em `products/pricing.py` e usa `Decimal` para
evitar erros de arredondamento em centavos. Os testes comerciais ficam em
`tests/test_pricing.py` e `tests/test_ai.py`.

O estoque segue uma regra de comunicação: a quantidade não é informada sem
ser solicitada; uma única unidade é anunciada como última unidade disponível.

## Importante

O banco já move registros que estavam `processando` para `revisao` ao inicializar. Isso é intencional: uma queda pode acontecer depois de a mensagem ter sido enviada, mas antes de a confirmação ser salva. Por segurança, itens em revisão não são reenviados automaticamente. O sistema primeiro confere o histórico e exige confirmação humana se não conseguir determinar o resultado.

A associação por `identificador_externo` depende do texto completo salvo no cadastro do cliente e do rótulo exibido na lista do canal. Quando não houver correspondência única, o sistema não tenta adivinhar qual conversa é a correta.

## Pesquisa automática de produtos

`products/research.py` tenta usar `ddgs` quando disponível e cai para o Bing
RSS público quando o pacote não está instalado ou o provedor limita a busca.
A busca combina uma consulta pelo nome completo e outra que destaca o código
do modelo. O Gemini usa URL Context para ler as páginas e pode aproveitar os
trechos da busca que identificam o modelo exato. Em modo de referências, a
descrição depende da leitura dos links públicos indicados pelo operador.
O conteúdo externo é tratado como dado e a descrição é exibida com as fontes
para confirmação antes de salvar. As páginas lidas consomem tokens de entrada.
