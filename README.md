# GoData

![](https://img.shields.io/badge/Python-FFD43B?style=for-the-badge&logo=python&logoColor=blue)
![](https://img.shields.io/badge/Microsoft_SQL_Server-CC2927?style=for-the-badge&logo=microsoft-sql-server&logoColor=white)

SDK Python e proxy HTTP para SQL Server com autenticação Windows/AD ou login e senha do SQL Server. Configure uma vez
e execute T-SQL diretamente por Python, sem montar requisições `requests` ou administrar conexões
JDBC no cliente.

![Aplicação Python → GoData → SQL Server](docs/assets/godata-architecture.png)

```text
Aplicação Python ── API key ──> GoData ── Windows/AD ou login SQL ──> SQL Server
```

O cliente não envia nem recebe a credencial do domínio. O GoData não interpreta, filtra ou
restringe o SQL: cada comando é encaminhado ao SQL Server e executado com as permissões da conta
Windows que hospeda o serviço ou do usuário SQL informado.

## SDK Python: começo rápido

Para a versão publicada no PyPI, instale o pacote:

```bash
pip install godata-sdk
```

Para usar imediatamente a versão mais recente deste repositório:

```bash
pip install "godata @ git+https://github.com/wanbnn/godata.git@main"
```

Crie uma engine apontando para a URL do GoData, a API key e o servidor/banco SQL desejados:

```python
from godata import create_engine

engine = create_engine(
    url="https://godata.suaempresa.com",
    api_key="sua-api-key",
    server="sqlserver01\\PRODUCAO",
    database="ERP",
)
```

Para autenticação própria do SQL Server, informe `username` e `password` na engine:

```python
engine = create_engine(
    url="https://godata.suaempresa.com",
    api_key="sua-api-key",
    server="sqlserver01",
    database="ERP",
    username="usuario_sql",
    password="senha_sql",
)
```

Informe os dois campos juntos. Sem eles, a conexão continua usando Windows/AD.
O servidor SQL deve aceitar autenticação SQL Server (modo misto). A API key continua
sendo a credencial de acesso ao GoData. Nas chamadas HTTP diretas a `POST /v1/query`
e `POST /v1/queries`, envie `username` e `password` no JSON junto com `server`,
`database` e `query`. As credenciais são enviadas no corpo da submissão e não fazem
parte das respostas dos jobs. Os endpoints de discovery continuam usando Windows/AD.

Use `query` (ou seu alias `execute`) para qualquer T-SQL. Os parâmetros usam `?`, como no JDBC:

```python
result = engine.query(
    "SELECT id, nome FROM dbo.clientes WHERE ativo = ?",
    [True],
)

for cliente in result.mappings():
    print(cliente["id"], cliente["nome"])
```

Alterações seguem a mesma interface e são confirmadas pelo GoData quando bem-sucedidas:

```python
result = engine.execute(
    "UPDATE dbo.clientes SET ativo = ? WHERE id = ?",
    [False, 42],
)
print(result.rows_affected)
```

Também são aceitos procedures, DDL e lotes:

```python
engine.query("EXEC dbo.recalcular_faturas ?", ["2026-09-01"])
engine.query("CREATE TABLE dbo.exemplo (id int PRIMARY KEY); INSERT INTO dbo.exemplo VALUES (1);")
```

`result.rows` contém vetores, `result.mappings()` retorna dicionários, `result.first()` traz a
primeira linha e `result.rows_affected` informa linhas afetadas quando fornecido pelo SQL Server.
Quando um lote retornar múltiplos conjuntos, o primeiro é devolvido.

## Instalação automática no Windows

No PowerShell, instale com:

```powershell
irm https://raw.githubusercontent.com/wanbnn/godata/main/install.ps1 | iex
```

No Prompt de Comando (CMD), use `curl`:

```bat
curl.exe -fsSL https://raw.githubusercontent.com/wanbnn/godata/main/install.bat -o "%TEMP%\godata-install.bat" && call "%TEMP%\godata-install.bat"
```

Ou, quando `wget.exe` estiver disponível:

```bat
wget.exe -q https://raw.githubusercontent.com/wanbnn/godata/main/install.bat -O "%TEMP%\godata-install.bat" && call "%TEMP%\godata-install.bat"
```

O instalador baixa o GoData em `%LOCALAPPDATA%\GoData`, localiza ou instala Python 3.11+, instala
o Java 21 portátil e o Microsoft JDBC Driver 13.2.1 com a DLL de autenticação integrada, cria o ambiente virtual (Cloudflared é opcional) e
gera uma API key criptograficamente aleatória. Uma reinstalação preserva a chave; para
substituí-la, baixe o `install.ps1` e execute-o com `-RotateApiKey`.

A instalação automática grava estes padrões:

```env
GODATA_JDBC_JAR=bin/jdbc/mssql-jdbc.jar
GODATA_JDBC_AUTH_DIR=bin/jdbc
GODATA_JVM_PATH=bin/java/bin/server/jvm.dll
GODATA_ENCRYPT=true
GODATA_TRUST_SERVER_CERTIFICATE=true
GODATA_CONNECTION_TIMEOUT_SECONDS=2048
GODATA_QUERY_TIMEOUT_SECONDS=0
GODATA_MAX_CONCURRENT_QUERIES=10
GODATA_QUERY_JOB_TTL_SECONDS=3600
GODATA_SSE_HEARTBEAT_SECONDS=15
```

Ao entrar no Windows, uma janela inicia o GoData e mostra a API key, a URL local e o status do provedor remoto, quando configurado. A janela deve permanecer aberta. O instalador tenta registrar o startup,
nesta ordem:

1. tarefa interativa no Agendador de Tarefas;
2. chave `Run` do usuário no Registro;
3. atalho direto para o launcher Python na pasta Startup do usuário.

Todos os métodos são verificados antes de o instalador concluir. Políticas corporativas podem
bloquear CMD, PowerShell, downloads ou todos os mecanismos de startup; essas restrições do
Windows não podem ser contornadas pelo instalador. O instalador JDBC utiliza Java portátil e não instala o ODBC. A instalação automática requer Python Windows x64.

## Requisitos

- Windows Server ou Windows 10/11 ingressado no domínio;
- Python 3.11 ou superior;
- Java 21, Microsoft JDBC Driver for SQL Server e DLL de autenticação integrada (Windows x64);
- Cloudflared opcional, somente se escolhido como provedor de túnel;
- uma conta AD dedicada, com as permissões necessárias nos bancos acessados.

> As consultas são executadas com as permissões da conta AD do serviço. Restrinja essa conta
> ao mínimo necessário e não exponha a API para redes não confiáveis.

## Instalação com PRPM

Para executar o servidor sem o instalador, disponibilize o JAR JDBC, Java e, no Windows, a DLL de autenticação integrada nas localizações configuradas abaixo. O SDK HTTP não precisa iniciar uma JVM.

Com o `prpm` disponível, dentro desta pasta:

```powershell
prpm install
Copy-Item .env.example .env
```

O `prpm install` cria a `.venv`, resolve dependências normais e de desenvolvimento e grava
as versões exatas em `prpm.lock`. Para iniciar o servidor de desenvolvimento com reload:

```powershell
prpm run dev
```

Para iniciar sem reload:

```powershell
prpm run start
```

O GoData carrega automaticamente o arquivo `.env` da pasta em que o comando é executado.
Variáveis definidas diretamente no ambiente do processo têm precedência sobre o arquivo.
Se preferir, defina-as no PowerShell antes de iniciar:

```powershell
$env:GODATA_API_KEY = "uma-chave-aleatoria-com-pelo-menos-24-caracteres"
$env:GODATA_JDBC_JAR = "bin/jdbc/mssql-jdbc.jar"
$env:GODATA_JDBC_AUTH_DIR = "bin/jdbc"
$env:GODATA_JVM_PATH = "bin/java/bin/server/jvm.dll"
$env:GODATA_ENCRYPT = "true"
$env:GODATA_TRUST_SERVER_CERTIFICATE = "true"

prpm run dev
```

Abra `http://localhost:4400/docs` para consultar o OpenAPI/Swagger.


## GoData Relay (sem Cloudflared)

O relay é um servidor Python/FastAPI hospedado em infraestrutura própria e autorizada.
O agente GoData conecta-se por WSS, com autenticação individual, mantendo a API local
funcional mesmo quando o relay estiver indisponível. Não encaminha TCP genérico nem outros
hosts/portas. Somente as rotas GoData de consulta, discovery, jobs e health são permitidas.

### Servidor (VPS)

Instale o repositório em um ambiente virtual Python 3.11+ e configure um registro de agentes.
Cada agente necessita de um token independente, além da API key já gerada no Windows.
Gere tokens com `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
Exemplo (substitua TODOS os valores, não use credenciais reais no Git):

```bash
python -m venv .venv
source .venv/bin/activate
pip install .
export GODATA_RELAY_AGENTS='{"empresa01":{"token":"SUBSTITUA_POR_TOKEN_ALEATORIO","api_key":"SUBSTITUA_PELA_API_KEY_DO_AGENT"}}'
uvicorn godata.relay_server:app --host 127.0.0.1 --port 8080 --workers 1 --ws-max-size 2097152 --no-access-log
```

Em produção, forneça o registro por um secret manager ou arquivo de ambiente protegido,
execute como usuário sem privilégios e configure HTTPS com certificado válido em um proxy
reverso (por exemplo, Caddy). Exemplo de Caddyfile, com domínio e DNS próprios:

```caddyfile
relay.exemplo.com {
    reverse_proxy 127.0.0.1:8080 {
        flush_interval -1
    }
}
```

Não exponha diretamente a porta 8080. Use apenas um worker: as sessões são mantidas em memória.
O relay é um intermediário confiável e vê requisições e respostas em texto claro após TLS;
restrinja acesso, não registre conteúdo/credenciais e use políticas de rede aprovadas.
Não use o relay para contornar bloqueios corporativos. Para dados sensíveis, avalie controles
adicionais (mTLS, segregação de infraestrutura, auditoria e regras de acesso por cliente).

### Agente Windows

Depois da instalação normal, edite `%LOCALAPPDATA%\GoData\.env`:

```env
GODATA_TUNNEL_PROVIDER=relay
GODATA_RELAY_URL=wss://relay.exemplo.com
GODATA_RELAY_AGENT_ID=empresa01
GODATA_RELAY_TOKEN=SUBSTITUA_POR_TOKEN_ALEATORIO
```

Mantenha a API key existente (deve coincidir com o registro da VPS). Reinicie o launcher
GoData. A URL estável do SDK passa a ser `https://relay.exemplo.com/agents/empresa01`;
não é necessário modificar o SDK. O relay reconecta automaticamente com backoff.
A API local continua em `http://127.0.0.1:4400`. Swagger permanece apenas local.

Modos: `auto` (relay se configurado, senão local), `relay`, `local`,
`cloudflare`, `ssh-auto`, `localhostrun` e `serveo`. O instalador preserva a configuração do relay e a API key
ao reinstalar; para optar pelo Cloudflared, baixe o instalador e execute
` .\install.ps1 -TunnelProvider cloudflare`. Se o binário falhar, o modo local permanece.
Não há fallback automático para um provedor público. Uma instalação sem configuração remota
não terá URL pública até que um provedor autorizado seja configurado.

O protocolo v1 usa streaming de respostas (inclusive SSE), até 16 requisições simultâneas por
agente, corpo de até 1 MiB por requisição e timeout de início de resposta de 60 s
(3600 s para o endpoint síncrono), com 120 s de inatividade durante streaming. Para operações
longas, prefira jobs assíncronos e reutilize a Idempotency-Key. Não há reenvio automático de
consultas após desconexões: a execução pode ter sido concluída no banco.

## Túneis SSH públicos opcionais (localhost.run e Serveo)

O comando de instalação padrão solicita autorização interativa para estes provedores
quando não há relay ou preferência anterior configurada. Responder `s` seleciona
`ssh-auto`, gravado no .env; recusar mantém o modo local. Para mudar uma instalação
existente, execute:

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/wanbnn/godata/main/install.ps1))) -TunnelProvider ssh-auto
```

Use apenas em redes autorizadas e para testes sem dados sensíveis: o provedor externo
termina HTTPS e pode ler a API key, consultas e resultados. Não use para contornar
restrições de segurança. O GoData não instala OpenSSH nem muda regras de firewall.
São necessários o cliente OpenSSH e ssh-keyscan, disponíveis como recurso opcional
do Windows. Se indisponíveis ou não autorizados, a API continua local.

O modo ssh-auto tenta localhost.run primeiro e Serveo depois. Só mantém um túnel
cuja URL HTTPS passe na verificação /health, sem enviar API key. Valida as chaves
SSH com fingerprints oficiais e não usa credenciais SSH pessoais. Se o processo
SSH cair, tenta o outro provedor; se ambos falharem, permanece local.
Os modos localhostrun e serveo permitem selecionar somente um provedor.
As URLs gratuitas são temporárias e podem mudar. Consulte a janela do GoData.
O SDK deste repositório inclui o header de API recomendado pelo Serveo.

Documentação: [localhost.run](https://localhost.run/docs/security) e
[Serveo](https://serveo.net/docs/). Alterações de host key exigem atualização
verificada dos pins. Não há fallback para outros destinos ou portas.

## Cloudflare Tunnel

O GoData escuta apenas em `127.0.0.1:4400`; o acesso externo pode passar pelo GoData Relay ou pelo
[`cloudflared`](https://github.com/cloudflare/cloudflared), quando autorizado. Para criar um endereço temporário
de teste, mantenha `prpm run dev` ou `prpm run start` em execução e, em outro terminal, rode:

```powershell
prpm run tunnel
```

O comando exibe uma URL aleatória `https://*.trycloudflare.com`. Esse modo não exige conta,
mas é destinado somente a testes.

