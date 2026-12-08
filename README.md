# Termos de pesquisa do Google Ads via Typebot

Todo dia, o script olha os **termos de pesquisa do dia anterior** das contas de Google Ads, monta um **Typebot** com um card por termo e manda o link por notificação. Quem cuida do tráfego responde, termo a termo, o que fazer:

| Botão | O que acontece |
|---|---|
| **Ignorar** | segue para o próximo termo |
| **Positivar** | escolhe um ou mais grupos de anúncios e a palavra entra como palavra-chave |
| **Negativar** | em todas as campanhas ativas, em uma campanha específica ou só em grupo(s) de anúncios |
| **Pausar palavra** | aparece só se o termo já é palavra ativa; pausa uma ou todas as ocorrências |
| **💡 Tema conteúdo** | guarda o termo como ideia de pauta (`estado/temas_conteudo.jsonl`) |

Depois de responder, um **segundo Typebot de confirmação** mostra a tabela completa do que será feito, com **Confirmar**, **Corrigir alguma linha** ou **Cancelar**. **Nada é gravado no Google Ads antes da confirmação.** Ao final, o histórico do que foi aplicado fica em `estado/historico_ajustes.jsonl`.

Cada card já mostra impressões, cliques, gasto, conversões, onde o termo apareceu, aviso se a palavra **já existe** em algum grupo e, opcionalmente, uma **sugestão de grupo** por regras suas.

## Como funciona o dia

```
cron (a cada 15 min)  ->  python -m termos tick
  1. depois das 08:30: consulta o Google Ads e cria o Typebot de decisões -> notifica o link
  2. aguarda você terminar de responder
  3. cria o Typebot de confirmação -> notifica o link
  4. Confirmar -> aplica no Google Ads -> notifica o resultado
     Corrigir  -> refaz só aquela linha e gera novo link de confirmação
     Cancelar  -> encerra o dia sem alterar nada
```

O estado fica em arquivos na pasta `estado/`, então rodar o `tick` várias vezes é seguro.

## Instalação

Requisitos: Python 3.10+, uma conta Google Ads com acesso à API, um Typebot (typebot.io ou self-hosted).

```bash
git clone https://github.com/meuanuncio/typebot-termos-google-ads.git
cd typebot-termos-google-ads
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
cp contas.example.json contas.json
```

### 1. Google Ads

Preencha no `.env`: `GOOGLE_ADS_DEVELOPER_TOKEN`, `GOOGLE_ADS_CLIENT_ID`, `GOOGLE_ADS_CLIENT_SECRET` e `GOOGLE_ADS_REFRESH_TOKEN`.
O refresh token se gera uma vez com o OAuth do seu projeto no Google Cloud (exemplo oficial: `generate_user_credentials.py` do repositório `googleads/google-ads-python`). Se acessa as contas por uma MCC, preencha também `GOOGLE_ADS_LOGIN_CUSTOMER_ID`.

Em `contas.json`, liste as contas que entram na rotina (só dígitos ou com hífen):

```json
[{"nome": "Conta Principal", "customer_id": "123-456-7890"}]
```

### 2. Typebot

- `TYPEBOT_API_TOKEN`: em *Settings & Members > My account > API tokens*.
- `TYPEBOT_WORKSPACE_ID`: descubra com `curl -H "Authorization: Bearer $TYPEBOT_API_TOKEN" https://SEU-BUILDER/api/v1/workspaces`.
- `TYPEBOT_BUILDER_URL` e `TYPEBOT_VIEWER_URL`: as URLs do builder (onde se edita) e do viewer (onde o link público abre). Em Typebot self-hosted são as de vocês.
- `TYPEBOT_FOLDER_ID` (opcional): crie uma pasta no Typebot para os fluxos diários não poluírem a lista.

### 3. Notificação

Escolha **um** provedor em `NOTIFY_PROVIDER` e preencha as variáveis dele (detalhes em `.env.example` e no topo de `termos/notificar.py`):

