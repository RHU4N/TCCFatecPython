# Ajustes finais — DOCX, parser e Central de Revisão

Escopo restrito a três objetivos. A candidata anterior (`1ec6b70`) foi preservada. Os bloqueios institucionais de licença e ACL continuam ([validação final](VALIDACAO_FINAL_CANDIDATA.md#20-pendências-institucionais)).

## 1. Identificação da candidata

| Item | Valor |
| --- | --- |
| Build | `1.0.2-06fd5e63d972-20261130T145716132137Z` |
| Commit | `06fd5e63d9728f264c42047d9342718f1d197748` |
| SHA-256 do ZIP | `832e8df11f1b5f44b8e196c0b568c7abe0990bd2122235796d00ca69136613cd` |
| SHA-256 do EXE | `e211e7ff2be9034a1bdfb22427ff738d40dc1cc4d0d4d04d462fb92db45590ee` |
| SHA-256 do fonte | `2e93f9332f060d58eb0e9ba502feeccdb02fc32184e4754defd0c13e9a8268b3` |
| Tamanho | 359 arquivos, 155 MB (igual à anterior) |
| Candidata anterior | `1.0.2-1ec6b70683c5-20261130T112924753338Z`, hashes conferidos e cópia fora do Git |

## 2. DOCX

### Soluções avaliadas

| Solução | Resultado | Decisão |
| --- | --- | --- |
| LibreOffice instalado na estação da biblioteca | Alta fidelidade, offline, gratuito | **Adotada, opcional** |
| LibreOffice dentro do pacote | 1,5 GB em 19.424 arquivos (o pacote tem 155 MB) | Rejeitada |
| Microsoft Word por automação | Exige licença e não é suportado sem operador | Rejeitada |
| Dependências atuais (MuPDF, python-docx) | Reflow sem imagens, cabeçalhos ou paginação | Mantida como alternativa |
| Conversão em cada consulta | Lenta e exigiria conversor nas estações de alunos | Rejeitada |
| Operador exporta o PDF no Word e importa o PDF | Sem instalação | Alternativa documentada |

### Como funciona

Na importação, depois que o DOCX já está publicado, o sistema procura o LibreOffice na estação. Se existir, gera um PDF derivado uma única vez. O visualizador usa o derivado; marca-d'água e proteções são as mesmas do PDF.

| Requisito | Solução |
| --- | --- |
| Original preservado | DOCX, `metadata.json` e SHA-256 não mudam |
| Identificação | `.visualizacao.pdf` e `.visualizacao.json` na pasta do registro |
| Vínculo | O JSON guarda o SHA-256 do original e o do derivado; se algum não confere, o derivado é ignorado |
| Catálogo | Um registro só; o derivado não entra em duplicidade nem em órfãos |
| Integridade | Derivado adulterado, incompleto ou de outro documento é acusado |
| Backup, restauração, Lixeira, mudança de curso | Acompanha a pasta, sem código novo |
| Registros existentes | Continuam válidos; **Reprocessar** gera o derivado que faltar |
| Sem conversor, falha ou tempo esgotado | A importação conclui, com aviso, e vale o leitor interno |

Segurança da conversão: cópia com destinos externos e campos ativos removidos, perfil sem macros, conteúdo ativo, vínculos e rede, uma conversão por vez, limite de 180 s com encerramento da árvore de processos. Um DOCX com imagem, modelo e campos apontando para um servidor local não gerou nenhum acesso, nem no perfil padrão.

### Resultados

Documento sintético de 8 páginas criado no Word, com capa, folha de rosto, resumo, sumário automático, imagem, tabelas, cabeçalhos, numeração, seções e página em paisagem. Referência: PDF exportado pelo próprio Word.

| Medida | LibreOffice | Leitor interno |
| --- | --- | --- |
| Páginas (Word: 8) | 8 | 3 |
| Imagens | Presente, mesma posição | Nenhuma |
| Tabelas, cabeçalhos, rodapés, sumário, paisagem | Presentes | Só texto e tabelas |
| Orientação e tamanho por página | 8 de 8 iguais | — |
| Diferença observada | Fonte Aptos, não instalada, trocada por Times | — |

**Fidelidade alta no documento testado, não integral.** Fontes ausentes são substituídas, e outros documentos podem variar.

| Desempenho na estação | Valor |
| --- | --- |
| Primeira conversão | 76 a 89 s (perfil novo e disco frio) |
| Conversões seguintes | 14 a 16 s |
| Memória | 450 a 630 MB, só durante a conversão |
| Conexões de rede | Nenhuma |
| Processos simultâneos | Aprovado (o segundo usa perfil descartável) |
| Processo vivo após tempo esgotado | Nenhum |

Em computador antigo a primeira conversão pode passar do limite; nesse caso a consulta fica simplificada e **Reprocessar** resolve.

Licenciamento: o LibreOffice (MPL 2.0) não é redistribuído nem modificado; o aplicativo o executa como programa separado. Versão ensaiada: 26.8.3, com hash e assinatura da Document Foundation conferidos, extraída sem instalação. Portabilidade: o pacote não mudou de tamanho nem ganhou dependências.

Evidências: [Word](evidencias/ajustes-finais/docx-word.png), [LibreOffice](evidencias/ajustes-finais/docx-lo.png), [leitor interno](evidencias/ajustes-finais/docx-leitor.png).

## 3. Parser

### Método

Amostra de 23 arquivos (18 acadêmicos, 3 não acadêmicos, 2 inválidos), a mesma das avaliações anteriores; não prova generalização. Não foi feita busca por outros documentos no computador. O processamento é local e as saídas não contêm textos. As palavras-chave do gabarito foram conferidas automaticamente contra a seção de cada documento: **14 de 14 confirmadas**. Os demais valores do gabarito aparecem no texto dos documentos, exceto o título do D16, que fica como referência não confirmada.

### Por campo

| Campo | Antes (correto / incorreto / ausente) | Depois | Precisão | Cobertura |
| --- | --- | --- | --- | --- |
| Título | 17 / 0 / 1 | 17 / 0 / 1 | 100% | 94% |
| Autores | 18 / 0 / 0 | 18 / 0 / 0 | 100% | 100% |
| Orientador | 16 / 0 / 0 | 16 / 0 / 0 | 100% | 100% |
| Ano | 15 / 0 / 0 | 15 / 0 / 0 | 100% | 100% |
| Curso | 14 / 1 / 0 | 14 / 1 / 0 | 93% | 93% |
| Resumo | 16 / 0 / 0 | 16 / 0 / 0 | 100% | 100% |
| **Palavras-chave** | **13 / 1 / 0** | **14 / 0 / 0** | **100%** | **100%** |
| Tipo | 16 / 0 / 0 | 16 / 0 / 0 | 100% | 100% |

Aprovados automaticamente: 14, nenhum com campo incorreto. Não acadêmicos aprovados: 0. Documentos que pioraram: 0. Tempo total: 1,8 a 2,0 s (antes 2,0 a 2,4 s).

### Por documento

C correto · E incorreto · F ausente na extração · – inexistente no documento · ? indeterminado.

| ID | Título | Autores | Orient. | Ano | Curso | Resumo | Palavras | Tipo | Destino |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| D01 | F | C | C | C | E | C | **C** | C | Revisão |
| D06 | C | C | – | – | – | C | – | ? | Revisão |
| D07 | C | C | C | – | – | C | C | – | Revisão |
| D16 | C | C | – | ? | – | C | C | C | Revisão |
| D10, D20 | C | C | C | C | C | – | – | C | Aprovado |
| D18 | C | C | C | C | C | C | – | C | Aprovado |
| D04, D05, D08, D11, D12, D13, D15, D19, D21, D22, D23 | C | C | C | C | C | C | C | C | Aprovado |
| D09, D14, D17 (não acadêmicos) | – | – | – | – | – | – | – | – | Revisão |
| D02, D03 | | | | | | | | | Recusado |

| Documento | Causa e situação |
| --- | --- |
| D01 | PDF danificado cuja fonte não informa a largura das letras. A reconstrução pelos espaços gravados corrigiu as palavras-chave e a sugestão de título. O título segue ambíguo e o curso aparece de duas formas no próprio documento; na importação vale o curso escolhido pelo operador |
| D06, D07, D16 | Não trazem ano identificável. Nada a inventar: a Central pede só o ano |

### Palavras-chave

| Medida | Antes | Depois |
| --- | --- | --- |
| Termos corretos / indevidos / ausentes | 56 / 1 / 1 | **57 / 0 / 0** |
| Precisão e cobertura por termo | 98,2% | **100%** |
| Listas integralmente corretas | 13 | **14** |
| Listas parcialmente corretas | 1 | 0 |
| Documentos com termo indevido | 1 | 0 |
| Sem palavras-chave no original | 4 acadêmicos e 3 não acadêmicos | Igual |
| Grafia original preservada | 56 de 57 | 57 de 57 |
| Bateria sintética (38 casos): corretos | 31 | **38** |
| Bateria: lista errada e aprovada | 7 | **0** |

Os dois lados foram medidos com os mesmos 38 casos, sobre o código de `1ec6b70` e o atual.

Corrigido: rótulo “Termos-chave”; um termo por linha; barra vertical; barra com espaços, só quando se repete; lista que continua em linha com cara de curso ou instituição; mais de quatro linhas. Com vírgulas e pontos misturados, lista terminada em separador ou linhas sem separador, o campo vai para revisão com sugestão.

Português tem prioridade; o inglês só entra quando não há lista em português. As listas nunca se misturam. O filtro do catálogo une variações de caixa, acento e espaço sem alterar o que está gravado.

### Descartado

| Tentativa | Motivo |
| --- | --- |
| Reordenar linhas do cabeçalho do D01 | Melhorava a leitura, mas errava autores e a sugestão de título |
| Unir fragmentos só por distância | Colava palavras do resumo |
| Reduzir limites de confiança | Vedado e desnecessário |
| Heurísticas de título curto, título em inglês, RA junto ao nome | Já vão para revisão |

## 4. Central de Revisão

A listagem mostra **Situação**, **Conferir** (campos) e **Motivo**. Ao abrir, cada motivo aparece por extenso, com a página quando conhecida, e só os campos problemáticos ficam destacados.

| Natureza | Exemplo |
| --- | --- |
| Ausente | Ano não encontrado no documento. Confira a capa ou a folha de aprovação |
| Ambíguo | Há mais de um orientador possível. Confira a folha de rosto (página 2) |
| Conflitante | O documento traz anos diferentes: 2023, 2024 |
| Baixa confiança | Palavras-chave possivelmente incompletas. Confira após o resumo |
| Documento | Não reconhecido como trabalho acadêmico; PDF danificado ou incompleto |

- Campo opcional inexistente não é problema. Documento não acadêmico não marca todos os campos.
- Aprovar com campo destacado vazio pede confirmação de que a informação não existe. Título, autores, curso e ano continuam obrigatórios.
- A correção manual retira o alerta e resiste ao reprocessamento. O alerta de curso some quando o curso passa a coincidir. Só a biblioteca encerra a revisão.
- O reprocessamento mostra, antes de gravar, o que muda e o que ficaria vazio; campos manuais são preservados.
- Nenhum dado novo é gravado: os motivos usam situação, regra, página e sugestão já existentes, e registros antigos funcionam.

Na amostra real: D06, D07 e D16 pedem só o ano; D01 mostra “PDF recuperado” e o título ambíguo; os três não acadêmicos mostram o aviso do documento e os obrigatórios que faltam.

Capturas sintéticas: [lista](evidencias/ajustes-finais/revisao-lista.png), [detalhe](evidencias/ajustes-finais/revisao-detalhe.png), [1024×768 a 150%](evidencias/ajustes-finais/revisao-1024x768-150.png).

## 5. Testes

| Verificação | Resultado |
| --- | --- |
| Suíte completa | **636 aprovados**, 0 reprovados (684,97 s); 69 casos novos |
| `compileall` e `pip check` | Aprovados |
| Amostra real em biblioteca isolada | 36 de 36; **originais 23 de 23 intactos** |
| Contas, administração, falhas e concorrência | 53 de 53 |
| Conversão com LibreOffice real | Aprovada: lote, dois processos, tempo esgotado, arquivo inválido, documento hostil |
| EXE: self-test e QA-smoke | 6 de 6; 19 de 19 execuções, sem evento de queda |
| EXE pela interface, com mouse e teclado | Importação de DOCX pela Entrada, derivado criado, consulta com 8 páginas sem LibreOffice, Central, listas pesquisáveis, primeira execução e reinício |
| Backup e restauração com derivado | 31 arquivos, derivado presente |
| Ensaio de recuperação com a 1.0.1 real | Aprovado |
| Rollback: 1.0.1 (código) em biblioteca com derivado | 6 de 6 documentos, integridade sem ocorrência nova |

Duas verificações do roteiro de interface foram inconclusivas por causa do próprio roteiro (leitura do texto de conclusão e enumeração de janelas em fechamento). O derivado foi conferido no disco, e o reinício foi repetido três vezes sem falha.

## 6. Limitações

- A conversão depende de LibreOffice instalado pela TI na estação da biblioteca. O ensaio não incluiu o computador da Fatec nem documentos DOCX acadêmicos reais (a amostra não tem nenhum legível).
- Fontes ausentes mudam a aparência do derivado.
- D01: título ambíguo e curso divergente; D16: título do gabarito não confirmado.
- A 1.0.1 consulta o DOCX na apresentação simplificada e mantém o derivado na pasta.
- As demais limitações seguem na [validação final](VALIDACAO_FINAL_CANDIDATA.md).
