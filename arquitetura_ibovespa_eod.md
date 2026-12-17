# Arquitetura da CLI de reconstrução do Ibovespa EOD

Aplicação em Python 3.11+ para reconstruir dez anos de fechamentos do Ibovespa, com uma observação por pregão e atualização incremental. O índice é de retorno total em reais. A fidelidade histórica depende da cobertura comprovada de carteiras, preços, eventos e regras vigentes.

## 1. Árvore de diretórios e arquivos

```text
ibovespa-eod/
├── pyproject.toml
├── src/ibovespa_eod/
│   ├── cli.py
│   ├── config.py
│   ├── clock.py
│   ├── pipeline.py
│   ├── ingest/
│   │   ├── prices.py
│   │   ├── portfolios.py
│   │   ├── events.py
│   │   └── market_reference.py
│   ├── storage/
│   │   ├── sqlite.py
│   │   └── migrations/
│   └── engine/
│       ├── methodology.py
│       ├── corporate_actions.py
│       ├── divisor.py
│       └── eod.py
├── data/
│   ├── seeds/
│   │   ├── manifest.csv
│   │   ├── portfolios/
│   │   ├── events/
│   │   └── reference/
│   └── local/
└── tests/
    ├── fixtures/
    ├── unit/
    └── integration/
```

## 2. Responsabilidades, escolhas e formatos

| Componente | Entrada → saída | Escolha e motivo |
|---|---|---|
| `cli.py`, `config.py`, `clock.py` | Comando, parâmetros e instante de referência → configuração da execução | `bootstrap` inicia o histórico, `update` atualiza, `rebuild` reprocessa desde uma data e `validate` verifica a série. `--as-of` fixa o instante simulado e `--offline` restringe as fontes a seeds e cache. O relógio injetável torna os testes reproduzíveis. |
| `ingest/prices.py` | Arquivos por período → fechamentos brutos normalizados | COTAHIST em ZIP com TXT de largura fixa. Preservar o original e separar mercado à vista em lote-padrão. Normalizar o preço por unidade de cotação antes do cálculo. |
| `ingest/portfolios.py` | Carteiras oficiais ou seeds → composição e quantidades por vigência | Priorizar quantidades teóricas oficiais. Identificar prévias, carteiras definitivas e mudanças extraordinárias. Pesos publicados com arredondamento têm utilidade para conferência, mas podem introduzir erro se usados para inferir quantidades. |
| `ingest/events.py`, `ingest/market_reference.py` | Fontes públicas e seeds → eventos, calendário, identificadores e fechamentos oficiais | Versionar dividendos, JCP, splits, grupamentos, reorganizações e cancelamentos. Resolver ticker e ISIN pela vigência. Usar o fechamento oficial como âncora inicial e referência de validação. |
| `storage/` | Registros normalizados e transações → histórico, cobertura e estado publicado | SQLite mantém a aplicação em um arquivo local, com chaves únicas, consultas temporais e publicação transacional. A carga principal consiste em leituras por pregão e escritas em lotes por uma única CLI. |
| `engine/` | Estado anterior, carteira, preços e eventos → pontos, retorno, divisor e posições | O motor recebe os dados já normalizados e calcula pregão a pregão, sem acesso a rede ou banco. Aplica a versão da metodologia vigente em cada data e permite testar os cálculos isoladamente. |
| `pipeline.py` | Cobertura das fontes, último pregão contíguo e lookback → dados a baixar, datas a recalcular e série publicada | Consulta lacunas e partições revisadas, carrega o estado anterior ao primeiro pregão afetado e publica toda a atualização em uma transação. |

### Formatos de armazenamento

- **Arquivos brutos.** Conservar os formatos entregues pelas fontes em `data/local/`, com hash SHA-256 para identificar conteúdo repetido e vincular registros normalizados ao original.
- **Seeds em CSV UTF-8.** Usar cabeçalho, vírgula como separador e ponto decimal. O manifesto registra caminho, fonte, período de cobertura, data de publicação quando comprovada e hash do arquivo. CSV facilita inspeção e criação de casos de teste pequenos.
- **Datas e valores.** Usar `AAAA-MM-DD` para pregões e timestamps ISO 8601 em UTC para publicação e ingestão. Interpretar limites de pregão em `America/Sao_Paulo`. Armazenar valores financeiros em texto decimal canônico no SQLite e calcular com `Decimal` no motor, com arredondamento explícito na publicação.

### Histórico e cálculo do EOD

A visão **PIT** seleciona os registros disponíveis no corte de cada pregão. A visão **revisada** reaplica, às respectivas datas efetivas, as correções conhecidas até o `--as-of`. O instante de ingestão registra a chegada ao banco. Um seed com data de publicação desconhecida deixa a cobertura PIT daquele trecho sem verificação.