Para produção, autentique e crie um túnel nomeado:

```powershell
cloudflared tunnel login
cloudflared tunnel create godata
cloudflared tunnel route dns godata godata.seudominio.com
Copy-Item cloudflared/config.yml.example cloudflared/config.yml
```

Edite `cloudflared/config.yml` com o UUID do túnel, o caminho do arquivo de credenciais e o
hostname criado. O arquivo local é ignorado pelo Git. Depois, com o GoData em execução, inicie
o túnel:

```powershell
prpm run tunnel-prod
```

Em produção, configure `prpm run start` e `prpm run tunnel-prod` como serviços Windows sob as
contas apropriadas. A porta 4400 não precisa ser liberada no firewall, pois o `cloudflared`
estabelece uma conexão de saída com a Cloudflare. Mantenha a exigência de `X-API-Key` e, se o
endpoint não for público, aplique também uma política do Cloudflare Access.

Em produção, execute esse comando como serviço Windows sob a conta de domínio dedicada. A
conta do serviço precisa ter `Log on as a service`, acesso de rede ao SQL Server e o login
correspondente provisionado no SQL Server. Não use `--reload` em produção.

## API HTTP (opcional)

O SDK usa a API assíncrona por padrão. A submissão retorna imediatamente, portanto uma consulta
longa não depende de manter a requisição HTTP original aberta:

