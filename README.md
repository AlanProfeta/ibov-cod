# ibovespa-eod — Reconstrução diária do Ibovespa

**Trabalho T3 — Aplicações de IA Generativa (1004767) · UFSCar · 2026/2**

O `ibovespa-eod` é uma aplicação de linha de comando (CLI), sem interface gráfica, para estudar engenharia de dados quantitativos no T3. Reconstrói o fechamento diário (EOD) do índice de retorno total em reais (BRL) e atualiza a série de forma incremental. A visão `PIT` preserva o que se sabia em cada pregão e a `REVISED` incorpora correções conhecidas até o corte escolhido. A entrega demonstra esse processo em **15 pregões sintéticos**, sem homologação de dez anos contra a B3.

| Verificação | Estado | Resultado da auditoria de entrega |
|---|---|---|
| CHK01 · Continuidade | `PASS` | 15 de 15 pregões em cada visão, sem lacunas ou datas extras. |
| CHK02 · Rebalanceamento | `PASS` | Duas transições em 04/01/2027, uma por visão, sem salto no índice. |
| CHK03 · Patrimônio | `WARN` | 28 de 30 quocientes brutos excederam `1e-6` ponto. Diferença máxima após arredondamento de publicação igual a zero. |
| CHK04 · Isolamento temporal | `PASS` | Os 15 fechamentos PIT respeitaram os respectivos cortes. |
| CHK05 · Idempotência | `PASS` | Os hashes SHA-256 de `pipeline_state` e `index_eod` permaneceram iguais após repetir `update`. |
| CHK06 · Referência | `WARN` | Média absoluta de 175,991333 pontos na PIT e zero na REVISED. Referências sintéticas e cobertura temporal limitada. |

**[Auditoria de entrega](reports/validation_report.json) — `WARN`, com 4 `PASS`, 2 `WARN` e nenhum `FAIL`.** A [execução registrada de `pytest -v`](docs/PROMPT_LOG.md) teve **57 testes aprovados e zero falhas** em Windows, Python 3.13.3 e pytest 8.4.1. Os integrantes e o relatório estão no documento de submissão do T3.

## O que foi feito e como foi feito

1. **Ingestão e armazenamento.** O módulo `ingest` confere o SHA-256 dos arquivos, lê CSV e COTAHIST em TXT ou ZIP e normaliza os preços por unidade de cotação. O [esquema SQLite](src/ibovespa_eod/storage/migrations/001_init.sql) organiza os registros em 14 tabelas e mantém a origem das revisões.
2. **Seleção temporal.** Em `PIT` (*point in time*), o limite é o menor instante entre `--as-of` e o fim do dia do pregão em São Paulo. Em `REVISED`, o sistema reaplica as correções conhecidas até `--as-of` às datas efetivas. A data de ingestão não comprova a publicação.
3. **Cálculo.** O motor puro usa `Decimal` em memória, sem acessar arquivos, banco ou rede. Calcula o valor da carteira, preserva o divisor como razão exata e publica o nível em pontos. Dividendos, juros sobre capital próprio (JCP), desdobramentos e grupamentos entram na referência de transição.
4. **Publicação e auditoria.** O pipeline coordena `bootstrap`, `update` e `rebuild`. Uma transação reúne novos insumos, posições, fechamentos e marcador de progresso. `validate` abre o banco em leitura e usa uma cópia descartável para o teste de idempotência.

A [arquitetura](arquitetura_ibovespa_eod.md) e a [especificação matemática](MATH_SPEC.md) cumprem conjuntamente o papel de documento de planejamento e arquitetura equivalente a `PROJETO.md`. O [registro das quatro etapas](docs/PROMPT_LOG.md) reúne decisões, testes e limitações.

```text
.
├── pyproject.toml                  Define o pacote, a CLI e as dependências.
├── src/ibovespa_eod/               Reúne os módulos da aplicação.
│   ├── cli.py                      Despacha os subcomandos.
│   ├── ingest/                     Verifica e normaliza os insumos.
│   ├── storage/                    Mantém o esquema e seleciona as versões.
│   ├── engine/                     Calcula as transições e os fechamentos.
│   ├── pipeline.py                 Coordena a atualização transacional.
│   └── validation.py               Executa as seis verificações.
├── data/seeds/                     Recebe o manifesto e os dados próprios.
├── data/local/                     Guarda bancos e cache gerados localmente.
├── tests/fixtures/incremental/     Contém os 15 pregões da demonstração.
├── tests/unit/                     Verifica componentes isolados.
├── tests/integration/              Exercita o pipeline e o auditor.
└── reports/validation_report.json  Registra o resultado da auditoria.
```