O primeiro cálculo carrega a carteira, as posições e os preços de referência do pregão anterior ao intervalo. Se o divisor inicial precisar ser inferido, ele é dado pelo valor da carteira dividido pelo fechamento oficial desse pregão. Na troca de carteira, o **novo divisor** é o valor da nova carteira, avaliada na referência da transição, dividido pelo nível anterior do índice. Em seguida, o motor usa os preços brutos de fechamento para apurar a variação do pregão. Para proventos e mudanças de quantidade, aplica as regras e os preços ex-teóricos previstos na metodologia vigente, inclusive quando um evento coincide com o rebalanceamento.

Referências: [Metodologia do Ibovespa](https://www.b3.com.br/pt_br/market-data-e-indices/indices/indices-amplos/ibovespa-b3.htm) · [Manual de procedimentos da B3](https://www.b3.com.br/data/files/D5/70/03/E6/D3E7A9105B12E5A9AC094EA8/Manual-de-procedimentos-pt-br%20_Modelo%20Novo_%20nov25.pdf) · [Cotações históricas](https://www.b3.com.br/pt_br/market-data-e-indices/servicos-de-dados/market-data/historico/mercado-a-vista/cotacoes-historicas/) · [Fechamentos oficiais](https://sistemaswebb3-listados.b3.com.br/indexStatisticsPage/daily-evolution/IBOVESPA?language=pt-br)

## 3. Modelo do banco de dados

| Tabela | Chave primária | Dados essenciais |
|---|---|---|
| `source_artifact` | `(source, file_sha256)` | Identificador na fonte, cobertura, datas de publicação e ingestão, caminho local |
| `session` | `trade_date` | Indicador de pregão, horários de abertura e fechamento, versão do calendário |
| `instrument` | `instrument_id` | Tipo de ativo e emissor |
| `instrument_alias_version` | `(instrument_id, valid_from, revision_id)` | Ticker, ISIN, mercado, fim de vigência e publicação |
| `price_eod_version` | `(instrument_id, trade_date, source, revision_id)` | Fechamento bruto, fator de cotação, status e publicação |
| `portfolio_version` | `(index_id, effective_from, revision_id)` | Fim de vigência, publicação e tipo de carteira |
| `portfolio_member` | `(index_id, effective_from, revision_id, instrument_id)` | Quantidade teórica e peso oficial, quando disponível |
| `corporate_event_version` | `(event_id, revision_id)` | Ativo, tipo, data ex, data efetiva no índice, valor ou razão, status e publicação |
| `methodology_version` | `(index_id, effective_from, revision_id)` | Fim de vigência, publicação, regras e documento de origem |
| `index_reference_eod` | `(index_id, trade_date, revision_id)` | Fechamento oficial e publicação |
| `index_eod` | `(index_id, view, trade_date)` | Pontos, retorno, valor da carteira, divisor, versões usadas, hash dos insumos e corte |
| `index_position_eod` | `(index_id, view, trade_date, instrument_id)` | Quantidade teórica e preço de referência |
| `ingest_coverage` | `(source, dataset, partition_key)` | Intervalo coberto, completude, versão da partição ou cursor de revisão |
| `pipeline_state` | `(index_id, view)` | Último pregão contíguo publicado, corte e revisão do estado |

As tabelas de insumo guardam vínculo com o arquivo de origem. `revision_id` usa o identificador da fonte ou o hash do conteúdo normalizado. Em uma retificação, `event_id` permanece o mesmo, o que permite localizar tanto a data efetiva antiga quanto a nova. Uma reimportação com as mesmas chaves é idempotente. A publicação atualiza fechamentos, posições e marcador de progresso juntos. Se outra execução publicar antes, o plano é refeito sobre o novo estado.

## 4. Ordem de implementação e três riscos técnicos

1. **Inventariar as fontes.** Conferir as carteiras por vigência, a cobertura de eventos e o estado inicial anterior ao primeiro pregão. Registrar lacunas que impeçam verificar a reconstrução.
2. **Construir ingestão e banco usando fixtures offline.** Validar calendário, resolução de tickers, versionamento, reimportação e retomada após falha.
3. **Validar o motor em um intervalo curto.** Incluir rebalanceamento, provento e split, inclusive no mesmo pregão. Comparar pontos e retornos com a série oficial antes de reconstruir os dez anos.
4. **Ativar a atualização incremental.** Buscar pregões ausentes e revisões dentro do lookback configurável. Usar o cursor da fonte quando disponível e respeitar a menor partição publicada, que pode ser anual. Para correções antigas, usar reconciliação periódica ou `rebuild --from`. Recalcular desde o estado anterior ao primeiro pregão afetado e verificar que o resultado coincide com uma reconstrução integral para os mesmos insumos e corte.

| Risco | Como a arquitetura o reduz |
|---|---|
| **Viés de sobrevivência e acesso antecipado à informação** | Usa carteiras históricas com ativos deslistados, identidade por vigência e corte por publicação. |
| **Ajustes retroativos perdidos ou duplicados** | Preserva preços brutos e versões de eventos, detecta mudanças e reaplica o cálculo a partir do primeiro pregão afetado. |
| **Saltos artificiais e divergência do índice oficial** | Verifica continuidade do divisor na mesma referência econômica, aplica a metodologia de cada período e compara os resultados com fechamentos oficiais. |