```http
POST /v1/queries HTTP/1.1
Host: godata.interno:4400
X-API-Key: sua-chave
Idempotency-Key: identificador-unico-da-operacao
Content-Type: application/json

{
  "server": "sqlserver01",
  "database": "ERP",
  "query": "EXEC dbo.processamento_longo ?",
  "parameters": [42]
}
```

A resposta é `202 Accepted` e contém um `query_id`. Use os endpoints abaixo para acompanhar,
recuperar o resultado ou cancelar a execução:

```text
GET    /v1/queries/{query_id}
GET    /v1/queries/{query_id}/result
GET    /v1/queries/{query_id}/events
DELETE /v1/queries/{query_id}
```

O endpoint `events` usa Server-Sent Events (SSE), emite mudanças de estado e envia heartbeat no
intervalo definido por `GODATA_SSE_HEARTBEAT_SECONDS`. A queda dessa conexão não cancela a query;
o cliente pode reconectar ou continuar consultando o estado. Jobs concluídos e seus resultados
permanecem disponíveis em memória durante `GODATA_QUERY_JOB_TTL_SECONDS`. Uma reinicialização do
processo remove os jobs mantidos em memória.

Envie sempre um `Idempotency-Key` estável ao repetir uma submissão cuja resposta tenha se perdido,
principalmente para `INSERT`, `UPDATE`, DDL e procedures. Repetir a chave com o mesmo conteúdo
retorna o job original; reutilizá-la com outro conteúdo retorna HTTP 409.