## Ambiente, dependências e instalação

Use **Python 3.11 ou superior**. O [`pyproject.toml`](pyproject.toml) declara `setuptools>=68` para a construção do pacote, `tzdata` apenas no Windows para os fusos horários e `pytest>=8` no grupo de desenvolvimento `dev`. SQLite e `decimal` fazem parte da biblioteca padrão.

Execute na raiz do projeto. Os comandos colocam o ambiente virtual no início do caminho de executáveis da sessão atual. Mantenha o mesmo terminal para a demonstração e a verificação.

**Windows · PowerShell**

```powershell
python --version
python -m venv .venv
$env:Path = "$PWD\.venv\Scripts;$env:Path"
python -m pip install -e ".[dev]"
ibovespa-eod --help
```

**Linux/macOS · Bash**

```bash
python3 --version
python3 -m venv .venv
export PATH="$PWD/.venv/bin:$PATH"
python -m pip install -e ".[dev]"
ibovespa-eod --help
```

**Instalação offline com `wheelhouse`.** Em uma máquina conectada com o mesmo sistema, arquitetura e versão do Python do destino, execute `python -m pip wheel --wheel-dir wheelhouse ".[dev]"` na raiz. Transfira o projeto e a pasta gerada `wheelhouse`. No destino, execute as etapas de criação do ambiente e ajuste de `PATH` acima. Substitua a instalação editável por `python -m pip install --no-index --find-links wheelhouse "ibovespa-eod[dev]"` e confira `ibovespa-eod --help`.

**Uso direto com `PYTHONPATH=src`.** Com as dependências já disponíveis, defina `$env:PYTHONPATH = "src"` no PowerShell ou `export PYTHONPATH=src` no Bash. Use `python -m ibovespa_eod.cli` no lugar de `ibovespa-eod` nos exemplos. Se o interpretador se chamar `python3`, use esse nome.

## Execução passo a passo

### Demonstração offline

Use o [manifesto incremental](tests/fixtures/incremental/manifest.csv). O [manifesto padrão](data/seeds/manifest.csv) contém só o cabeçalho. A amostra de 2024 em `tests/fixtures` atende aos testes de ingestão e não inclui a versão da metodologia exigida pelo pipeline.

Escolha **um** dos blocos. Cada execução cria um caminho novo para o banco. Isso permite voltar ao primeiro corte sem apagar dados ou retroceder o estado de uma execução anterior. Guarde a variável `$db` para consultar a série.

Cada `validate` substitui `reports/validation_report.json` no diretório de execução. Preserve uma cópia do relatório de entrega antes de rodar os comandos se quiser compará-lo depois.

**Windows · PowerShell**

```powershell
$pasta = "data/local/demo-" + [guid]::NewGuid().ToString()
$db = "$pasta/ibov.sqlite3"
$dados = @("--seeds", "tests/fixtures/incremental", "--local", $pasta, "--db-path", $db)

ibovespa-eod bootstrap --as-of 2026-12-16 --offline @dados
ibovespa-eod update --as-of 2027-01-30 --offline @dados
ibovespa-eod update --as-of 2027-01-30 --offline @dados
ibovespa-eod validate --offline @dados
$LASTEXITCODE

# Opcional após a auditoria inicial
ibovespa-eod rebuild --from 2027-01-04 --as-of 2027-01-30 --offline @dados
```

**Linux/macOS · Bash**

```bash
pasta="data/local/demo-$(python -c 'import uuid; print(uuid.uuid4())')"
db="$pasta/ibov.sqlite3"
dados=(--seeds tests/fixtures/incremental --local "$pasta" --db-path "$db")

ibovespa-eod bootstrap --as-of 2026-12-16 --offline "${dados[@]}"
ibovespa-eod update --as-of 2027-01-30 --offline "${dados[@]}"
ibovespa-eod update --as-of 2027-01-30 --offline "${dados[@]}"
ibovespa-eod validate --offline "${dados[@]}"
echo "$?"

# Opcional após a auditoria inicial
ibovespa-eod rebuild --from 2027-01-04 --as-of 2027-01-30 --offline "${dados[@]}"
```

