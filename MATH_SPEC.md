# Ibovespa EOD · Especificação matemática do motor

**Etapa 2A · versão 1 · 16/12/2026**

Esta especificação define a transição entre dois fechamentos do IBOV de retorno total em reais. O motor recebe dados normalizados, calcula em `decimal.Decimal` e devolve o estado do pregão. A [arquitetura](arquitetura_ibovespa_eod.md) e o [schema da Fase 1](src/ibovespa_eod/storage/migrations/001_init.sql) definem os insumos e a persistência.

**Invariante central.** Se todos os ativos da carteira de destino fecharem exatamente nos respectivos preços de transição, o retorno será zero. A troca de composição, o destaque de um direito e a mudança da unidade da ação, por si sós, preservam o nível do índice.

### Base documental e alcance

| Fonte | Uso nesta especificação |
|---|---|
| [B3 · Ibovespa](https://www.b3.com.br/pt_br/market-data-e-indices/indices/indices-amplos/ibovespa-b3.htm) e [Metodologia do Ibovespa, itens 2 e 6](https://www.b3.com.br/data/files/9C/15/76/F6/3F6947102255C247AC094EA8/IBOV-Metodologia-pt-br__Novo_.pdf) | Retorno total, moeda, periodicidade e ponderação |
| [B3 · Manual de Definições e Procedimentos dos Índices, setembro de 2025](https://www.b3.com.br/data/files/D5/70/03/E6/D3E7A9105B12E5A9AC094EA8/Manual-de-procedimentos-pt-br%20_Modelo%20Novo_%20nov25.pdf) | Itens 1.2 e 1.3 para proventos e preço ex, 2.1 a 2.3 para redutor e vigência, 3.1 e 3.4 para suspensão e exclusão |

As equações especializam o manual para dividendos, JCP, desdobramentos e grupamentos puros. As convenções de entrada, a ordem computacional de colisões e a precisão da seção 6 são decisões do projeto. A edição consultada serve de referência. Cada pregão exige a versão aplicável em `methodology_version`, inclusive eventuais comunicados específicos. Usar uma única edição retroativamente em toda a série exigiria comprovação de vigência.

## 1. Valor da carteira, pontos e divisor

Sejam $t$ um pregão de `session` e $s$ o pregão imediatamente anterior. Os instantes $t^-$ e $t^+$ representam, respectivamente, o fechamento de $s$ e a transição já processada, antes de qualquer negociação de $t$. Todos os valores monetários estão em BRL.

| Símbolo | Significado e origem |
|---|---|
| $\mathcal A_t$ | Conjunto de `instrument_id` na carteira efetiva de $t$. O ticker é um identificador com vigência. |
| $q_{i,t}$ | Quantidade teórica em unidades do ativo, obtida de `portfolio_member.theoretical_quantity` ou da posição transportada e ajustada. |
| $p_{i,t}$ | Fechamento bruto por unidade, `price_eod_version.unit_close`. Já equivale a `raw_close / quotation_factor`. Não reaplicar o fator nem usar uma série ajustada por proventos. |
| $c_i$ | Último preço com direito, na unidade anterior à transição. Normalmente $p_{i,s}$, inclusive para um entrante com histórico de negociação. |
| $x_i$ | Referência de $t^+$ em BRL por unidade nova, antes da negociação de $t$. Sem evento, $x_i=c_i$. |
| $B_t,V_t$ | Valor de referência da carteira de destino e valor efetivo ao fechamento de $t$, respectivamente. |
| $D_t,I_t,r_t$ | Divisor ou redutor em BRL por ponto, índice em pontos e retorno simples em fração. |

$$
B_t=\sum_{i\in\mathcal A_t}q_{i,t}x_i,\qquad
V_t=\sum_{i\in\mathcal A_t}q_{i,t}p_{i,t},\qquad
I_t=\frac{V_t}{D_t}.
$$

O divisor vale para todo o pregão. A condição de continuidade determina sua escolha e separa o ajuste mecânico da variação de mercado.

$$
I_{t^-}=I_s=\frac{V_s}{D_s},\qquad
I_{t^+}=\frac{B_t}{D_t}=I_s,\qquad
\boxed{D_t=\frac{B_t}{I_s}=D_s\frac{B_t}{V_s}}.
$$

$$
\boxed{r_t=\frac{I_t}{I_s}-1=\frac{V_t-B_t}{B_t}},\qquad
I_t=I_s(1+r_t).
$$

As identidades são algébricas, anteriores aos arredondamentos da seção 6. Em dia comum, $B_t=V_s$ e o motor conserva $D_s$. Todos os valores de carteira, níveis e divisores devem ser finitos e estritamente positivos.

**Âncora.** Para iniciar em $t$, recuperar o estado de $s$. Havendo um divisor oficial compatível, usá-lo e conferir o nível de referência. Na ausência dele, fixar $I_s=I_s^{\mathrm{oficial}}>0$ de `index_reference_eod.official_close` e $D_s=V_s/I_s$. Sem retorno anterior observável, `daily_return` da âncora é nulo. Os fechamentos oficiais seguintes servem para validação. Reancorar diariamente ocultaria erros acumulados.

**Corte temporal.** Para `pit`, usar o menor instante entre `--as-of` e o corte EOD documentado daquele pregão em `America/Sao_Paulo`. Para `revised`, usar `--as-of` e reaplicar as revisões às suas datas efetivas. Selecionar a última publicação elegível de cada identidade antes de filtrar a vigência ou a data efetiva. Seguir o desempate por `revision_id` decrescente da Fase 1. Uma publicação desconhecida deixa a cobertura PIT sem verificação. A data de ingestão não comprova publicação. O estado anterior deve pertencer à mesma visão.

## 2. Dividendos e juros sobre capital próprio

O ajuste ocorre entre o último fechamento com direito e o primeiro pregão ex aplicável ao índice. Usar `corporate_event_version.effective_date` e conferir `ex_date`. Uma diferença entre as duas exige a referência e a regra específicas da B3. O pagamento financeiro posterior não gera outro ajuste.

Para cada ativo, normalizar todos os direitos para BRL **por unidade antiga**. Denotar por $d_e$ o dividendo reconhecido pelo índice e por $j_e$ o JCP líquido do imposto aplicável ao evento. Para JCP comprovadamente bruto $g_e$ com alíquota aplicável $\tau_e$, vale $j_e=g_e(1-\tau_e)$, respeitada eventual regra documentada de arredondamento na fonte. Quando houver valor líquido oficial, adotá-lo diretamente. Não fixar uma alíquota para todo o histórico.

$$
a_i=\sum_{e\in\mathrm{DIV}_i}d_e+\sum_{e\in\mathrm{JCP}_i}j_e,\qquad
\boxed{x_i=c_i-a_i}\quad\text{(somente dinheiro)}.
$$

**Contrato de entrada.** O motor recebe `amount` de dividendo pelo valor reconhecido e de JCP já líquido. A Fase 1 armazena o valor fornecido sem indicar sua base fiscal. A fonte, o contrato do conjunto de dados ou `methodology_version.rules` deve comprovar a base e a unidade. Se forem ambíguas, interromper a apuração verificada. Um valor já líquido nunca sofre nova retenção.

Na carteira inalterada, a distribuição total é $H_t=\sum_i q_{i,s}a_i$. As quantidades permanecem constantes. Logo,

$$
B_t=V_s-H_t,\qquad
\boxed{D_t=D_s\left(1-\frac{H_t}{V_s}\right)},\qquad
\frac{V_s-H_t}{D_t}=I_s.
$$

O reinvestimento está no redutor. A exposição em unidades por ponto de cada ativo passa de $q_{i,s}/D_s$ para $q_{i,s}/D_t$, multiplicada pelo mesmo fator $V_s/(V_s-H_t)$. O valor adicional, avaliado aos preços ex, equivale ao provento por ponto. Somar caixa a $V_t$, aumentar também as quantidades ou ajustar o fechamento bruto duplicaria o efeito.

## 3. Desdobramentos e grupamentos

Definir `ratio` como unidades novas por unidade antiga. Um desdobramento de uma em duas tem $f=2$. Um grupamento de dez em uma tem $f=0{,}1$. Para eventos sucessivos compatíveis, $f_i=\prod_e f_e>0$, com produto vazio igual a 1. O fator de cotação do COTAHIST é independente dessa razão.

$$
q_i^{\mathrm{transp}}=q_{i,s}f_i,\qquad
x_i=\frac{c_i}{f_i},\qquad
q_i^{\mathrm{transp}}x_i=q_{i,s}c_i.
$$

Sem mudança de carteira ou outro evento, $B_t=V_s$ e **o divisor é copiado integralmente**. Exemplo de grupamento puro — 50 ações a R\$ 80 tornam-se 5 a R\$ 800. Ambas as posições valem R\$ 4.000. Preservar frações teóricas. Liquidação de frações em dinheiro ou arredondamento imposto pela B3 exige tratamento específico.

Se houver dinheiro e mudança de unidade em conjunto, a fórmula ex-teórica do item 1.3 do manual, restrita a esses direitos, resulta em

$$
\boxed{x_i=\frac{c_i-a_i}{f_i}},\qquad
q_i^{\mathrm{transp}}x_i=q_{i,s}(c_i-a_i).
$$

Um direito expresso por ação nova equivale a $f_i$ vezes esse valor por ação antiga. Para um direito por unidade intermediária, converter pelo número dessas unidades para cada ação original. Somar apenas após a conversão. Exigir $c_i>a_i\geq0$.

## 4. Rebalanceamento, entradas e saídas

A vigência ordinária começa na primeira segunda-feira de janeiro, maio e setembro, ou no pregão seguinte se não houver negociação. Conciliar `session` com a vigência oficial em `portfolio_version`. Respeitar mudanças extraordinárias. A data publicada para a transição prevalece sobre uma data inferida pelo calendário.

Na mudança de carteira, adotar a composição `final` ou `extraordinary` aplicável, com suas quantidades oficiais **já na unidade de $t^+$**. A `preview` serve para conferência. A ausência de composição efetiva deixa uma lacuna. Pesos percentuais arredondados não substituem quantidades. Entre mudanças, transportar as posições e aplicar somente os eventos novos.

Sejam $\mathcal A^-$ e $\mathcal A^+$ os conjuntos anterior e posterior, e $q_i^+$ as quantidades de destino. Avaliar os dois lados na mesma fronteira temporal, antes de usar qualquer preço negociado em $t$.

$$
V^-=\sum_{i\in\mathcal A^-}q_{i,s}c_i,\qquad
B^+=\sum_{i\in\mathcal A^+}q_i^+x_i,\qquad
\boxed{D^+=\frac{B^+}{I_s}=D_s\frac{B^+}{V^-}}.
$$

Para a transição ordinária, $V^-=V_s$ e $B^+=B_t$. A prova de continuidade independe de a nova carteira ter valor maior ou menor.

$$
\boxed{I_{t,\mathrm{antes}}=\frac{V^-}{D_s}=I_s
=\frac{B^+}{B^+/I_s}=I_{t,\mathrm{depois}}}.
$$

| Situação | Contribuição na transição |
|---|---|
| Permanece | Entra em $V^-$ com quantidade antiga e em $B^+$ com quantidade efetiva e preço ex. |
| Entra | Só entra em $B^+$. Exigir referência anterior compatível ou preço oficial de inclusão. O fechamento de $t$ anteciparia informação e apagaria o retorno do primeiro dia. |
| Sai | Só entra em $V^-$. Não exigir cotação de $t$, atribuir preço zero ou manter posição residual. |
| Exclusão com preço especial | Aplicar o preço e o instante determinados pela B3 no lado anterior. Se isso gerar resultado econômico, apurá-lo antes da troca e preservar o nível imediatamente anterior à exclusão. Sem essa regra, bloquear o caso especial. |

Uma alteração intradiária ou ao fim de $t$ não pode ser convertida silenciosamente em mudança na abertura de $t$. O fluxo descrito usa como data efetiva o primeiro pregão negociado na nova composição.

## 5. Colisões no mesmo pregão

A ordem seguinte define uma única transição por pregão. Ela implementa a referência econômica comum das seções anteriores.

1. **Congelar o estado anterior.** Preservar $I_s,V_s,D_s$, posições e fechamentos usados em $s$. Resolver a metodologia, a carteira de destino e os eventos visíveis no corte. Uma correção posterior na visão revisada exige reprocessar a partir da primeira data afetada, inclusive a antiga data se ela mudou.
2. **Resolver identidades e direitos.** Selecionar uma revisão por `event_id` antes de aplicar `effective_date` e `status`. Uma revisão cancelada suprime o evento. Aplicar somente eventos confirmados, uma vez. Associá-los por `instrument_id`, inclusive para entrantes. A saída já refletida na composição não gera uma segunda exclusão.
3. **Normalizar a base antiga.** Converter direitos monetários para a unidade com direito, agregar $a_i$ e compor $f_i$. Calcular $x_i=(c_i-a_i)/f_i$ para cada ativo de destino. Para um entrante cuja referência oficial já seja ex, usar diretamente essa referência e registrar a base. Não repetir o desconto.
4. **Fixar as quantidades.** Sem troca, usar $q_{i,s}f_i$. Com troca, usar $q_i^+$ da carteira oficial. Se a fonte provar que a quantidade informada é pré-evento, convertê-la uma vez antes de montar a carteira. A Fase 1 não registra essa base em coluna própria. Exigir convenção documentada e rejeitar ambiguidades.
5. **Conciliar uma vez.** Calcular $B_t$ na carteira de destino e fixar $D_t=B_t/I_s$. Copiar $D_s$ se só houver mudança proporcional de unidades ou nenhuma mudança. Não aplicar ainda outro fator de provento ao divisor reconciliado. Para uma saída ordinária, qualquer tratamento do ativo no lado antigo deve preservar $I_s$. Ele não recebe peso na nova soma.
6. **Fechar o pregão.** Somente agora avaliar $V_t$ aos preços unitários brutos de $t$, apurar pontos e retorno e guardar as posições. Conferir a continuidade antes de publicar.

Uma forma de conferir a ordem é calcular uma carteira intermediária antiga já ex, de valor $W>0$. O primeiro redutor seria $D'=W/I_s$. A composição nova daria $D^+=D'B_t/W=B_t/I_s$. O cancelamento de $W$ explica por que basta uma reconciliação e por que não se soma novamente o provento de um ativo que sai.

## 6. Aritmética, publicação e retomada

A precisão abaixo é uma política reproduzível do projeto. Os documentos citados não especificam todas as casas internas necessárias para reproduzir o sistema de cálculo da B3.

- Construir `Decimal` a partir de texto ou inteiros. Proibir `float`, inclusive em constantes, no transporte e em agregações SQLite. Validar finitude, sinal e denominadores antes de operar. Ordenar os ativos por `instrument_id` e os eventos normalizados por `event_id`.
- Usar contexto local com **50 algarismos significativos** e `ROUND_HALF_EVEN` para quocientes de trabalho. Não fixar casas intermediárias em centavos. Dar precisão suficiente a produtos, somas e subtrações finitos para que sejam exatos, ampliando o contexto se necessário. Na publicação, arredondar diretamente para a escala de destino, sem duplo arredondamento.
- Manter quocientes não terminantes como numerador e denominador decimais até concluir a soma ou o teste de igualdade. Em um split puro, simplificar $q_{i,s}f_i(c_i/f_i)$ antes de dividir. Uma razão como $1/3$ não é representável exatamente em `ratio` decimal finito. Exigir a proporção exata documentada e quantidades resultantes representáveis, ou interromper a transição. Não inferir uma fração a partir de uma aproximação.
- Representar o divisor exato por dois valores `Decimal` positivos $F,G$ com $D=F/G$. Na âncora inferida usar $F_s=V_s,\ G_s=I_s$. Para um divisor oficial decimal, usar $F_s=D_s,\ G_s=1$. Ao transportar o divisor, copiar o par. Se for preciso redefini-lo, escrever $B_t=N/M$ com $N,M>0$ e substituir $I_s=V_sG_s/F_s$ na fórmula do redutor. Assim, a recorrência dispensa tanto o nível publicado quanto o quociente de trabalho arredondado.

$$
F_t=N F_s,\qquad G_t=M V_sG_s,\qquad
D_t=\frac{F_t}{G_t},\qquad I_t=\frac{V_tG_t}{F_t}.
$$

- Normalizar cada par novo para inteiros coprimos positivos, eliminando as casas decimais por uma potência comum de dez e dividindo ambos pelo máximo divisor comum. Isso evita fatores redundantes e dá uma representação única para retomada. As operações exatas sobre os coeficientes podem exigir mais de 50 dígitos.
- Verificar a continuidade sem tolerância por multiplicação cruzada $N G_t F_s=M F_t V_s G_s$. Quando o divisor é transportado, conferir também $B_t=V_s$ e igualdade do par anterior. Se $V_t=B_t$, exigir retorno zero e os mesmos pontos publicados. Calcular o retorno diretamente por $(M V_t-N)/N$, inclusive para variações menores que 0,01 ponto.

| Destino SQLite | Regra de publicação |
|---|---|
| `index_eod.points` | 2 casas decimais, `ROUND_HALF_UP`, aplicadas ao quociente $V_tG/F$. |
| `index_eod.daily_return` | Fração com 12 casas, `ROUND_HALF_EVEN`. Por exemplo, 1% é `0.01`. Nulo apenas para a âncora sem predecessor. |
| `index_eod.portfolio_value` | $V_t$ com todas as casas do somatório exato. |
| `index_eod.divisor` | $F/G$ com até 50 significativos. A representação exata para retomada é o par registrado com o estado. |
| `index_position_eod.theoretical_quantity` | Quantidade efetiva exata, sem arredondamento para lotes. |
| `index_position_eod.reference_price` | $x_i$ da transição para $t$, com até 50 significativos. Para formar $c_i$ no próximo pregão, recuperar o fechamento de $t$ pela revisão usada. |
| `index_eod.versions` | Objeto JSON com identificadores das versões de metodologia, carteira, eventos e preços, bases fiscal e de unidades, política numérica e par $F,G$ como textos decimais. |
| `index_eod.inputs_sha256` e `as_of` | Hash dos insumos ordenados, estado anterior e convenções aplicadas, acompanhado do corte efetivo em UTC. |

Persistir os números como texto decimal canônico, sem expoente, com ponto, sem zeros fracionários finais e com zero de sinal positivo. As casas da tabela definem a quantização, não o preenchimento do texto. Por exemplo, `1000.005` pontos publica `1000.01`, e `1000.00` é armazenado como `1000`. Para retomar, recuperar o par e recalcular o nível de trabalho de $s$ a partir de $V_sG/F$. A execução reiniciada deve produzir as mesmas saídas que a execução contínua.

## 7. Casos de aceitação

### Exemplo exato com eventos simultâneos

Em $s$, a carteira contém 100 ações A a R\$ 60 e 50 ações B a R\$ 80. Assim, $V_s=10000$, $D_s=10$ e $I_s=1000$. Em $t$, A destaca dividendo de R\$ 1,15 e JCP líquido de R\$ 0,85 por unidade antiga, além de desdobrar uma ação em duas.

1. **Só dinheiro.** A referência de A seria 58. Com $H_t=200$, a carteira antiga valeria 9800 e o divisor seria 9,8. O nível permanece 1000.
2. **Dinheiro e desdobramento, sem troca.** A passa a 200 unidades a $(60-2)/2=29$. O valor de referência continua 9800 e o divisor continua 9,8.
3. **Com troca simultânea.** B sai, C entra com referência 20 e a nova carteira contém 180 A já pós-split e 39 C. Logo, $B_t=180\cdot29+39\cdot20=6000$ e $D_t=6000/1000=6$. A continuidade exige $10000/10=6000/6=1000$. Aplicar o split novamente resultaria em 360 A e uma exposição incorreta.
4. **Mercado.** Com fechamentos de 29 e 20, o retorno é zero. Com 30 e 20, $V_t=6180$, $I_t=1030$ e $r_t=0{,}03$. Toda a variação decorre da negociação de A.

### Conferência com as fixtures de 10/06/2024

Para este teste isolado, usar [07/06 como âncora](tests/fixtures/reference/ibov.csv), [carteira extraordinária r2](tests/fixtures/portfolios/ibov.csv) e [eventos confirmados](tests/fixtures/events/actions.csv). Assumir explicitamente `JCP01.amount` líquido e quantidades novas pós-eventos. A carteira de 07/06 inclui OLDV3 e vale R\$ 128.654.000. Em 10/06, OLDV3 sai e a quantidade oficial de ITUB4 já incorpora o desdobramento.

| Ativo | Fechamento de 07/06 | Referência de 10/06 | Quantidade nova | Fechamento de 10/06 |
|---|---:|---:|---:|---:|
| PETR4 | 38,31 | 38,31 | 1.220.000 | 38,77 |
| VALE3 | 62,14 | 61,8099 | 810.000 | 61,88 |
| ITUB4 | 33,10 | 16,55 | 1.800.000 | 16,58 |

$$
B_t=126594219,\qquad V_t=127266200,\qquad
D_t=\frac{126594219}{123245{,}77},\qquad
r_t=\frac{671981}{126594219}.
$$

O retorno publicado é `0.005308149182` e o nível publicado é `123899.98`. A referência sintética contém `123584.22`, uma diferença de **+315,76 pontos**. A fixture valida o tratamento dos insumos. Seus fechamentos oficiais simulados não constituem uma série reconciliada com esses preços e quantidades. Preservar a divergência no relatório de validação, sem recalibrar o divisor.

### Condições de fronteira

- **Cobertura.** As fixtures começam em 03/06 sem o pregão anterior. Para iniciar a série completa, usar 03/06 como âncora e calcular o primeiro retorno em 04/06. A revisão `DIV01/r2` de 12/06 não muda o PIT de 06/06. Na visão revisada ela substitui `r1` desde 06/06. `JCP02` sem publicação comprovada fica fora da consulta PIT e a cobertura correspondente permanece incompleta.
- **Cotação ausente.** Distinguir falta de arquivo de suspensão formal. Em suspensão comprovada, aplicar o último preço disponível segundo a regra vigente e validar a base de eventuais direitos. Sem comprovação, não preencher com zero, carregar um preço arbitrário ou redistribuir peso entre os demais ativos.
- **Condições inválidas.** Carteira vazia, posição não positiva, identidade ambígua, preço ex não positivo, fator inválido, divisor não positivo, composição incompleta ou evento essencial sem base conhecida impedem publicar o pregão como verificado. Não avançar o marcador contíguo sobre uma lacuna.
- **Eventos fora do escopo.** Subscrição, cisão, incorporação, entrega de outro ativo, caixa por frações ou termos especiais exigem regra própria versionada. Não converter automaticamente esses eventos em dividendos ou splits puros.