O endpoint síncrono anterior continua disponível para compatibilidade:

```http
POST /v1/query HTTP/1.1
Host: godata.interno:4400
X-API-Key: sua-chave
Content-Type: application/json

{
  "server": "sqlserver01",
  "database": "ERP",
  "query": "SELECT TOP (100)\n    id,\n    nome\nFROM dbo.clientes\nWHERE ativo = ?\nORDER BY nome",
  "parameters": [true]
}
```

Exemplo de resposta:

```json
{
  "request_id": "fdcd635b-1913-41cf-956d-64a4f64ea3fa",
  "columns": ["id", "nome"],
  "rows": [[1, "Empresa A"], [2, "Empresa B"]],
  "row_count": 2,
  "rows_affected": 0,
  "truncated": false,
  "elapsed_ms": 18
}
```

Uma query pode ocupar quantas linhas forem necessárias: no JSON, cada quebra de linha é
representada por `\n`. Não há whitelist, parser ou limite de tamanho de SQL no GoData: são
aceitos comandos T-SQL de leitura e escrita, procedures, DDL e lotes com múltiplas instruções.
Para comandos que não retornam dados, `columns` e `rows` ficam vazios e `rows_affected` informa
o total de linhas afetadas quando o SQL Server o disponibiliza.
Quando um lote produz mais de um conjunto de resultados, a resposta contém o primeiro deles.