O intervalo sintético vai de **11/12/2026 a 06/01/2027**. O corte de 30/01/2027 permite conhecer uma retificação posterior ao último pregão da amostra.

| Etapa observada | Arquivos novos | Partições de preços novas | Pregões calculados em PIT | Pregões calculados em REVISED |
|---|---:|---:|---:|---:|
| `bootstrap` até 16/12/2026 | 11 | 4 | 4 | 4 |
| `update` até 30/01/2027 | 16 | 11 | 11 | 13 |
| Repetição de `update` no mesmo corte | 0 | 0 | 0 | 0 |

**Por que a REVISED calculou dois pregões a mais?** Na simulação, a retificação de 08/01/2027 mudou o dividendo de VALE3 de 0,30 para 0,50 por ação, com efeito em 15/12/2026. A REVISED refez 15 e 16/12 antes de calcular os onze pregões novos. Para 15/12, o nível ficou em **124.837,81** na PIT e **125.038,07** na REVISED.

### Comandos e opções

| Comando ou opção | Função |
|---|---|
| `bootstrap` | Inicia a série pela âncora oficial elegível, com a carteira e os preços do primeiro pregão. |
| `update` | Incorpora novas partições e retoma o cálculo na primeira divergência detectada. |
| `rebuild` e `--from` | Reconstrói desde a âncora ou desde a primeira sessão a partir da data indicada. O trecho anterior precisa estar íntegro. |
| `validate` | Audita a publicação, apresenta uma tabela no terminal e grava o JSON. |
| `ingest` | Importa o manifesto inteiro e confere os hashes. Nesse comando, `--as-of` limita a consulta exibida. |
| `collect` | Tenta baixar e validar um ZIP diário COTAHIST. Requer `--as-of` e acesso à rede. |
| `--lookback` | Define quantos pregões publicados conferir. O padrão é 5. Para chegadas tardias com publicação antiga fora da janela, amplie-a ou use `rebuild --from`. |
| `--view` | Escolhe `pit`, `revised` ou `both`, o padrão. Audite as mesmas visões que publicou. |
| `--as-of` | Aceita uma data ou instante ISO com fuso. Sem essa opção, o cálculo usa o relógio atual e `validate` usa o corte salvo de cada visão. |
| `--offline` | Restringe a execução aos recursos locais. É incompatível com `collect`. |
| `--db-path` | Escolhe o arquivo SQLite. Por padrão, ele se chama `ibovespa.sqlite3` na pasta local. |
| `--local` e `--seeds` | Definem a pasta de cache e a pasta do manifesto. Os padrões são `data/local` e `data/seeds`. |

### Coleta online e dados próprios

Com acesso à rede, execute `ibovespa-eod collect --as-of 2024-06-10 --local data/local`. Se o ZIP for válido, a CLI informa a contagem de cotações, o caminho e o SHA-256. O arquivo fica separado do banco. **As duas tentativas registradas**, para 10/06/2024 e 16/12/2026, **retornaram HTTP 403**. O teste de sucesso utilizou transporte simulado e um ZIP local.

Para trabalhar com dados próprios, prepare os oito conjuntos do [manifesto de exemplo](tests/fixtures/incremental/manifest.csv) — `sessions`, `instruments`, `aliases`, `methodology`, `portfolios`, `events`, `reference` e `prices`. A coleta cobre apenas a tentativa de obter cotações. Os demais conjuntos exigem preparação local. Use CSV UTF-8 com cabeçalho, vírgula e ponto decimal, e TXT ou ZIP para preços. Registre caminho relativo, fonte, cobertura, publicação comprovada e SHA-256 de cada arquivo no `manifest.csv`. Confira a [base de unidades e JCP](tests/fixtures/incremental/reference/methodology.csv) e a vigência dos identificadores. Aponte `--seeds` para essa pasta e use outro banco.

## Guia de verificação caixa-preta

Os passos a seguir usam apenas o terminal, o banco e o relatório. Execute o bloco correspondente na mesma sessão da demonstração para reutilizar `dados` e `db`. Confira primeiro o resultado da suíte e depois o código de saída da auditoria.

**Windows · PowerShell**

