# Registro de implementação do ibovespa-eod

## Etapa 1 — Fundação, armazenamento e ingestão offline

**16 de dezembro de 2026**

### Objetivo e escopo

Criar a base Python 3.11+, persistir os insumos no SQLite e validar a ingestão local com dados sintéticos e consultas point-in-time (PIT). O workspace não continha `PROJETO.md`. A especificação usada foi [arquitetura_ibovespa_eod.md](../arquitetura_ibovespa_eod.md), que contém a árvore e as 14 chaves primárias solicitadas. A raiz do workspace representa a raiz do projeto.

A CLI oferece o comando `ingest`. O motor e o pipeline têm apenas assinaturas tipadas que lançam `NotImplementedError`. O cálculo do índice, o download de fontes e a publicação incremental ficam para as fases seguintes.

### Decisões técnicas

- A aplicação usa a biblioteca padrão e, no Windows, `tzdata` para o fuso `America/Sao_Paulo`. O grupo opcional `dev` inclui `pytest`.
- A migração `001_init.sql` cria as 14 tabelas com chaves primárias explícitas e não nulas. A própria chave primária garante a unicidade de cada combinação da arquitetura. As conexões habilitam chaves estrangeiras. Os membros herdam a origem pela versão da carteira.
- O manifesto usa os campos `dataset,path,source,coverage_start,coverage_end,published_at,sha256`. Os caminhos são relativos à pasta de seeds. O manifesto em `data/seeds` contém só o cabeçalho. O conjunto de demonstração está isolado em `tests/fixtures`.
- A carga valida o SHA-256 dos bytes originais, inclusive do ZIP. O cache em `data/local/raw` conserva cópias verificadas por hash. Uma falha reverte a transação de todo o manifesto. Cópias válidas podem permanecer no cache após a reversão.
- A identidade de arquivo é o par fonte e hash. A reimportação verifica os hashes novamente e preserva a primeira ingestão. Linhas repetidas em CSVs sobrepostos conservam a proveniência inicial. Dados divergentes com a mesma chave geram erro. Revisões de preços usam SHA-256 dos campos normalizados e da publicação. As demais versões usam os identificadores dos CSVs.
- Datas de pregão usam `AAAA-MM-DD`. Os timestamps em UTC têm seis dígitos de microssegundos. Uma data em `--as-of` indica o fim do dia em São Paulo. Um instante explícito precisa de fuso. O relógio de ingestão é injetável e independente do corte simulado.
- A ingestão conserva o histórico completo. A consulta `pit_rows` aplica `published_at <= as_of` antes de escolher a revisão mais recente por chave lógica. Empates usam a ordem decrescente de `revision_id`. Eventos são agrupados por `event_id` mesmo quando muda a data efetiva. Para membros, o corte é aplicado à carteira. A consulta informa o que era conhecido no instante solicitado. A escolha da carteira vigente para cada pregão caberá ao motor.

### Premissas de parsing e cobertura

Os CSVs usam UTF-8, cabeçalho, vírgula e ponto decimal. A publicação da linha tem precedência sobre a do manifesto. Se ambas faltarem, a publicação fica nula, o registro é excluído da consulta PIT e a partição é marcada como incompleta. A cobertura registra a verificação dos arquivos declarados. Ela não certifica a existência de todas as fontes históricas.

