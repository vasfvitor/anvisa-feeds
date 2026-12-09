# Preços máximos da CMED por produto (`/cmed/dados/`)

Gerados a cada build a partir da lista de preços da CMED (Câmara de Regulação do Mercado de
Medicamentos) publicada pela ANVISA em dados.anvisa.gov.br. Só entram apresentações vendidas em
farmácia, ou seja, com preço máximo ao consumidor (PMC); as de uso hospitalar quase sempre não têm PMC
e ficam de fora. As poucas que a lista marca como de uso hospitalar e mesmo assim traz com PMC (7 na
lista de 09/10/2026) entram com `restricao_hospitalar: true`. A linha sem registro (`-` na lista) fica
de fora. Preços em **centavos**, como na lista: cada alíquota é uma coluna da própria CMED, nenhuma é
calculada aqui.

## Versão do contrato

`produtos.json`, `todos.json` e `substancias.json` trazem `schema_version` (`1` nesta versão do
esquema), como o manifest do anvisa-api. Ela só muda quando quem lê precisa mudar para continuar lendo:
um campo novo não muda a versão; um campo que sai, muda de nome ou de sentido muda. Os arquivos de antes
de novembro de 2026 não têm a chave.

## `produtos.json`

`{stamp, publicado_em, fetched, verificado, situacao_fonte, produtos: [...]}`. `publicado_em` é o
Last-Modified do arquivo de PMC da lista em dados.anvisa.gov.br, no horário de Brasília
(`DD/MM/AAAA HH:MM:SS`): a data do arquivo da ANVISA, não uma data de publicação da CMED, que os
arquivos não trazem. `stamp` é o dia desse Last-Modified (`AAAAMMDD`) e nomeia a lista aqui.
`fetched` é quando a coleta deste repositório baixou esta lista, o que só acontece quando os arquivos
da ANVISA mudam; `verificado` é a última vez que a coleta conferiu esses arquivos (pelo ETag) e os achou
iguais, ou os baixou: até essa data, sabe-se que o arquivo da ANVISA ainda trazia esta lista. Os dois em ISO 8601 com o fuso de Brasília
(`2026-11-25T06:02:11.123456-03:00`); são `null` só quando o build não os recebeu. Os arquivos de antes
de dezembro de 2026 não têm as duas chaves. `situacao_fonte` é o build dos dados abertos da ANVISA de
onde vieram `situacao` e `medidas` (`{build_id, built_at}`), ou `null` quando aquela fonte não pôde ser
lida neste build: nesse caso os produtos vêm sem `situacao` e `medidas`, e isso quer dizer "não
conferido", não "nada a informar". Cada item:

| campo | o que é |
|---|---|
| `registro_produto` | registro do produto na ANVISA, 9 dígitos (chave de tudo) |
| `produto`, `laboratorio`, `substancia` | nome comercial, laboratório e substância (o valor mais frequente entre as apresentações) |
| `tipo_produto` | Genérico, Similar, Novo, Específico, Biológico, Fitoterápico… |
| `apresentacoes` | quantas apresentações com PMC |
| `comercializado` | `true` se alguma apresentação teve comercialização informada no ano a que a lista se refere (`comercializacao_periodo` da apresentação) |

## `produto/<registro_produto>.json`

Os campos do índice, mais `cnpj`, `classe_terapeutica`, `tarja`, `stamp`, `publicado_em`,
`feed_substancia` (URL do feed Atom da substância, `cmed/substancia/<slug>.xml`, ou `null` sem
substância; use esta URL em vez de montar o slug), `situacao`, `medidas` e `apresentacoes`.

`situacao` e `medidas` vêm dos dados abertos da ANVISA convertidos pelo
[anvisa-api](https://vasfvitor.github.io/anvisa-api/) (tabelas `medicamentos_por_produto` e `medidas`),
pelo mesmo `registro_produto`. Os dois campos **ficam de fora** quando aquela fonte não pôde ser lida no
build; então não há como dizer nada sobre o registro.

| campo | o que é |
|---|---|
| `situacao` | `{ativo, vencimento}`: `ativo` é `true` quando o registro está Ativo na ANVISA (a ANVISA só publica Ativo e Inativo); `vencimento` é o mês em que o registro vence (`AAAA-MM`) ou `null`. `null` quando a ANVISA não traz o registro |
| `medidas` | medidas de fiscalização da ANVISA que citam o registro, da mais recente à mais antiga: `{data, acoes, atividades, processo}`. `data` é a última publicação (`AAAA-MM-DD`); `acoes` (Suspensão, Recolhimento, Proibição, Apreensão…) e `atividades` (Comercialização, Uso, Propaganda, Voluntário…) como a ANVISA escreve; `processo` é o da medida. A fonte não traz o lote: uma medida pode valer só para alguns lotes. Lista vazia quando não há nenhuma |

`apresentacoes` é uma lista de:

| campo | o que é |
|---|---|
| `ggrem` | código da apresentação na CMED (15 dígitos) |
| `apresentacao` | dose, forma e embalagem, como na lista |
| `eans` | códigos de barras |
| `regime_preco` | `Regulado` ou `Liberado` |
| `comercializado` | a empresa informou comercialização no ano `comercializacao_periodo`; `false` não quer dizer descontinuado, só que não houve venda informada naquele ano |
| `comercializacao_periodo` | o ano a que `comercializado` se refere, como no cabeçalho da lista (`"2025"` na lista de 09/10/2026) |
| `restricao_hospitalar` | a lista marca a apresentação como de uso hospitalar (a farmácia não vende) |
| `icms_0` | a lista marca o preço como isento de ICMS: vale a coluna `"0"`, e as outras alíquotas não se aplicam |
| `pmc` | preço máximo ao consumidor por alíquota de ICMS: `{"0": c, "12": c, "17": c, "17.5": c, …}` em centavos |
| `pmc_alc` | o mesmo para Áreas de Livre Comércio (sem a alíquota 0) |

## `todos.json`

`{stamp, publicado_em, fetched, verificado, situacao_fonte, produtos: [...]}` (os cinco primeiros como
no índice), em que
cada item é exatamente o conteúdo do
`produto/<registro_produto>.json` correspondente, na ordem do índice. É para quem precisa de tudo de
uma vez (cerca de 13 MB, menos de 3 MB comprimido na entrega); para um remédio só, use o arquivo
individual.

## `substancias.json`

`{fonte, substancias: {substancia: [denominações]}}`: o nome oficial no Brasil de cada substância desta
lista, a Denominação Comum Brasileira (DCB). A chave é `substancia` como nos outros arquivos; numa
associação, as denominações vêm na ordem dos componentes. Só entra a substância com **todos** os
componentes na DCB, pela regra de `substancias_dcb` no
[anvisa-api](https://vasfvitor.github.io/anvisa-api/dicionario.html#substancias_dcb); ficar de fora não
diz nada sobre o remédio.

`fonte` é `{build_id, built_at, titulo, licenca}`, ou `null` quando a tabela não pôde ser lida neste
build (então `substancias` vem vazio). `titulo` é a versão da lista, e `licenca` é `{name, url}`.

Este arquivo tem **outra licença**, a da lista da Anvisa: CC BY-NC-SA 4.0. Quem reusar deve citar a
Anvisa, não fazer uso comercial e redistribuir sob a mesma licença. A lista é uma cópia atualizada à
mão a cada Instrução Normativa e pode atrasar em relação à versão vigente.

## Alíquotas

A alíquota que vale depende do estado onde o remédio é vendido e, às vezes, do tipo de produto; a
lista da CMED não diz qual estado usa qual alíquota.