```powershell
pytest -v
ibovespa-eod validate --offline @dados
$codigo = $LASTEXITCODE
$rel = Get-Content -Raw -Encoding UTF8 reports/validation_report.json | ConvertFrom-Json
$codigo
$rel.status
$rel.checks.CHK03.metrics
$rel.checks.CHK05.metrics.before
$rel.checks.CHK05.metrics.after
$rel.checks.CHK06.metrics
```

**Linux/macOS · Bash**

```bash
pytest -v
ibovespa-eod validate --offline "${dados[@]}"
codigo=$?
echo "$codigo"
python -m json.tool --no-ensure-ascii reports/validation_report.json
```

**Consulta direta da série em SQLite.** O comando funciona nos dois terminais com `$db` definido. Abre o arquivo em modo de leitura, lista data, visão, nível e retorno por índice e evita criar um banco vazio se o caminho estiver incorreto.

```sh
python -c "import sqlite3, sys; con = sqlite3.connect('file:' + sys.argv[1] + '?mode=ro', uri=True); print(*con.execute('SELECT index_id, trade_date, view, points, daily_return FROM index_eod ORDER BY trade_date, view'), sep=chr(10))" "$db"
```

A consulta deve listar 30 linhas. Na âncora de cada visão, `daily_return` aparece como `None` porque não há pregão anterior observado. Os demais retornos são frações. Em 04/01/2027, procure o retorno `0` nos dois registros.

### Códigos de saída de `validate`

| Código | Interpretação |
|---:|---|
| `0` | Nenhuma verificação falhou. Leia os alertas mesmo quando o comando termina com sucesso. |
| `1` | Pelo menos uma verificação retornou `FAIL`. Consulte `errors` no JSON. |
| `2` | Erro operacional ou de argumentos, como banco inexistente. Um relatório anterior pode permanecer no disco. Confira `generated_at`, `database` e `cutoffs`. |

### Como interpretar cada verificação

`PASS` indica que a condição foi atendida no escopo verificado. `WARN` sinaliza uma ressalva, comparação incompleta ou ausência de caso observável. `FAIL` indica inconsistência ou falha ao executar a verificação. Os decimais do JSON são textos para preservar a precisão.

| Verificação | Critério e diagnóstico | Como investigar |
|---|---|---|
| CHK01 · Calendário | Exige um fechamento por sessão encerrada em cada visão, marcador coerente e integridade SQLite. Lacunas, sobras ou chaves inconsistentes falham. | Examine `missing` e `extra`. Compare `session` com uma fonte externa para encontrar pregões ausentes do próprio calendário. |
| CHK02 · Divisor | Na troca de carteira, exige igualdade exata entre o nível anterior e a nova carteira avaliada a preços de referência, dividida pelo novo divisor. Confere o retorno pelos preços. Sem troca observável, emite alerta. | Confira quantidades pós-evento, preço anterior do entrante e eventual aplicação duplicada de proventos ou split. |
| CHK03 · Patrimônio | Reconcilia posições, valor da carteira, divisor e pontos. Distingue o alerta de arredondamento bruto de uma falha na publicação ou na composição. | Compare `raw_above_tolerance`, `max_raw_difference` e `max_published_difference` com a regra descrita abaixo. |
| CHK04 · Isolamento PIT | Refaz a seleção de insumos publicados até o corte e confere as revisões usadas. Se a PIT estiver fora do escopo, emite alerta. | Verifique `published_at`, fuso, versões de calendário, metodologia, carteira, eventos, âncora, preços e identificadores. |
| CHK05 · Idempotência | Repete `update` no mesmo corte em uma cópia. Mudança em qualquer hash ou erro na repetição gera falha. | Compare `before` e `after` para `pipeline_state` e `index_eod`. Use o mesmo manifesto da carga. |
| CHK06 · Referência | Mede diferenças de nível por visão. Divergências, cobertura incompleta e dados sintéticos geram alertas. Referências inválidas podem causar falha. | Confira `compared`, `expected`, `missing` e `published_after_eod`. Sem pares válidos, as métricas são nulas. |

## Usabilidade atual para pesquisa quantitativa

**Pronto para uso hoje.** A demonstração offline permite reproduzir a auditoria determinística das regras contábeis do índice, observar o efeito de uma retificação e estudar ingestão incremental, versionamento temporal e precisão de `Decimal`.