O parser segue o [leiaute COTAHIST da B3](https://www.b3.com.br/data/files/33/67/B9/50/D84057102C784E47AC094EA8/SeriesHistoricas_Layout.pdf). Lê TXT e membros TXT de ZIP em fluxo, confere 245 bytes por registro e inclui cabeçalho e trailer na contagem. Seleciona registros `01` com `CODBDI=02` e `TPMERC=010`. As posições abaixo são inclusivas e começam em 1.

| Campo | Posições | Tratamento |
|---|---|---|
| PREULT | 109–121 | Centavos convertidos para `Decimal` com duas casas implícitas |
| FATCOT | 211–217 | Inteiro positivo usado como divisor do preço bruto |
| CODISI | 231–242 | Identificação em conjunto com ticker, mercado e vigência inclusiva |

O banco guarda o preço bruto e o unitário em texto decimal canônico. Por exemplo, `7832.50 / 1000` resulta em `7.8325`. O preço recebe a publicação do arquivo. As fixtures usam partições diárias para permitir cortes entre pregões. Um pregão ausente ou uma identidade sem correspondência única interrompe a carga.

### Reprodução e resultado

No PowerShell, com as dependências disponíveis, execute na raiz do projeto.

```powershell
$env:PYTHONPATH = "src"
python -m ibovespa_eod.cli ingest --offline --seeds tests/fixtures --local data/local/demo --as-of 2024-06-07
python -m ibovespa_eod.cli ingest --offline --seeds tests/fixtures --local data/local/demo --as-of 2024-06-14
pytest -v
```

Os dados são sintéticos, inclusive os dez fechamentos de referência. Cobrem 3 a 14 de junho de 2024, com PETR4, VALE3, ITUB4 e OLDV3. OLDV3 tem cinco cotações anteriores à deslistagem. A segunda semana começa com mudança de carteira, desdobramento e JCP. Há uma retificação posterior de dividendo e um evento sem publicação comprovada.

Em um banco vazio, a primeira execução importou 16 arquivos e mostrou 20 preços PIT. A repetição importou zero arquivos novos e mostrou 35 preços no segundo corte. O wheel foi construído e instalado sem rede em diretório temporário. A CLI instalada aplicou a migração e reproduziu os 35 preços.

**Resultado de `pytest -v` em Windows, Python 3.13.3 e pytest 8.4.1 — 18 aprovados, zero falhas.** A suíte cobre schema, unicidade, hashes, rollback e retomada, reimportação, revisões sobrepostas, isolamento PIT, vigência dos identificadores, TXT e ZIP, normalização decimal, validação de registros, relógio e CLI offline.

## Etapa 2A — Especificação matemática do motor

**16 de dezembro de 2026**

### Objetivo e referências

Formalizar em [MATH_SPEC.md](../MATH_SPEC.md) a transição entre pregões e os critérios de aceitação para o motor em `decimal.Decimal`. Na ausência de `PROJETO.md`, foram usados a [arquitetura disponível](../arquitetura_ibovespa_eod.md), a migração da Fase 1 e as fontes oficiais da B3 citadas na especificação, em especial os itens 1.2, 1.3 e 2.1 a 2.3 do Manual de Definições e Procedimentos. A edição aplicável precisa ser identificada por vigência para cada período histórico.

### Fórmulas e decisões

- O valor de fechamento é $V_t=\sum_i q_{i,t}p_{i,t}$ e o nível é $I_t=V_t/D_t$. A âncora inferida usa $D_s=V_s/I_s^{\mathrm{oficial}}$ no pregão anterior.
- Por unidade antiga, $a_i$ agrega dividendos e JCP líquido. Para $f_i$ unidades novas por unidade antiga, $x_i=(c_i-a_i)/f_i$. Em mudança proporcional pura, $q_{i,t}=q_{i,s}f_i$ e $D_t=D_s$. Somente com dinheiro e sem troca de carteira, $D_t=D_s(1-\sum_i q_{i,s}a_i/V_s)$.
- Na colisão, congelar o estado anterior, selecionar revisões, converter os direitos, formar referências ex e fixar as quantidades efetivas pós-evento. Avaliar $B_t=\sum_i q_{i,t}x_i$ e conciliar o divisor uma vez por $D_t=B_t/I_s$. Assim, $B_t/D_t=I_s$ e $r_t=(V_t-B_t)/B_t$.
- A política do projeto usa 50 algarismos significativos para quocientes de trabalho e preserva o divisor como razão exata em `index_eod.versions` para a retomada. Publicar pontos com 2 casas e `ROUND_HALF_UP`, retorno fracionário com 12 casas e `ROUND_HALF_EVEN`. A política numérica e a ordem computacional são convenções do projeto.

### Fronteiras e verificações

A Fase 1 não explicita a base fiscal do JCP nem a unidade pré ou pós-evento das quantidades. Exigir comprovação para dados reais. Foram documentados cancelamentos, retificações, suspensão, preço especial de exclusão, razões não terminantes, referência ausente e ativo que entra ou sai na data ex.

O exemplo de colisão mantém 1.000 pontos antes e depois da troca e chega a 1.030 com a valorização de A. Na transição sintética de 07/06 para 10/06/2024, com `JCP01` líquido, `ITUB4` já desdobrada e âncora de 123.245,77, a conferência aritmética resultou em 123.899,98 pontos. A referência de 123.584,22 diverge em +315,76 pontos. Os dados de teste foram preservados.

Etapa exclusivamente documental. Nenhum código Python, schema ou fixture foi alterado. As verificações foram algébricas e numéricas, sem execução de `pytest`.

## Etapa 2B — Motor EOD e pipeline incremental

**17 de dezembro de 2026**

### Objetivo e implementação

Implementar o contrato de [MATH_SPEC.md](../MATH_SPEC.md) no [motor](../src/ibovespa_eod/engine/) e publicar cada visão com retomada determinística no [pipeline](../src/ibovespa_eod/pipeline.py). Como `PROJETO.md` continua ausente, a referência arquitetural foi [arquitetura_ibovespa_eod.md](../arquitetura_ibovespa_eod.md).

- O motor opera em memória com `Decimal`. Conserva o divisor como par coprimo `F,G`, soma as referências sem arredondar divisões periódicas e verifica a continuidade por multiplicação cruzada. Amplia a precisão dos cálculos exatos quando necessário. O arredondamento de publicação usa o resto da divisão para evitar duplo arredondamento.
- A nova classe de seed `methodology` preenche a tabela existente `methodology_version`. O [contrato sintético](../tests/fixtures/incremental/reference/methodology.csv) declara `ibov-total-v1`, JCP líquido, dinheiro por unidade antiga e quantidades oficiais pós-eventos. O motor exige a base conhecida. A carteira de destino substitui as posições transportadas no rebalanceamento.
- O padrão da CLI calcula `pit` e `revised` na mesma transação. `--view pit` e `--view revised` isolam as visões. O corte PIT é o menor entre o fim do dia civil de São Paulo e `--as-of`. Na revisada, todas as datas admitem revisões publicadas até `--as-of`. A seleção resolve a última revisão do evento antes de filtrar a data efetiva e o cancelamento.
- `BEGIN IMMEDIATE` precede a leitura do estado. A reserva de escrita protege o planejamento, a carga das novas partições, os fechamentos, as posições e o marcador contíguo. Uma falha reverte todas essas escritas. O cache pode reter cópias brutas validadas. A carga independente `ingest` continua conferindo todos os hashes. O pipeline dispensa a releitura dos arquivos previamente validados com o mesmo hash e metadados.
- `update` verifica os últimos `--lookback` pregões publicados, cinco por padrão. Compara o hash dos insumos selecionados e considera também lacunas e avisos de revisão desde o corte anterior, inclusive as datas antiga e nova de um evento deslocado. A partir da primeira divergência, recupera o par do divisor, as posições e os fechamentos da revisão usada na véspera. A cadeia de hashes inclui as versões e o estado anterior. Na visão revisada, o prefixo conciliado recebe o novo corte sem recálculo dos pontos.
- `rebuild` sem data reconstrói a série desde a âncora. `rebuild --from` preserva o trecho anterior e exige estado válido na véspera. Uma retificação detectada antes da data solicitada bloqueia a operação e informa a primeira data afetada. Para uma chegada tardia com publicação antiga fora da janela, ampliar o `lookback` ou reconstruir desde a data afetada.

### Cenário e resultados

O conjunto [incremental](../tests/fixtures/incremental/manifest.csv) é independente das fixtures de 2024 e contém 15 pregões sintéticos entre 11/12/2026 e 06/01/2027. O corte final de 30/01 limita a informação disponível. A última sessão da amostra é 06/01. As fontes são locais e não há consulta de mercado pela rede.

| Execução sobre banco inicialmente vazio | Partições novas de preço | Pregões PIT calculados | Pregões REVISED calculados |
|---|---:|---:|---:|
| `bootstrap --as-of 2026-12-16` | 4 | 4 | 4 |
| `update --as-of 2027-01-30 --lookback 2` | 11 | 11 | 13 |
| Repetição do mesmo `update` | 0 | 0 | 0 |

Em 08/01, a revisão do dividendo de VALE3 de 15/12 alterou o valor de 0,30 para 0,50 por ação. O fechamento de 15/12 permaneceu em 124.837,81 no PIT e passou a 125.038,07 no REVISED. O recálculo da visão revisada incluiu 15 e 16/12 e seguiu pelos onze pregões novos.

Em 04/01, OLDV3 saiu e ITUB4 entrou. PETR4 destacou dividendo de 0,60 e JCP líquido de 0,20, com desdobramento de uma em duas ações. Sua referência foi `(40 - 0.60 - 0.20) / 2 = 19.60`. VALE3 destacou JCP de 0,30. Os fechamentos coincidiram com as referências e o retorno foi exatamente zero nas duas visões. O teste compara os níveis antes do arredondamento.

**Equivalência comprovada nas fixtures.** As 30 linhas de `index_eod` e as 90 posições coincidiram integralmente com o `rebuild` em banco independente. Diferença máxima de 0,00 ponto. A visão revisada também coincidiu com os 15 fechamentos sintéticos de referência.

### Verificação e ajustes

Foram adicionados índices SQLite para cotação por pregão, cursor de publicação e eventos por data. A verificação de reconstrução parcial passou a proteger o prefixo contra retificações anteriores. A suíte também simula uma falha durante a publicação da segunda visão, uma data efetiva deslocada, uma cotação ausente e a chegada tardia de uma revisão sem avanço do corte. Os testes do motor cobrem o isolamento de dependências, os exemplos da especificação, grupamento, razões periódicas, coeficientes longos e empates de arredondamento.

**`pytest -v` em Windows, Python 3.13.3 e pytest 8.4.1 — 37 aprovados, zero falhas.** São 18 testes da Fase 1, 10 do motor e 9 de integração.

### Reprodução em PowerShell

```powershell
$env:PYTHONPATH = "src"
$dados = @("--offline", "--seeds", "tests/fixtures/incremental", "--local", "data/local/demo-2b")
python -m ibovespa_eod.cli bootstrap --as-of 2026-12-16 @dados
python -m ibovespa_eod.cli update --as-of 2027-01-30 --lookback 2 @dados
python -m ibovespa_eod.cli rebuild --as-of 2027-01-30 --from 2027-01-04 @dados
pytest -v
```

Usar um diretório local novo para repetir a simulação desde o primeiro corte. O pipeline protege o estado já publicado contra retrocesso do relógio.


## Etapa 3 — CLI, auditoria e entrega do T3

**17 de dezembro de 2026**

### Objetivo e escolhas de confiabilidade

Entregar uma verificação reproduzível pelas interfaces públicas. O [README](../README.md) reúne a execução em PowerShell, o [relatório JSON](../reports/validation_report.json) e os critérios para interpretar alertas. A raiz continuou sem `PROJETO.md`. A implementação seguiu a [arquitetura disponível](../arquitetura_ibovespa_eod.md), [MATH_SPEC.md](../MATH_SPEC.md) e o schema existente.

A CLI passou a ter ajuda por subcomando e `--db-path` independente do cache. O auditor abre o banco em leitura, fixa uma fotografia e executa o update do CHK05 em backup descartável. Sem `--as-of`, usa os cortes publicados para que um relógio real diferente da data simulada não altere o experimento. Os erros e alertas ficam no JSON. A substituição do relatório ocorre após sua gravação completa. Uma falha operacional sai com código 2 e pode deixar o arquivo anterior disponível.

### Evidência da execução em terminal

O ambiente usou Windows, Python 3.13.3 e pytest 8.4.1. A demonstração foi executada com o módulo da CLI, os dados de `tests/fixtures/incremental`, a pasta `data/local/t3-evidencia` e o arquivo `ibov.sqlite3` nessa pasta. A instalação do wheel em outra pasta temporária também foi exercitada com o executável `ibovespa-eod`, incluindo ajuda, bootstrap e validação sem acesso à árvore de fontes.

| Operação | Resultado observado |
|---|---|
| `bootstrap --as-of 2026-12-16 --offline` | 11 arquivos, quatro partições de preços e quatro fechamentos por visão |
| `update --as-of 2027-01-30 --offline` | 16 arquivos, onze partições, onze pregões PIT e treze REVISED desde a retificação |
| Mesmo `update` | Nenhum arquivo novo e nenhum pregão recalculado |
| `validate --offline` | `WARN` com quatro verificações aprovadas, dois alertas e nenhuma falha de integridade |

- **CHK01 e CHK02** — 15 de 15 sessões em cada visão e duas transições verificadas, uma por visão em 04/01. Conferência exata por aritmética racional sobre decimais, com retorno explicado pelos preços.
- **CHK03** — a exigência de tolerância bruta de 0,000001 ponto conflita com os pontos publicados a duas casas na Etapa 2A. Em 28 de 30 linhas, o quociente bruto ultrapassou o limite. O maior desvio foi 0,00496489 ponto. Após a quantização especificada, o maior erro foi zero. A implementação expõe a divergência bruta como alerta. Nenhuma alteração foi feita na série para forçar a aprovação.
- **CHK04** — 15 fechamentos PIT conferidos por seleção temporal dos insumos e comparação com as revisões efetivamente registradas.
- **CHK05** — os SHA-256 antes e depois do replay foram idênticos. Para `pipeline_state`, `3a74d35523e25864b9a7797fb6b40d82c6a16e9bcc3c08e027acdc536a61288d`. Para `index_eod`, `d0e5a6db1d51e078512af00d55dc0ae923814eeb9dc10e1ecf3d2fc260edd408`.
- **CHK06** — média e máximo absolutos da PIT contra a referência sintética de 175,991333 e 204,320000 pontos, ou 13,880591 e 16,016539 bps. Na REVISED, as quatro medidas foram zero. A comparação cobre 15 pares em cada visão. As referências posteriores aos pregões e a falta de calendário entre 07/01 e 30/01 geram alertas. A amostra não permite estimar erro contra a série histórica real.

### Testes, falhas e correções

A primeira rodada dos testes novos teve **18 aprovações e uma falha**. O teste simulou uma publicação futura usando 05/01/2027 às 00h00 UTC, que ainda correspondia a 04/01 às 21h00 em São Paulo. O auditor aceitou corretamente o registro. O teste foi corrigido para 03h00 UTC e foi incluída a fronteira anterior de 02h59min59s999999 UTC. O primeiro instante deve ser rejeitado e o anterior deve ser aceito. A regra do relógio foi mantida.

Os testes usam cópias de banco para injetar lacunas, alteração do preço de referência, divisor ou retorno, vazamento de publicações, perda de referência e mudança do estado. Também verificam o hash do arquivo auditado antes e depois, inclusive quando o replay altera o backup. **Resultado consolidado de `pytest -v` — 57 aprovados, zero falhas**, somando 37 testes anteriores e 20 novos.

A tentativa inicial de conexão foi bloqueada pelo ambiente com WinError 10013. Após autorização de rede, os pedidos HTTPS dos arquivos diários de 10/06/2024 e 16/12/2026 retornaram HTTP 403. O comando `collect` separa download e ingestão. O caminho de sucesso foi exercitado com um ZIP local e transporte simulado. Não houve recebimento online confirmado de dados de mercado.

### Síntese das quatro etapas para o relatório T3

| Etapa | Estratégia do pedido | Por que essa etapa exigiu esse tipo de esforço | Evidência e decisão |
|---|---|---|---|
| 1 · Fundação | Definir papel técnico, árvore, schema e testes obrigatórios. Delimitar o escopo com stubs. | Isolar parsing, unicidade e temporalidade antes de introduzir a recorrência financeira. | 18 testes. A revisão encontrou um dígito incorreto no ISIN fictício e os hashes foram regenerados. |
| 2A · Formalização | Separar o raciocínio matemático da implementação, solicitar fórmulas, ordem e casos de fronteira. | Conferir a semântica dos direitos e provar a continuidade evita que uma implementação numericamente estável reproduza uma regra errada. | O vetor de 2024 divergiu em 315,76 pontos da referência sintética. Os dados foram mantidos e a divergência foi explicitada. |
| 2B · Motor e pipeline | Transformar a especificação em critérios executáveis, simular o tempo e comparar caminhos independentes. | A interação entre estado persistido, revisão retroativa e arredondamento exige verificar o efeito acumulado em toda a série. | 37 testes acumulados. Equivalência integral de 30 linhas e 90 posições. O rebuild parcial passou a detectar um prefixo afetado. |
| 3 · Entrega | Exigir prova de caixa-preta, injeção de falhas, execução em terminal e documentação de limitações. | A verificação precisa separar um defeito do motor de erro no teste, precisão de exibição ou indisponibilidade de fontes. | 57 testes acumulados, relatório com alertas explícitos e tentativa de rede documentada. |

**Escalonamento de esforço do modelo.** O registro comprova aumento da complexidade das tarefas e mudança da estratégia de validação. A sequência foi de contratos locais para prova matemática, integração entre estados e revisão independente das saídas. Essa é a justificativa técnica para reservar maior esforço de raciocínio às etapas com mais dependências. Não há telemetria de níveis configurados de esforço, troca de modelo, tokens ou custo por etapa. Atribuir valores a essas variáveis exigiria registros adicionais.

**Decisões humanas documentadas.** Os pedidos definiram o objetivo do projeto, a separação em quatro etapas, o uso de Python, SQLite e Decimal, as visões temporais, a proibição de programar durante a 2A, as datas da simulação, os seis checks e a exigência de evidência executada. O uso da arquitetura disponível na ausência de `PROJETO.md`, a representação racional do divisor, o isolamento da nova fixture, o replay em cópia e o tratamento dos alertas foram escolhas técnicas de implementação. Não há registro de aprovação humana individual dessas convenções nem de homologação pela B3.

**Conclusão para o T3.** A evidência permite afirmar reprodutibilidade, isolamento temporal e consistência interna nos cenários ensaiados. Para avaliar fidelidade histórica por dez anos, faltam carteiras, deslistados, eventos, preços, normas por vigência e fechamentos oficiais com proveniência e cobertura demonstráveis. A próxima validação externa deve começar por um intervalo curto com fontes independentes e uma troca real de carteira.
