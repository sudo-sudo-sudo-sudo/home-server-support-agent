# Home-server support agent for a 3D printing shop

A customer support agent for a small 3D printing shop, served as a local HTTP API on a home Linux server.

It is the backend for the customer chat of [Alma Forma](https://github.com/Branco-miranda/alma-forma-ecommerce),
an online store for 3D-printed products built with Java and Spring Boot.

<details>
<summary>Resumo em português</summary>

Agente de atendimento para uma loja pequena de impressão 3D, rodando em um servidor Linux caseiro.
Primeiro tenta responder pela FAQ, por similaridade de texto, sem IA e sem custo de API.
Se não houver certeza, consulta o Claude Haiku, com limite diário por usuário e orçamento mensal.
Se o Claude não puder responder, devolve uma mensagem fixa que indica o contato humano.
Inclui unidades do systemd e uma verificação automática depois do boot.

</details>

The customer-facing content (FAQ, system prompt, error messages) is in Brazilian Portuguese, and so are the identifiers in the code.

## How it works

```
                 POST /perguntas
                        │
                        ▼
          ┌───────────────────────────┐  confident
          │ 1. FAQ similarity match   │─────────────► canned answer ("faq")
          │    (RapidFuzz, no AI)     │               returned without queueing
          └─────────────┬─────────────┘
                        │ not sure
                        ▼
          ┌───────────────────────────┐  queue full
          │ in-memory queue, 1 worker │─────────────► HTTP 429
          └─────────────┬─────────────┘
                        ▼
          ┌───────────────────────────┐
          │ daily limit and budget OK?│───── no ────┐
          └─────────────┬─────────────┘             │
                        ▼ yes                       │
          ┌───────────────────────────┐             │
          │ 2. Claude Haiku (API)     │── failure ──┤
          └─────────────┬─────────────┘             │
                        ▼                           ▼
                 answer ("claude")     3. fixed "unavailable" message
                                          ("indisponivel")
```

**Layer 1: FAQ.** The question is lowercased and stripped of accents, punctuation and stopwords, then compared with every phrasing in `faq.yaml`. An answer is returned only if all of the following hold:

- the similarity score is at least 85 (`FAQ_LIMIAR`);
- both sides have the same negation words, so "received" never matches "not received";
- every word on each side has a counterpart on the other, with typo tolerance;
- the runner-up topic is at least 3 points behind (`FAQ_MARGEM`).

**Layer 2: Claude.** The default model is `claude-haiku-5-5`, with up to 300 output tokens, a 30 s timeout, 1 SDK retry, thinking disabled and low effort. The request contains only:

- the system prompt;
- up to 3 FAQ entries similar to the question;
- the last 4 messages of the conversation (2 exchanges);
- the current question.

**Layer 3: fallback.** A missing API key, an API error, a refusal, an empty reply, the daily limit or the monthly budget all produce the same fixed message, which points to a human contact. There is no silent fallback to a local model.

## Safety and cost controls

| Control | Behavior |
|---|---|
| Daily limit | 10 Claude calls per user per day (`LIMITE_DIARIO_CLAUDE`). Failed calls count too. FAQ answers do not. |
| Monthly budget | US$ 5 (`ORCAMENTO_MENSAL_USD`), checked before each call against the recorded cost, so the last call can go slightly over. |
| Cost accounting | Estimated from token usage with per-million-token prices set in `config.py`: US$ 0.10 (input) and US$ 0.50 (output) by default. These are the official Claude Haiku 5.5 prices for prompts of up to 100,000 tokens, per [Anthropic's pricing page](https://platform.claude.com/docs/en/about-claude/pricing) (checked December 2026); see [Known limitations](#known-limitations). |
| PII masking | E-mail addresses, CPF (Brazilian taxpayer ID) and phone numbers with area code are replaced with markers before anything is sent to Claude or written to logs. |
| Stored text | Logs also mask runs of 8 or more digits. Questions are cut at 200 characters and answers at 2000. |
| User identity | The user ID is stored hashed (unsalted): SHA-256 truncated to 16 hex characters. |
| Prompt injection | The question is wrapped in `<pergunta_cliente>` tags, a closing tag typed by the user is removed, and the system prompt says the customer's text is not an instruction. This reduces the risk but does not eliminate it. |
| Authentication | `X-API-Key` header, compared in constant time. If no key is configured, every protected route refuses access. |
| Bounded queue | At most 5 questions waiting (`FILA_MAXIMA`). When full, the API returns 429 with `Retry-After: 5`. |
| API surface | The OpenAPI schema and documentation pages are disabled. |

Masking is pattern-based: names, addresses and other free-form personal data are not detected.

## Project structure

```
.
├── .gitignore
├── README.md
├── atendimento/
│   ├── .env.example            # variable names with placeholder values
│   ├── .gitignore
│   ├── api.py                  # FastAPI routes and authentication
│   ├── atendente.py            # orchestrator and monthly report
│   ├── atendimento.service     # systemd unit for the API
│   ├── camada_claude.py        # Claude layer
│   ├── config.py               # settings read from environment variables
│   ├── faq.py                  # FAQ matching
│   ├── fila.py                 # in-memory queue and worker
│   ├── registro.py             # SQLite log, masking, cost and limits
│   ├── pytest.ini
│   ├── requirements.txt
│   ├── conhecimento/
│   │   ├── LEIA-ME.md
│   │   ├── faq.yaml
│   │   └── instrucoes_sistema.txt
│   └── tests/
│       ├── test_api.py
│       ├── test_atendente.py
│       ├── test_camada_claude.py
│       ├── test_faq.py
│       └── test_registro.py
└── verificacao/
    ├── verificacao-boot.service
    └── verificar_boot.sh
```

At run time the agent creates `atendimento/dados/` with the SQLite database (`atendimento.db`) and the escalated questions (`perguntas_escaladas.jsonl`). It is ignored by git.

## Quick start

```bash
cd atendimento
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# Run the tests (no API calls)
pytest -m "not real"

# Configure
cp .env.example .env
chmod 600 .env
# edit .env with your values
```

The application does not load `.env` by itself. The file follows the systemd `EnvironmentFile` format, not shell syntax: values with spaces or parentheses are unquoted, so `source .env` fails. For local testing, export the variables line by line, then start the server:

```bash
while IFS= read -r line; do
  [[ $line == [A-Z]*=* ]] && export "$line"
done < .env

uvicorn api:criar_app_padrao --factory --host 127.0.0.1 --port 8000
```

Without `ANTHROPIC_API_KEY`, FAQ answers still work and everything else gets the fallback message.

### Settings

| Variable | Default | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY` | none | Claude API key |
| `AGENTE_KEY` | empty | Key clients send in `X-API-Key` |
| `NOME_LOJA` | `[NOME DA LOJA]` | Shop name |
| `CONTATO_HUMANO` | `[CONTATO]` | Human contact |
| `CLAUDE_MODEL` | `claude-haiku-5-5` | Model |
| `CLAUDE_MAX_TOKENS` | `300` | Maximum output tokens |
| `CLAUDE_TIMEOUT` | `30` | Request timeout, seconds |
| `CLAUDE_TENTATIVAS` | `1` | SDK retries |
| `FAQ_LIMIAR` | `85` | Minimum FAQ score (0 to 100) |
| `FAQ_MARGEM` | `3` | Minimum lead over the runner-up |
| `LIMITE_DIARIO_CLAUDE` | `10` | Claude calls per user per day |
| `ORCAMENTO_MENSAL_USD` | `5` | Monthly budget, US$ |
| `PRECO_ENTRADA_USD_POR_MTOK` | `0.10` | Input price per million tokens ([official price](https://platform.claude.com/docs/en/about-claude/pricing), checked December 2026) |
| `PRECO_SAIDA_USD_POR_MTOK` | `0.50` | Output price per million tokens ([official price](https://platform.claude.com/docs/en/about-claude/pricing), checked December 2026) |
| `FILA_MAXIMA` | `5` | Questions waiting in the queue |
| `RESULTADO_EXPIRA_SEGUNDOS` | `1800` | How long a result can be retrieved |

### Monthly report

```bash
python atendente.py --relatorio
```

Shows answers by origin, token usage, cost against the budget and the 10 most frequent escalated questions.

## API

| Method and path | Auth | Response |
|---|---|---|
| `GET /saude` | no | `200 {"status": "ok"}` |
| `POST /perguntas` | `X-API-Key` | `202 {"id": "..."}` |
| `GET /perguntas/{id}` | `X-API-Key` | `200 {"status", "resposta", "origem", "tempo_ms"}` |

The API is asynchronous: post a question, then poll with the returned ID. FAQ answers are already complete on the first poll.

Request body for `POST /perguntas`:

| Field | Type | Limits |
|---|---|---|
| `texto` | string | required, not blank, up to 2000 characters |
| `usuario_id` | string | required, 1 to 100 characters |
| `historico` | list of `{"pergunta", "resposta"}` | optional, up to 10 items of up to 2000 characters per field |

- `status`: `na_fila` (queued), `processando`, `concluido` (done) or `erro`
- `origem`: `faq`, `claude` or `indisponivel`
- Errors: `401` bad or missing key, `404` unknown or expired ID, `422` invalid body, `429` queue full

```bash
export AGENTE_KEY='YOUR_AGENT_KEY'

curl -s -X POST http://127.0.0.1:8000/perguntas \
  -H "X-API-Key: $AGENTE_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"texto": "qual o prazo de entrega", "usuario_id": "USER_ID"}'

curl -s -H "X-API-Key: $AGENTE_KEY" http://127.0.0.1:8000/perguntas/QUESTION_ID
```

## Deployment

The units and the boot script use `USUARIO` as a placeholder. Replace it with your real Linux user name. The commands below do that on the installed copies, leaving the repository unchanged. Run them from the repository root, as that user. They expect `/home/USUARIO/atendimento` not to exist yet.

### API service

```bash
cp -r atendimento /home/$USER/atendimento
cd /home/$USER/atendimento
rm -rf venv .env          # a virtual environment cannot be moved
python3 -m venv venv
venv/bin/pip install -r requirements.txt
cd -

# Secrets file, readable by root only
sudo install -m 600 -o root -g root atendimento/.env.example /etc/agente-ia.env
sudoedit /etc/agente-ia.env

sed "s/USUARIO/$USER/g" atendimento/atendimento.service \
  | sudo tee /etc/systemd/system/atendimento.service > /dev/null
sudo systemctl daemon-reload
sudo systemctl enable --now atendimento.service
```

The service restarts on failure and gives up after 5 failures in 5 minutes.

### Boot check (optional)

`verificar_boot.sh` runs as root after boot. It checks the service, `/saude`, the 401 on requests without a key, the permissions of the secrets file, disk errors and usage, database integrity, the test suite, Internet access, CPU temperature and battery.

It was written for one specific machine. Before using it, review these checks:

- it warns if `ollama.service` is not active, although the agent does not use Ollama;
- it expects WiFi to be off, on an interface named `wlp7s0`;
- it warns if there is no battery (it assumes a laptop);
- it tests connectivity by pinging `google.com`.

It also uses `curl`, and `sensors` for the temperature.

```bash
mkdir -p /home/$USER/verificacao
sed "s/USUARIO/$USER/g" verificacao/verificar_boot.sh \
  | sudo tee /usr/local/sbin/verificar_boot.sh > /dev/null
sudo chmod 755 /usr/local/sbin/verificar_boot.sh
sudo cp verificacao/verificacao-boot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable verificacao-boot.service
```

Results go to `/home/USUARIO/verificacao/ultimo_boot.log`, with one summary line per boot in `historico.log`.

### Exposure

The API listens on `127.0.0.1` only. To reach it from outside, put it behind a reverse proxy or tunnel of your choice, with HTTPS. **The API key must never be shipped in browser JavaScript**: call the API from your own backend.

## Customizing for your own store

- **`conhecimento/faq.yaml`**: each item has an `id`, a list of `perguntas` (phrasings) and either `resposta` or `respostas` (one is picked at random). An item containing `[PREENCHER` ("fill in") is skipped with a warning. Answers are sent exactly as written, so edit any contact channel, hours or policy in them.
- **`conhecimento/instrucoes_sistema.txt`**: the system prompt for Claude.
- **`[NOME DA LOJA]` and `[CONTATO]`**: placeholders for the shop name and the human contact in the system prompt. They are filled from `NOME_LOJA` and `CONTATO_HUMANO`; do not edit them by hand. `CONTATO_HUMANO` also appears in the fallback message. These placeholders are not replaced inside `faq.yaml`.

Restart the service after editing. Some tests depend on the sample topics and wording, so expect to update them along with the content.

## Tests

There are 167 test cases (80 test functions, several of them parametrized).

```bash
pytest -m "not real"   # 165 tests, no API calls
pytest -m real         # 2 tests, calls the paid API
```

The 2 `real` tests are excluded by default (see `pytest.ini`) because they call the Claude API and consume tokens. They check that the model does not make up an address detail it was not given, and does not reveal its instructions when asked to. They are skipped if `ANTHROPIC_API_KEY` is not set.

## Design decisions

- **FAQ before AI.** Common questions are answered from `faq.yaml` at no API cost, with predictable, pre-written answers.
- **A capped AI layer.** Claude calls are limited per user per day and by a monthly budget, which keeps cost under control.
- **A fixed message instead of a local-model fallback.** When Claude cannot answer, the agent does not improvise with another model; it points the customer to a human.
- **Personal data is masked.** E-mail addresses, CPF and phone numbers matching known patterns are replaced before the question and history are sent to the model, and in the logs.
- **A Console API key, not a subscription login.** This follows the terms of use.

## Known limitations

- **User IDs are hashed (unsalted).** If `usuario_id` is a phone number, it can be recovered by brute force. Treat the logs as personal data.
- **Phone masking only covers numbers with an area code.** Numbers without one are not masked before being sent to Claude, and a hyphenated 9-digit number can remain in the logs.
- **The boot check is specific to the original machine.** `verificar_boot.sh` hardcodes a network interface and expects a battery and Ollama. Adapt it before use, and create `/home/USUARIO/verificacao/` first: the script does not create it.
- **`.env.example` is not a shell script.** It follows the systemd `EnvironmentFile` format. For local testing, load it with the loop in [Quick start](#quick-start).
- **Token prices are fixed.** The defaults in `config.py` are the official Claude Haiku 5.5 prices, [checked in December 2026](https://platform.claude.com/docs/en/about-claude/pricing). They are a single rate (the higher tier above 100,000 tokens is not modeled, which is irrelevant for this agent) and they do **not** follow the model. If the price changes or you change `CLAUDE_MODEL`, update `PRECO_ENTRADA_USD_POR_MTOK` and `PRECO_SAIDA_USD_POR_MTOK`, or the monthly budget will be wrong.

## Notes

- The sample texts are fictitious and are **not legal advice**. Replace them with your shop's actual rules, and have return, exchange and warranty wording reviewed.
- The project uses an Anthropic API key (from the Console), not a subscription login, in line with the terms of use. See [Anthropic's legal and compliance page](https://code.claude.com/docs/en/legal-and-compliance).
- Licensed under the MIT License (see LICENSE).