| Provedor | Quando usar |
|---|---|
| `console` | padrão: só imprime no log. Bom para começar. |
| `evolution` | Evolution API (WhatsApp) |
| `zapi` | Z-API (WhatsApp) |
| `meta_cloud` | API oficial do WhatsApp (texto livre só chega a quem falou com o número nas últimas 24h; fora disso a Meta exige template aprovado) |
| `telegram` | bot do Telegram |
| `webhook` | **qualquer outro**: o script faz `POST {"to": "...", "text": "..."}` na sua URL (n8n, Make, Zapier, API própria) |

`NOTIFY_TO` aceita vários destinos separados por vírgula. Teste com:

```bash
python -m termos testar-notificacao
```

Se usarem uma API de WhatsApp que não está na lista, a forma mais rápida é o `webhook`. Se preferirem integrar direto, basta acrescentar uma função `_meuprovedor(destino, texto)` em `termos/notificar.py` e registrá-la em `PROVEDORES` (são ~5 linhas).

### 4. Primeiro teste (sem risco)

Com `DRY_RUN=true` no `.env`, o fluxo roda inteiro mas **não grava nada no Google Ads**:

```bash
python -m termos gerar --data 2026-12-07     # cria o Typebot desse dia e notifica o link
# responda o Typebot no navegador
python -m termos ler --data 2026-12-07       # mostra a tabela de ações
python -m termos confirmacao --data 2026-12-07
python -m termos aplicar --data 2026-12-07   # só mostra; com --confirmar aplica (ou simula, com DRY_RUN)
```

Quando estiver satisfeito, volte `DRY_RUN=false` e agende o cron:

```bash
crontab -e   # use deploy/crontab.example como modelo
```

## Sugestão de grupo por regras (opcional)

Copie `regras_grupo.example.json` para `regras_grupo.json`. Cada regra é uma expressão regular aplicada ao termo (minúsculo e sem acento) que sugere o nome de um grupo de anúncios no card. É só uma dica visual: a decisão continua sendo de quem responde.

## Configurações úteis

| Variável | Padrão | O que faz |
|---|---|---|
| `LIMITE_TERMOS_POR_CONTA` | 20 | termos por conta em cada Typebot (maior conversão/gasto primeiro) |
| `TIPO_CORRESPONDENCIA` | phrase | `exact`, `phrase` ou `broad` |
| `BLOQUEAR_DUPLICATA` | true | não positiva se a palavra já existe na mesma campanha |
| `ISENTAR_POLITICAS` | false | pede isenção em violações "exemptíveis" de política |
| `DRY_RUN` | false | não grava nada no Google Ads |
| `HORA_INICIO` | 08:30 | horário a partir do qual o Typebot do dia é gerado |
| `TIMEZONE` | America/Sao_Paulo | define o que é "ontem" |

## Segurança

- Credenciais ficam só no `.env` (ignorado pelo git). **Nunca** commite `.env`, `contas.json` ou a pasta `estado/` (contêm dados reais da conta).
- O link do Typebot é público para quem tem a URL. Ele só mostra termos de pesquisa e nomes de campanhas/grupos, mas se isso for sensível, proteja o viewer (por exemplo, atrás de login) ou restrinja o acesso ao link.
- O token do Typebot dá acesso de leitura e escrita ao workspace: use um workspace dedicado a esta rotina, se possível.

## Testes

```bash
pytest
```

Os testes usam Google Ads e Typebot simulados: não chamam nenhuma API real nem usam credenciais.

## Estrutura

```
termos/
  gads.py         consultas e alterações no Google Ads
  typebot_flow.py geração dos Typebots (decisões e confirmação) e leitura das respostas
  aplicar.py      aplica as ações confirmadas
  orquestrador.py máquina de estados do dia (python -m termos tick)
  notificar.py    provedores de notificação plugáveis
  apoio.py        destinos, duplicatas, sugestões por regra
  estado.py       histórico e temas de conteúdo em .jsonl
tests/            teste de ponta a ponta com tudo simulado
deploy/           exemplo de cron
```