**O que falta para usar diretamente em pesquisa e estratégias.** O projeto não automatiza a obtenção dos oito conjuntos reais da B3. Também não fornece exportação para matrizes em `pandas` ou arquivos Parquet para modelos como Black-Litterman ou aprendizado de máquina. Séries macroeconômicas, como CDI e Selic, custos de transação e restrições de liquidez precisariam ser incorporados para avaliar estratégias.

## Balanço crítico

### O que deu certo

- **Reprodutibilidade.** Os testes compararam a atualização incremental com uma reconstrução em banco independente. Coincidiram as 30 linhas de `index_eod` e as 90 posições. A diferença máxima foi de 0,00 ponto.
- **Continuidade.** Em 04/01/2027, OLDV3 saiu e ITUB4 entrou. PETR4 teve dividendo, JCP e desdobramento. Com fechamentos iguais aos preços ex-teóricos, o retorno foi exatamente zero. As visões conservaram os níveis de 126.808,43 pontos na PIT e 127.011,85 na REVISED.
- **Isolamento e retomada.** A retificação de VALE3 preservou o histórico PIT. A repetição de `update` não importou arquivos e manteve os dois hashes. Uma falha simulada durante a publicação da segunda visão reverteu a transação.

### CHK03 · Por que o arredondamento gera alerta

O nível bruto é o valor da carteira `V` dividido pelo divisor `D`. A publicação usa `ROUND_HALF_UP` com duas casas decimais. Dois níveis publicáveis consecutivos distam 0,01 ponto. Arredondar para o mais próximo pode deslocar o quociente em até **0,005 ponto**, metade desse intervalo. A tolerância bruta de `1e-6` ponto é menor que esse limite.

No [relatório da entrega](reports/validation_report.json), **28 das 30** linhas ultrapassaram a tolerância bruta. O valor exato registrado em `max_raw_difference` foi `0.00496489468405215646940822467402206619859579` ponto. Após aplicar a regra de publicação, `max_published_difference` foi `0`. O alerta preserva a distinção entre o quociente de trabalho e o número publicado.

### CHK06 · Diferença de nível e cobertura

Aqui, *tracking error* mede a **diferença absoluta de nível**. Para cada par, o auditor calcula `abs(pontos − referência)` em pontos e divide essa diferença pela referência, multiplicando por 10.000, para obter pontos-base (bps). As médias e os máximos abaixo estão apresentados com seis casas. A métrica não estima a volatilidade anualizada dos retornos ativos.

| Visão | Pares | Média em pontos | Máximo em pontos | Média em bps | Máximo em bps |
|---|---:|---:|---:|---:|---:|
| PIT | 15/15 | 175,991333 | 204,320000 | 13,880591 | 16,016539 |
| REVISED | 15/15 | 0,000000 | 0,000000 | 0,000000 | 0,000000 |

A referência usada para comparar os pregões de 15/12/2026 a 06/01/2027 foi publicada no cenário em 08/01/2027. O auditor pode compará-la posteriormente com a PIT sem usá-la para recalcular aqueles fechamentos. O erro zero na REVISED comprova apenas consistência interna com os dados sintéticos. **Não há cobertura de calendário comprovada de 07/01 a 30/01/2027**. O resultado de 15/15 em CHK01 vale para as sessões cadastradas.

### Limites da validação histórica

O bloqueio HTTP 403 impediu confirmar a coleta online de cotações. Para homologar dez anos contra a B3, ainda são necessários calendários e fechamentos oficiais independentes, carteiras definitivas e extraordinárias com quantidades por vigência, preços e identificadores históricos de ativos deslistados, datas comprovadas de publicação e regras metodológicas e fiscais de JCP de cada período. Eventos como cisões, incorporações, subscrições e liquidação de frações exigem tratamento específico.

## Dados, segurança, licenças e uso de IA

- **Acesso.** A execução não exige credencial, token ou chave de API. A demonstração funciona sem rede após instalar as dependências.
- **Dados e licenças.** Os dados da demonstração são 100% sintéticos, inclusive os fechamentos de referência. Isso evita redistribuir séries proprietárias da B3. Após o HTTP 403, optou-se por não forçar a coleta por *scraping*. A distribuição de dados reais depende das condições da fonte. O repositório não declara uma licença de software.
- **IA generativa.** O desenvolvimento teve apoio de IA generativa, com especificações prévias, validação humana dos requisitos e testes automatizados. O [histórico técnico](docs/PROMPT_LOG.md) distingue as decisões humanas documentadas das escolhas de implementação e registra as falhas encontradas.
