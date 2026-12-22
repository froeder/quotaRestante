# OmniRoute Quota Predictor

Aplicação independente e **estritamente somente leitura** para monitorar, analisar e prever o consumo de cotas de assinatura dos provedores conectados ao OmniRoute.

## Diagnóstico do Ambiente Observado

- **Versão do OmniRoute identificada:** `v16.4.6` (`node dev/run-standalone.mjs` em container Docker).
- **Porta:** `0.0.0.0:20128`.
- **Autenticação da API:**
  - `/api/health` responde `HTTP 200` sem autenticação.
  - Endpoints de gerenciamento (`x-omniroute-route-class: MANAGEMENT`), como `/api/usage/quota`, `/api/usage/history`, `/api/usage/analytics`, `/api/usage/call-logs` e `/api/providers`, exigem **token de gerenciamento** (`Bearer`) ou sessão autenticada do dashboard (`/api/auth/login`).
  - Chaves de cliente OpenAI-compatíveis (`sk-...`, como a variável `OMNI_KEY` do ambiente) funcionam em `/v1/models`, mas retornam `HTTP 403 Invalid management token` nos endpoints `/api/usage/*`.
  - O endpoint `/api/usage/om-usage` retorna `HTTP 403 Usage command is disabled for this API key.` quando a chave de cliente não tem essa permissão habilitada.

## Regra Fundamental: Somente Leitura

O Predictor **nunca**:
- Altera configurações, contas, prioridades de modelos ou regras de roteamento do OmniRoute;
- Executa requisições de inferência ou consome cotas;
- Acessa ou modifica diretamente o banco de dados do OmniRoute.

## Diferenciação de Dados

Cada snapshot classifica explicitamente sua origem e qualidade (`data_quality`):
- `real_quota`: cota real de assinatura (ex.: janela de 5h, diária, semanal, mensal).
- `budget_limit`: orçamento financeiro (USD).
- `api_credits`: saldo/créditos de API.
- `token_estimate`: estimativa indireta baseada em consumo de tokens.
- `request_limit`: limite de requisições (RPM/RPD).

## Arquitetura

- **FastAPI + Uvicorn** (`app/main.py`, `app/dashboard/routes.py`)
- **Coletor HTTPX somente leitura** (`app/collectors/omniroute.py`, `app/collectors/normalizer.py`)
- **Adaptadores por provedor** (`app/providers/`: Anthropic, OpenAI, Google, Copilot, Generic)
- **Persistência SQLAlchemy** (`app/database/models.py`, `app/database/repository.py`) — SQLite com WAL por padrão, pronto para PostgreSQL.
- **Motor Estatístico Híbrido** (`app/forecasting/consumption.py`, `prediction.py`, `accuracy.py`) — analisa janelas de 15m, 1h, 6h, 24h, padrões por hora/dia da semana, cenários otimista/provável/pessimista, consciência de renovação e avaliação contínua de acurácia.
- **Agendador APScheduler** (`app/scheduler.py`) — coleta de cotas a cada 60s, histórico e previsões a cada 300s.
- **Dashboard Web Responsivo** (`frontend/`) com 6 gráficos Chart.js, ranking de risco e recomendações informativas.

## Variáveis de Ambiente (Coolify)

Copie `.env.example` para `.env` ou configure no painel do Coolify:

| Variável | Descrição | Exemplo |
| :--- | :--- | :--- |
| `APP_NAME` | Nome da aplicação | `OmniRoute Quota Predictor` |
| `APP_ENV` | Ambiente (`production` ou `development`) | `production` |
| `APP_PORT` | Porta HTTP do container | `8128` |
| `OMNIROUTE_BASE_URL` | URL do OmniRoute acessível pelo container (**não usar `localhost`**) | `http://host.docker.internal:20128` |
| `OMNIROUTE_API_TOKEN` | Token de gerenciamento do OmniRoute (Bearer) | *(secreto)* |
| `OMNIROUTE_DASHBOARD_PASSWORD` | Opcional: senha do dashboard OmniRoute caso use login de sessão | *(secreto)* |
| `DATABASE_URL` | String de conexão SQLAlchemy | `sqlite:///./data/predictor.db` |
| `COLLECTION_INTERVAL_SECONDS` | Intervalo de coleta de cotas | `60` |
| `ANALYTICS_INTERVAL_SECONDS` | Intervalo de histórico e previsões | `300` |
| `TIMEZONE` | Fuso horário para padrões temporais | `America/Sao_Paulo` |
| `DASHBOARD_USERNAME` | Usuário de acesso ao dashboard | `admin` |
| `DASHBOARD_PASSWORD` | Senha forte para acesso ao dashboard | *(secreto)* |
| `CORS_ORIGINS` | Origens permitidas separadas por vírgula | `https://quota.seudominio.com` |

> **Atenção ao Coolify (OmniRoute no Host Linux):**
> 1. Dentro do container do Predictor, `localhost` aponta para o próprio container. Use `OMNIROUTE_BASE_URL=http://host.docker.internal:20128`.
> 2. Se usar **Docker Compose** no Coolify, o `docker-compose.yml` já inclui `extra_hosts: ["host.docker.internal:host-gateway"]`. Se usar buildpack **Dockerfile**, adicione `--add-host=host.docker.internal:host-gateway` em **Custom Docker Options** no Coolify.
> 3. Se o firewall **UFW** estiver ativo no Linux, libere a porta `20128` **apenas** para as redes internas Docker (sem expor à internet):
>    ```bash
>    sudo ufw allow from 10.0.0.0/8 to any port 20128 proto tcp comment 'Coolify/Docker -> OmniRoute'
>    sudo ufw allow from 172.16.0.0/12 to any port 20128 proto tcp comment 'Docker bridge -> OmniRoute'
>    ```

## Deploy no Coolify

1. Crie um novo serviço **Dockerfile** ou **Docker Compose** apontando para este repositório.
2. Configure a porta exposta como `8128` e o Health Check em `/health`.
3. Adicione um **Persistent Storage (Volume)** montado em `/app/data` para preservar `predictor.db` entre reinicializações e deploys.
4. Preencha as variáveis de ambiente listadas acima (especialmente `OMNIROUTE_BASE_URL`, `OMNIROUTE_API_TOKEN` ou `OMNIROUTE_DASHBOARD_PASSWORD`, e `DASHBOARD_PASSWORD`).
5. Faça o deploy. O serviço iniciará automaticamente o coletor e o agendador.

## Atualização

1. Faça push das alterações para o repositório Git conectado ao Coolify.
2. Clique em **Redeploy** no Coolify. O volume `/app/data` preserva todo o histórico e previsões.

## Backup e Restauração (SQLite)

### Backup seguro (online, com WAL)
```bash
sqlite3 /caminho/do/volume/predictor.db ".backup '/caminho/backup/predictor-$(date +%F).db'"
```

### Restauração
1. Pare o container do Predictor no Coolify.
2. Substitua o arquivo `predictor.db` no volume persistente pelo backup desejado (remova eventuais `.db-wal` e `.db-shm` antigos).
3. Inicie o container novamente.

## Testes Automatizados

```bash
.venv/bin/pytest -v
```