Os parâmetros usam marcadores `?` do JDBC. Valores `decimal` são retornados como string para
preservar precisão; datas usam ISO 8601; binários usam Base64. Os dados são retornados como
vetores para preservar colunas duplicadas no resultado.

## Discovery de metadados

Os endpoints de discovery exigem o mesmo header `X-API-Key` e mostram somente objetos visíveis
para a conta Windows que executa o GoData:

```text
GET /v1/discovery/databases?server=sqlserver01
GET /v1/discovery/schemas?server=sqlserver01&database=ERP
GET /v1/discovery/tables?server=sqlserver01&database=ERP&schema=dbo
GET /v1/discovery/columns?server=sqlserver01&database=ERP&schema=dbo&table=clientes
```

O parâmetro `schema` em `/tables` é opcional; sem ele, tabelas e views de todos os schemas
visíveis são retornadas. Os endpoints também estão disponíveis para teste interativo em `/docs`.

## Controles operacionais

- `X-API-Key`, comparada em tempo constante;
- parâmetros JDBC separados do SQL;
- conexão com `ApplicationIntent=ReadWrite` e commit após execução bem-sucedida;
- rollback e fechamento da conexão em caso de falha;
- timeout de conexão e de consulta;
- limite configurável de consultas simultâneas;
- `X-Request-ID` para correlação sem registrar a consulta ou os dados.

O banco **não é publicado diretamente** pelo GoData. O servidor HTTP fica acessível apenas no
loopback; o provedor remoto autorizado fornece a conexão externa com TLS, sem expor a porta 4400.

Por padrão, `GODATA_QUERY_TIMEOUT_SECONDS=0` permite que a consulta termine sem um limite
artificial de execução. Defina um valor positivo para impor um limite. O
`GODATA_CONNECTION_TIMEOUT_SECONDS` continua limitando separadamente a abertura da conexão.
`GODATA_MAX_CONCURRENT_QUERIES` também limita o número de jobs efetivamente executados; jobs
excedentes permanecem em `queued` sem bloquear uma conexão HTTP.

## Testes

Os testes não precisam de um SQL Server real:

```powershell
prpm install
prpm run test
```
