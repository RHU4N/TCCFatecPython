# Validação final da candidata — Biblioteca Fatec Cotia 1.0.2

**Veredito técnico:** apta para a homologação presencial, com as funcionalidades congeladas. A distribuição definitiva continua bloqueada por decisões institucionais ([seção 20](#20-pendências-institucionais)). Nenhuma homologação presencial foi feita.

Legenda dos resultados: **A** aprovado · **R** reprovado · **NE** não executado · **I** inconclusivo.

> A candidata deste documento (`1ec6b70`) foi sucedida por `06fd5e6` nos [ajustes finais](AJUSTES_FINAIS_DOCX_PARSER_REVISAO.md). O conteúdo abaixo é o registro dela.

## 1. Commit inicial

| Item | Valor |
| --- | --- |
| Início da validação | `9a19bb7` (documentação) sobre o build `0fbc8c3` |
| Candidata de referência | `1.0.2-0fbc8c3c0fa6-20261130T043411535151Z`, manifesto conferido (359 de 359) e cópia preservada fora do Git |
| Estado inicial dos testes | 528 aprovados |

## 2. Identificador da candidata

Houve correções de código, portanto foi gerada uma candidata nova. Os resultados da anterior não são usados para representá-la.

| Item | Valor |
| --- | --- |
| Build | `1.0.2-1ec6b70683c5-20261130T112924753338Z` |
| Commit | `1ec6b70683c512fb40ca2bbefc323f91a446f59f` |
| SHA-256 do ZIP | `59048063f45ce7bfc344b1e6cbaf89d3884bd0e2f2ea43c9f7a0384b93029b48` |
| SHA-256 do EXE | `06dd16bb78b362091cd5b0f82e51619f2f8f09411a70422ccca1425538e26f3f` |
| SHA-256 do fonte | `2c1fe7f7547fe54bec8bdc1b956d55ff6dc14959431f94daeb46d8a2ad5e8fe3` |
| Conteúdo | 359 arquivos, iguais ao manifesto e ao ZIP, sem ONNX, teclado virtual ou Qt PDF |

Uma candidata intermediária (`b4d1eae`) foi gerada e substituída quando entraram as correções das listas de seleção.

## 3. Ambiente de testes

Windows 11 x64, CPython 3.13.17, dependências instaladas por hash, `pip check` sem conflitos. Bibliotecas temporárias com espaços e acentos no caminho. UNC por loopback na mesma máquina. Interface: widgets reais nos plugins `offscreen` e `windows`, e o EXE operado pela interface do Windows (UI Automation).

Parte do ensaio com o EXE foi refeita porque a máquina estava em uso e as teclas do usuário chegaram à janela de teste. Todos esses trechos foram descartados e repetidos depois, com a máquina livre e confirmação da janela ativa antes de cada tecla.

## 4. Matriz de funcionalidades

| Área | Verificado | Como | Resultado |
| --- | --- | --- | --- |
| Configuração inicial | Primeira execução, pasta, primeiro administrador, chave, reinício, segundo administrador bloqueado, `admins.json` perdido, armazenamento inacessível | EXE real (local e UNC) e roteiro | A |
| Autenticação | Cadastro, domínios, RA e e-mail duplicados, login por RA e e-mail, administrativo, senha inválida, controle de tentativas, troca de senha | Roteiro e suíte | A |
| Recuperação | Código, expiração, reutilização, novo código invalida o anterior, senha temporária, recuperação administrativa e rotação da chave | Roteiro e smoke no EXE | A |
| Sessão | Logout, inatividade, separação STUDENT/ADMIN, adulteração do arquivo de alunos | Roteiro, EXE e suíte | A |
| Catálogo | Código, título, autor, orientador, palavra-chave, sem acentos, caixa, pontuação, termos fora de ordem, espaços, sem resultados, filtros combinados, estados visíveis | Amostra real importada | A |
| Visualizador | 21 documentos reais (até 414 páginas), navegação, zoom, miniaturas, fechamento durante renderização, alternância rápida, marca-d'água, bloqueio de atalhos, expiração com documento aberto | Amostra real, smoke e suíte | A |
| Proteção contra captura física e por acesso remoto | Depende da estação | — | NE |
| Cursos, usuários e administradores | Cadastro, edição, apelidos, inativação | Roteiro e suíte | A |
| Importação | Individual, múltipla, Entrada, segundo plano, cancelamento, retomada | Amostra real e roteiro | A |
| Revisão e aprovação | Correção, aprovação durante importação, preservação de campos manuais | Amostra real | A |
| Arquivo, Lixeira, mudança de curso | Com SHA-256 conferido | Amostra real | A |
| Integridade, operações interrompidas, histórico, CSV | Inclusive adulteração, ausência e JSON inválido | Roteiro, smoke e suíte | A |
| Configurações, Ajuda, Sobre, diagnóstico | Telas e relatório sem dados pessoais | Capturas e suíte | A |
| Listas de seleção | Digitação, sugestões, teclado, mouse, roda sem foco, dados internos | 20 testes nos plugins `offscreen` e `windows`; EXE com mouse e teclado reais | A |
| Leitor de tela | Itens do catálogo passaram a ter texto acessível; uso real com Narrador/NVDA | — | NE |
| DOCX com imagens | O leitor apresenta texto e tabelas e omite imagens, por projeto | Código | Limitação |

## 5. Testes automatizados

| Verificação | Resultado |
| --- | --- |
| Suíte completa | **567 aprovados**, 0 reprovados, 0 ignorados (574,68 s) |
| `compileall` e `pip check` | A |
| Regressões novas | 39 casos (parser e DOCX, listas, layout, desmonte) |
| Teste de desmonte | Falha sem a correção e passa com ela |

Quatro asserções antigas exigiam listas não editáveis. Foram trocadas pela garantia equivalente: só opções existentes são aceitas.

## 6. Testes práticos

| Roteiro | Aprovados | Reprovados |
| --- | --- | --- |
| Amostra real em biblioteca temporária | 36 | 0 |
| Contas, administração, falhas e concorrência | 53 | 0 |
| EXE pela interface do Windows (local, UNC, armazenamento inacessível) | 25 | 0 |
| EXE com mouse e teclado reais: listas de seleção, catálogo e consulta | 18 | 0 |
| EXE 1.0.1 com mouse e teclado reais (rollback) | 5 | 0 |
| Layout: 9 combinações de resolução e escala, 26 telas cada | 233 telas | 1 cosmético |

Falhas exercitadas: mesmo documento por três processos (um vencedor), edição concorrente (um vencedor e um conflito), queda na mudança de curso e recuperação, lote interrompido, lock ativo e abandonado, arquivo bloqueado, corrompido, vazio e `.doc`, JSON inválido, documento ausente e adulterado, permissão negada por ACL real e armazenamento fora do ar.

## 7. Inventário anonimizado da amostra

A pasta `TCCs` tem 4 arquivos. Os outros 19 ficam na pasta local usada nas avaliações anteriores. É a mesma amostra já utilizada: **não constitui validação independente de generalização**.

| Item | Quantidade |
| --- | --- |
| Arquivos | 23 (22 PDF, 1 DOCX, nenhum `.doc`) |
| Acadêmicos | 18 |
| Não acadêmicos | 3 |
| Inválidos | 2 (1 PDF e 1 DOCX corrompidos; não vazios) |
| Duplicados (SHA-256) | 0 |
| Com mais de um autor | 10 |
| Com coorientador identificado | 0 |
| Digitalizados sem texto | 0 |
| DOCX acadêmico legível | 0 |
| Tamanho | 176 KB a 8,5 MB; 13 a 414 páginas |

## 8. Avaliação inicial do parser

Método: processamento local. Nenhum trecho, nome ou título foi enviado a serviço externo nem exibido na sessão de trabalho; as saídas traziam só identificadores, contagens e texto mascarado. Por isso o gabarito manual existente foi reutilizado, e não refeito por leitura. Conferiu-se que seus valores aparecem no texto dos documentos, com uma exceção de título (D16), não verificável dessa forma.

| Campo | Correto | Incorreto | Ausente | Inexistente no documento | Indeterminado | Precisão | Cobertura |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Título | 17 | 0 | 1 | 0 | 0 | 100% | 94% |
| Autores | 18 | 0 | 0 | 0 | 0 | 100% | 100% |
| Orientador | 16 | 0 | 0 | 2 | 0 | 100% | 100% |
| Ano | 15 | 0 | 0 | 2 | 1 | 100% | 100% |
| Curso | 14 | 1 | 0 | 3 | 0 | 93% | 93% |
| Resumo | 16 | 0 | 0 | 2 | 0 | 100% | 100% |
| Palavras-chave | 13 | 1 | 0 | 4 | 0 | 93% | 93% |
| Tipo | 16 | 0 | 0 | 1 | 1 | 100% | 100% |

- Aprovados automaticamente: 14, **nenhum com campo incorreto**.
- Encaminhados à revisão: 4 acadêmicos (D01 com erro; D06, D07 e D16 sem ano ou outros dados no documento) e os 3 não acadêmicos.
- Não acadêmicos aprovados: 0. Inválidos recusados: 2 de 2.
- Falsos positivos de campo: 2, ambos no D01, que foi para revisão.

Área do conhecimento não existe no modelo e não foi avaliada.

## 9. Erros encontrados

| Nº | Erro | Gravidade | Origem |
| --- | --- | --- | --- |
| 1 | DOCX com sumário automático, marcador no corpo ou controle de conteúdo **não podia ser importado** (`AttributeError`). Confirmado com arquivo salvo pelo Word | Alta | Anterior à Etapa 18 |
| 2 | O leitor omitia o texto de controles de conteúdo do DOCX | Alta | Anterior |
| 3 | PDF truncado, com 15 de 38 páginas em branco, era aprovado automaticamente | Alta | Anterior |
| 4 | Título cortado antes de linha com nome de instituição era aprovado | Média | Anterior |
| 5 | “Orientadores: A e B” perdia o orientador e o documento era aprovado | Média | Anterior |
| 6 | “Prof.ª Dr.ª” não era reconhecido | Baixa (ia para revisão) | Anterior |
| 7 | Resultado da Integridade deixava a janela com 1.122 px, fora da tela em 768 px | Média | Anterior |
| 8 | Botões sobrepostos na Importação; texto cortado na Lixeira em telas estreitas | Média | Anterior |
| 9 | Roda do mouse sobre lista sem foco trocava o valor | Média | Anterior |
| 10 | Listas sem pesquisa por digitação e com textos cortados | Usabilidade | Relatado durante a validação |
| 11 | Itens do catálogo sem texto para leitor de tela | Acessibilidade | Anterior |
| 12 | O desmonte ao fechar destruía duas vezes a lista do `QCompleter` | Alta | Introduzido na Etapa 18; latente até haver autocomplete, corrigido antes de qualquer candidata |

## 10. Melhorias aplicadas

| Commit | Correção |
| --- | --- |
| `7fdeb25` | Leitura de DOCX com estruturas do Word (parser e visualizador); título em preposição e orientador plural vão para revisão; “Prof.ª” |
| `33017e0` | PDF recomposto pelo MuPDF vai para revisão, com motivo visível; a conferência humana encerra a dúvida |
| `004623d` | Integridade, Importação e Lixeira acessíveis em telas baixas |
| `b4d1eae` | Ajuste da regra de título: letra final (“Turma A”) não é corte. A suíte detectou o excesso da primeira versão |
| `1ec6b70` | Listas pesquisáveis, proteção da roda do mouse, texto acessível e desmonte seguro |

**Listas de seleção.** Um arquivo (`src/ui/combo.py`) com duas classes. As listas dinâmicas aceitam digitação: filtros do catálogo (curso, palavra-chave, ano e orientador), filtros das tabelas administrativas, curso no primeiro acesso, no usuário, na importação, na edição e na Central, e a pasta da importação. Digitar só sugere; o índice muda uma vez, ao confirmar. Texto inexistente volta ao valor anterior; campo apagado volta a “Todos” ou à opção neutra. Tipo documental, situação, perfil, itens por página e ajuda continuam listas simples. Autores e orientadores são campos de texto.

## 11. Melhorias rejeitadas

| Sugestão | Motivo |
| --- | --- |
| Palavras-chave separadas por `/` ou `\|` | Ausente na amostra; `/` é ambíguo; corrigível na edição |
| RA ao lado do nome, artigo com cabeçalho de revista | Já vão para revisão |
| Vocabulário de nomes próprios e títulos em inglês | Erram para o lado da revisão; mudança ampla |
| Corrigir o D01 | Cabeçalho em versalete quebrado e curso divergente no próprio documento; revisão é o destino certo |
| Keywords em inglês quando não há em português | Decisão de projeto existente |
| OCR, campo de área, vários orientadores | Fora do escopo |

## 12. Comparação antes e depois

| Medida | Antes | Depois | Classificação |
| --- | --- | --- | --- |
| Documentos reais com resultado idêntico | — | 23 de 23 | Permaneceu igual |
| Totalmente corretos | 17 de 18 | 17 de 18 | Igual |
| Aprovados / em revisão (acadêmicos) | 14 / 4 | 14 / 4 | Igual |
| Aprovados com campo incorreto | 0 | 0 | Igual |
| Tempo total do parser | 2,38 s | 1,91 a 2,14 s | Igual |
| Bateria sintética (61 casos): sem problema | 48 | 50 | Melhorou |
| Bateria: valor errado aprovado automaticamente | 4 | 3 | Melhorou |
| Estruturas DOCX do Word que falhavam | 3 | 0 | Melhorou |
| Documentos que pioraram | — | 0 | — |

As melhorias não aparecem na amostra real porque ela não contém esses casos. Os três erros restantes da bateria são os separadores `/` e `|` e a política de keywords em inglês.

## 13. Importação completa

| Etapa | Resultado |
| --- | --- |
| Individual | A |
| Entrada, com cópias | Válidos integrados; inválido permaneceu na Entrada |
| Lote com os 23 arquivos, em segundo plano | 5,1 a 6,7 s; 3 duplicados reconhecidos, 2 inválidos recusados |
| Registros gravados | 21, todos com SHA-256 igual ao original |
| Central de Revisão | 4 corrigidos e aprovados; reprocessar preservou os campos editados |
| Duplicidade contra a Lixeira | Detectada |
| Integridade com SHA-256 | Somente anos ausentes nos 3 documentos em revisão |

## 14. Preservação dos originais

**23 de 23** com SHA-256 e data de modificação inalterados, conferidos após cada execução.

## 15. Desempenho

| Medida | Resultado |
| --- | --- |
| Maior pausa da interface durante o lote | 24 a 35 ms |
| Pior abertura no visualizador | 0,55 a 0,83 s (documento de 414 páginas incluído) |
| Pesquisa no catálogo | 330 a 360 ms por redesenho, limitado a 30 cartões e independente do tamanho do acervo |
| Memória (aplicativo e leitor) | Pico de 451 a 787 MB, conforme o plugin gráfico e o maior documento |

Medições em disco local. Um lock de processo encerrado à força só é retomado após 10 minutos, por projeto.

## 16. Backup e restauração

| Verificação no EXE | Resultado |
| --- | --- |
| `backup`, `verify`, `restore` | A (19 arquivos) |
| Restaurado idêntico à origem por SHA-256 | A |
| Backup adulterado é recusado | A |
| Login de administrador e aluno, catálogo, visualizador 5 de 5, Lixeira, histórico e integridade na cópia | A |
| Ensaio `rehearse_recovery.py` com os dois pacotes reais | A (7 etapas, 21 arquivos) |

## 17. Rollback para a 1.0.1

| Situação | Resultado |
| --- | --- |
| EXE 1.0.1 real, pela interface, em cópia usada pela 1.0.2: login, pesquisa, detalhe e documento no visualizador | A |
| Catálogo com 5 trabalhos, visualizador 5 de 5, Lixeira, histórico e integridade (código da `main`, que declara 1.0.1; o commit exato do pacote antigo não está registrado) | A |
| **Operação interrompida não resolvida** antes do retorno | R: a 1.0.1 mostra o diário como ilegível e o trabalho afetado fica indisponível. Nada é perdido |

Procedimento: na 1.0.2, resolva **Operações interrompidas**, faça backup verificado e só então retorne. Se não for possível resolver, restaure o backup anterior à atualização em vez de reutilizar a biblioteca. A versão antiga não foi alterada.

## 18. Validação do executável

| Verificação | Resultado |
| --- | --- |
| `--self-test` | 6 de 6 |
| `--qa-smoke` (15 fluxos) | **39 de 39** (26 `offscreen`, 13 `windows`), saída 0 |
| Interface real, local e UNC | 25 de 25 |
| Mouse e teclado reais (listas, catálogo e consulta) | 18 de 18 |
| Eventos de queda no Windows | 0 |
| Desmonte com listas pesquisáveis | 15 de 15 no caso dedicado (antes 0 de 20) e 25 de 25 no roteiro completo |

## 19. Evidências para documentação

Capturas sintéticas em [`evidencias/validacao-final`](evidencias/validacao-final/), a 1366×768, salvo indicação.

| Arquivo | Demonstra |
| --- | --- |
| `01`, `02` | Configuração inicial e chave de recuperação (fictícia) |
| `03`, `04`, `05` | Login, primeiro acesso e login administrativo |
| `06`, `07`, `08` | Recuperação do aluno, recuperação administrativa e troca de senha |
| `09`, `10`, `10b`, `10c`, `11` | Catálogo, pesquisa, filtro com sugestões e catálogo do administrador |
| `12`, `13` | Visualizador com marca-d'água e consulta protegida |
| `14` a `20` | Administração: acervo, integridade, usuários, histórico, configurações, Lixeira e cursos |
| `21` | Diagnóstico |
| `22` | Resultado da integridade |
| `23`, `24` | Importação e resultado |
| `25` | Central de Revisão |
| `26`, `27` | Ajuda e Sobre |
| `1024x768-150-*` | Telas baixas: importação e integridade |

Gabarito, relatórios detalhados, roteiros e resultados com dados reais ficam em `qa_local/` e `avaliacao_local/`, ignorados pelo Git.

## 20. Pendências institucionais

Impedem a distribuição definitiva:

1. Licença da aplicação e regime AGPL do MuPDF (titulares e Fatec).
2. Aceite da leitura direta dos arquivos e das ACLs (biblioteca e TI).

Dependem da visita: duas estações em SMB real, antivírus e SmartScreen, proteção de captura física, leitor de tela, DPI físico e Excel institucional.

Limitações conhecidas: DOCX em apresentação simplificada, sem imagens; nenhum DOCX acadêmico real na amostra; no Histórico a 1024×768 com 150%, um botão e as datas aparecem com texto cortado, sem impedir o uso; mensagem técnica do Windows em permissão negada; editar um documento aprovado sem estrutura acadêmica o devolve à revisão se não for marcado como revisado.

## 21. Veredito técnico

O sistema funciona como planejado. Os defeitos comprovados foram corrigidos com mudanças pequenas e regressões, sem alteração dos resultados na amostra real e sem novas dependências. A candidata `1ec6b70` está pronta para a homologação presencial e permanece bloqueada para distribuição até as decisões da seção 20.
