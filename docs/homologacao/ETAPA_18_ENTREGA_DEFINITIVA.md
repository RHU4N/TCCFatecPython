# Etapa 18 — Preparação da entrega definitiva

**Situação de entrega** — Não apto para homologação presencial no estado atual de autorização. A distribuição depende dos titulares do código e da aceitação institucional das ACLs, leitura direta e demais limites. O ambiente de uso segue Windows/PySide6, offline e armazenamento em arquivos.

## Base e método

A auditoria A é o rascunho local preservado com SHA-256 `b13954c8e1a1b34927ecf5a40efd390e8dfa2bcd18fdc12a8d49cf1fb9749738`. A auditoria B está em Etapa 17 — Auditoria da entrega (arquivo interno), sobre `addb64ca730381dbcc5f1b7b62bc255cc06b3f85`. A reorganização das prioridades conservou os achados da primeira auditoria. A tabela relaciona cada ID, seu estado observado e a ação na branch `homologacao/etapa-18-entrega-definitiva`. As referências aos testes indicam a cobertura e os quantitativos realizados constam da evidência de validação.

## Revisão de escopo e congelamento

A etapa passou a ter o objetivo de concluir o produto. Nenhuma funcionalidade nova entra a partir daqui. As alterações acumuladas foram classificadas assim:

| Alteração | Classificação | Decisão |
| --- | --- | --- |
| Lock parcial após falha de `fsync` e heartbeat que parava na primeira falha | Defeito comprovado | Mantida |
| Diário da mudança de curso | Defeito comprovado (documento podia ficar sem referência após queda) | Mantida e corrigida. A versão anterior desta etapa perdeu o desfazer imediato e deixava diário obsoleto, que virava ocorrência permanente na Integridade |
| Encerramento com operações em curso, viewer liberado em `done()`, entrega de sinais com checagem do destino | Melhoria necessária de confiabilidade | Mantida |
| Desmonte ordenado da interface em todas as saídas (`close_application`) | Defeito comprovado, com dump | Incluída nesta revisão |
| Cancelamento da importação por `Event` próprio | Melhoria necessária de confiabilidade | Mantida. O teste dependia de `pytest-qt`, ausente do lock, e foi reescrito |
| Entrada discente recusa sessão ADMIN; custo uniforme e piso de horário na recuperação | Defeito comprovado | Mantida |
| Falha de leitura de `settings.json` e de contas não é tratada como ausência | Defeito comprovado | Mantida |
| Texto literal em mensagens e proteção de fórmulas nos três CSVs | Defeito comprovado | Mantida |
| Histórico após meia-noite UTC e empate de horário na paginação | Defeito comprovado | Mantida |
| DOCX sem conteúdo é recusado | Melhoria simples | Mantida e corrigida. Recusava DOCX válido com texto em controles de conteúdo |
| Sobrenomes Nascimento, Sacramento, Camões e Sarmento no parser | Defeito comprovado | Mantida |
| Dependências por hash, identificação do build, inventário e manifesto | Melhoria necessária (licenciamento e rollback) | Mantida |
| Backup, verificação e restauração no EXE (`--maintenance`) | Melhoria necessária (a TI não precisa de Python) | Mantida. Reutiliza o script existente, sem interface gráfica |
| Integridade com orientação, preparo pendente e atalhos | Melhoria simples | Mantida |
| Ajuda local, Sobre e diagnóstico exportável sem dados pessoais | Melhoria simples | Mantida |
| Busca por termos em outra ordem | Funcionalidade adicional pequena | Mantida, sem ampliação |
| Três perfis de build (`base`, `teclado`, `minimo`) | Complexidade desnecessária | **Removida**. Resta uma configuração |
| PDFs dos manuais, PDF técnico e gerador com ReportLab | Funcionalidade dispensável nesta etapa | **Removida**. Permanece no histórico (`3613109`) |
| Referência ABNT, OCR, painéis, reconciliação automática, nova migração de senha | Fora do escopo | Não implementadas |

Pontos em aberto:

- **Dependem de decisão institucional:** licença da obra e redistribuição (P0-01) e aceite da leitura direta e das ACLs (P0-02).
- **Dependem da infraestrutura da Fatec:** SMB real com duas estações, ACLs efetivas, antivírus, SmartScreen, leitor de tela e desempenho.
- **Limitações arquiteturais aceitas no projeto:** quem lê o PDF no aplicativo lê os mesmos bytes no Windows, o autocadastro não tem servidor, os logs em arquivo não são trilha inviolável e o DOCX tem apresentação simplificada.
- **Queda ao encerrar:** reproduzida nesta etapa em 2 de 14 smokes da candidata `578ce05` (`0xc0000005` e `0xc0000409`), que foi reprovada. Os dois dumps mostram a mesma pilha: no encerramento do Python, o PySide destruía em ordem arbitrária as janelas ainda vivas. O relatório já estava gravado nos dois casos. `close_application` passou a desmontar a interface em ordem, em todas as saídas. O incidente histórico tem o mesmo código e módulo da segunda queda; sem o dump original, a causa comum é provável e não comprovada.

## Reconciliação dos achados

| ID A / ID B | Problema e evidência | Correção, teste e estado | Risco residual / responsável |
| --- | --- | --- | --- |
| A P0-01 / B P0-01 | Ausência de licença autoral decidida e avisos. MuPDF AGPL e coleta Qt GPL; CI tinha PyMuPDF 2.2 com 16 ONNX ausentes na cópia local. | Lock de wheels, seleção PE, avisos de wheels, SBOM e fonte correspondente vinculado à candidata. Validar ZIP e smokes da configuração única de build. [Build](../BUILD_FATEC.md) · [Licenças](../LICENCAS_FATEC.md) | **Aberto P0**. Titulares e responsável institucional aprovam rota compatível, fonte e avisos da cadeia nativa. |
| A P0-02 / B P1-01 | Um evento `0xc0000409` em `ucrtbase.dll`. As causas propostas para Qt/worker eram hipóteses. `done()` podia contornar a limpeza explícita do viewer. | Limpeza idempotente no viewer, sinal na GUI com checagem de validade, expiração com drenagem e `freeze_support` antes de Qt. Qt controla a destruição dos QRunnable iniciados; a correção preserva essa propriedade e evita chamadas de UI em wrappers inválidos. Testes de sessão e smoke de expiração. | Queda ao encerrar reproduzida e corrigida (ver revisão de escopo). A TI registra o dump se houver nova ocorrência. |
| A P0-03 / B P1-02 | `os.fsync` inicial podia deixar descritor/lock e falha breve encerrava heartbeat. Mudança de curso usava `shutil.move` sem intenção persistida. | Fechamento/limpeza da aquisição parcial, heartbeat com identidade e renovação, rename no mesmo volume e diário de troca de curso. Falha comum desfaz a mudança e encerra o diário, e a queda do processo mantém o diário para recuperação. Injeção ENOSPC, rename bloqueado, falha de metadados e interrupção em `test_etapa18_delivery.py`. Lock ativo conferido em SMB de loopback na própria máquina. | Validar perda/reconexão SMB, TTL e concorrência real com duas estações. TI. |
| A P0-04 / B P0-02 e P1-04 | Identificação pessoal em amostra histórica, caminhos locais e fronteira de ACL. | Evidências versionadas higienizadas e documentação de operação entregue sem relatórios históricos. Matriz de identidade, direitos de pasta pai, dados temporários e logs no [checklist](CHECKLIST_PRESENCIAL.md). | **Aberto P0 institucional**. Histórico anterior permanece sob acesso restrito. Aluno que lê bytes no APP também os lê no Windows. TI e biblioteca. |
| A P1-01 / B P0-01 e P2-01 | Builds com versões e hashes distintos. | CPython fixado, wheels por SHA-256, manifesto de arquivos/ZIP, VSVersionInfo, About e diagnóstico. A spec ativa está em `scripts/BibliotecaTcc.spec`. Os pacotes anteriores foram preservados como históricos. | PSF 3.13.18 inclui correções; foi disponibilizado como fonte. TI e manutenção definem avaliação de segurança antes da entrega. |
| A P1-02 / B P2-02 | Varredura ignorava problemas de modelo e preparo. | Verifica `Tcc.from_dict`, percorre acervo em uma listagem, sinaliza erro, arquivos órfãos, duplicados, preparo e histórico de operações. Orientações e atalhos de retomada. Testes de integridade e de staging. | Preservar sobras de lote ativo e revisar casos ambíguos. Biblioteca e TI. |
| A P1-03 / B P1-02 | Leitura concorrente de JSON podia falhar durante replace; fallback STUDENT confundia ausência e acesso. | Retentativa curta nas seis leituras auditadas; `strict_exists` discente e distinção de acesso negado. Cobertura da suíte e concorrência local. | Sem garantia de leitura em interrupção prolongada de SMB. TI. |
| A P1-04 / B P1-03 | Diferença de custo na rejeição de códigos, relógio de cliente podia permitir reuso de ticket. | Derivação de custo semelhante em rejeições, piso do timestamp na emissão, compare-and-set de credencial e limpeza somente do ticket consumido. Suíte de recuperação ADMIN/discente. | Limitação local de tentativas e cópias dos hashes legíveis continuam no modelo operacional. Biblioteca. |
| A P1-05 / B P0-02 | Serviços internos aceitam chamadas confiáveis sem sessão. Poder de escrita real depende da ACL. | Fluxos UI validam papéis, autoridade ADMIN vem de arquivo separado. Chamadas internas de instalação, migração e testes usam contratos existentes. API externa ausente. Revisar testes de privilégios e entrada administrativa. | ACL efetiva e identidades Windows distintas ainda necessárias. TI. |
| A P1-06 / B P1-04 | Tooltips, mensagens e labels dinâmicos utilizavam AutoText. | Escape de tooltips de tabelas, cursos, metadados, importador e domínios, mensagens em texto literal. Revisão das telas de importação e histórico. | Texto vindo de futuras telas deve passar pelos helpers. Manutenção. |
| A P1-07 / B P1-04 | Logs de sessão atravessavam UTC, empate de timestamp e leitura inválida. | Rotação de pasta UTC por evento, cursor composto de horário, arquivo e linha, UTF-8 robusto, proteção de redirecionamento na escrita e escape de atributos adicionais. Suíte de histórico e testes sintéticos do cursor. | JSONL não é trilha inviolável. Retenção e ACL de append em duas estações. TI. |
| A P1-08 / B P1-05 | Acesso negado em arquivo de implantação era tratado como JSON inválido, sonda criava estrutura. | Falha fechada em I/O, rejeição de link, sonda lê/testa só diretórios existentes com arquivo exclusivo transitório. Testes de configurações e cenário raiz ausente. | Resultado de uma identidade não comprova as ACLs da outra. TI. |
| A P1-09 / B P1-02 e P2-02 | DOCX sem conteúdo, contagem de temporários, cursos associados à restauração e heurísticas de nomes. | Validação de conteúdo estrutural DOCX (inclusive em controles de conteúdo) e exclusão de temporários na contagem. Restauração preserva curso legado e informa inconsistências. Evidência do parser conserva revisão humana. | Reflow real e novos padrões de capa precisam de amostra autorizada. Não expandir heurísticas do parser sem avaliação. Biblioteca. |
| A P1-10 / B P1-03 | TI precisava Python para backup e destino parcial podia aparecer utilizável. | `--maintenance backup/verify/restore` no EXE, recibo e publicação de cópia verificada em destino novo. Ensaio completo inclui restauração e rollback. | Reaplicar ACLs e repontar settings na cópia. Backup em janela parada. TI. |
| A P1-11 / B P1-05 | Manuais e resultados de fases divergiam. | Checklist único, ficha, manuais Markdown por público, guia rápido e ajuda local. [Guia de build](../BUILD_FATEC.md). | Aceite e treinamento em campo. Biblioteca/TI. |
| A P1-12 / B P1-02 e P1-05 | Nomes longos e semântica de caminho UNC/redirecionamento. | Recomendar raiz curta, documentar limite e recusa de reparse points. Preservar os nomes já persistidos e testar no caminho real. | **Verificação presencial** de maior caminho e ajustes de política Windows. TI. |
| A P2-01 / B P2-01 | Ajuda e identificação do build. | Menu Ajuda, Sobre e Configurações com guias locais e identidade incorporada. Smoke e inventário verificam artifact/hash. | Mostrar documentação de papel na orientação presencial. Biblioteca. |
| A P2-02 / B P2-01 | Exportação de diagnóstico com risco de vazar caminhos. | Relatório exportável por lista permitida, resultados resumidos, rotação local e sanitização. Teste verifica ausência de conteúdo privado sintético. | Arquivo técnico local ainda exige restrição de acesso. TI. |
| A P2-03 / B P2-02 | Busca por substring e intolerância à ordem/pontuação. | Mantida a correspondência direta e adicionada busca por termos normalizados. Testes de pesquisa e filtros. | Sem correção semântica de grafia. Biblioteca. |
| A P2-04 / B P2-02 | Indicador de foco e espaço na UI compacta. | Foco visível e ações de reconciliação em duas linhas, rótulos acessíveis e ajuda por menu. Cobertura de telas pequenas e teclado. | Narrador/NVDA, DPI e estação real. Biblioteca e TI. |
| A P2-05 / B P2-03 | Conhecimento crítico no autor, abstrações duplicadas. | Docstrings e contratos em português junto a sessão, lock, concorrência, recuperação, build e viewer. Reuso do worker genérico compatível com chamadas existentes. | Manter documentação nas próximas mudanças. Manutenção. |
| A P2-06 / sem ID B | Limite de senha e oportunidade de migração do PBKDF2. | Requisito de preservar credenciais existentes tem precedência. Parâmetros atuais ficam documentados. Uma migração com metadado versionado e compatibilidade precisa ensaio próprio. | **Adiado P2**. Manutenção. |
| A P2-07 / B P1-04 | Valores CSV interpretáveis como fórmulas em Inventário, Histórico e Lixeira. | Sanitizador compartilhado com BOM UTF-8, separadores anteriores, escalares legítimos e guardas de linhas. Teste de todos os pontos de exportação. O caractere `|` isolado permanece texto. | Validar Excel da Fatec, tratar CSVs como dados internos. Biblioteca. |
| A P2-08 / sem ID B | Retenção de lotes concluídos e verificação dupla de hash. | Política operacional de retenção e custódia. Hashes separados continuam protegendo identidade em trajetórias distintas. | Sem exclusão automática ou redução de checagens. Biblioteca e TI. |
| A P2-09 / B P2-03 | Documentação técnica completa em template institucional. | **Fora desta etapa.** Será produzida separadamente a partir do [handoff](ETAPA_18_HANDOFF.md). Os fontes LaTeX ficam como rascunho congelado e os PDFs gerados saíram da árvore. | Uso institucional das marcas. Biblioteca/TI. |
| A P3-01 / B P3-01 | Referência automática ABNT não é necessária à operação. | Avaliada e adiada. Variações de autoria, tipologia e dados incompletos exigem validação que a amostra atual não suporta. | Biblioteca cita manualmente até demanda demonstrada. |
| A P3-02 / sem ID B | Arquivos grandes e possíveis refatorações. | Ajustes de ciclo de vida localizados; sem reestruturação generalizada. | Refatoração só com regressões cobertas e benefício medido. Manutenção. |
| A P3-03 / sem ID B | Primeira leitura de catálogo volumoso em SMB. | Preservar cache e varredura estrita de duplicidade. Medição representativa presencial. | Índice adicional só após comprovar gargalo de campo. TI. |
| A P3-04 / B P0-02 | Authenticode e bloqueios SmartScreen. | Preparar política de execução e hash; assinatura depende de certificado autorizado. | TI decide e revalida o hash depois de qualquer assinatura. |

## Resultado da validação

> Esta candidata (`0fbc8c3`) foi substituída por `1ec6b70` na [validação final](VALIDACAO_FINAL_CANDIDATA.md). Os dados abaixo são o registro histórico dela.

Candidata única, gerada de árvore limpa em 30/11/2026. Este registro foi escrito depois do build e só altera documentos que não entram no pacote.

| Item | Valor |
| --- | --- |
| Versão e build | `1.0.2` · `1.0.2-0fbc8c3c0fa6-20261130T043411535151Z` |
| Commit | `0fbc8c3c0fa6995b2313fd30b4bb73e6798d20f8` |
| SHA-256 do ZIP | `d5292b17474379949703a9601b0ec63b7acb1b9d5069b501e94290a06e31daaf` |
| SHA-256 do EXE | `b4cf32c8e6bb031b1d7041044aa043e96d42c26cc87b7de6026ec3872d84ead9` |
| SHA-256 do fonte correspondente | `5c0ba9c12dc6f2d0a34a7f5fcba0f31479a1522b94eceae6c781848f7f0ae623` |
| Ambiente | Windows 11 x64, CPython 3.13.17, dependências instaladas por hash |
| Situação | Bloqueada para distribuição (P0-01 e P0-02) |

| Verificação | Resultado |
| --- | --- |
| `compileall` e `pip check` | Sem erros |
| Suíte completa | **528 aprovados**, 0 falhas, 0 ignorados, 543 s |
| Conteúdo do pacote | 359 arquivos iguais ao manifesto e ao ZIP; sem modelos ONNX, teclado virtual ou Qt PDF |
| `--self-test` no EXE | 6/6 |
| `--qa-smoke` no EXE | 15/15 fluxos em **42 de 42** execuções (21 `offscreen`, 21 `windows`), saída 0 e nenhum evento de queda. Antes da correção, 2 quedas em 14 |
| Abertura e fechamento da janela de login | 6 de 6 com saída 0; em 3 delas EXE e biblioteca por UNC de loopback |
| Backup, verificação, restauração e retomada | Aprovado em raiz sintética isolada, 21 arquivos conferidos por SHA-256, origem inalterada |
| Rollback de pacote | Aprovado com o pacote anterior real (`1.0.1`, EXE `e2a5171e346e6e158184d564c79bd081f1476dac0d8696c5be37fff6f0fdf6c4`): troca, retorno, `settings.json` preservado e autoteste |
| Lock ativo em SMB de loopback | Outro processo não tomou o lock, mesmo com prazo vencido |

Limites desta evidência:

- O loopback usa SMB na mesma máquina. Não substitui duas estações, as ACLs e a rede da Fatec.
- No rollback, o pacote anterior executou o autoteste. Ele não reabriu pela interface uma biblioteca alterada pela versão nova. A versão `1.0.1` não conhece o diário de mudança de curso e o mostraria como ilegível. Antes de retornar, resolva **Operações interrompidas** na versão nova.
- Os smokes são automatizados e usam dados sintéticos. Não são homologação presencial.

## Validação e correlação com a candidata

O roteiro está em [Build](../BUILD_FATEC.md). O ensaio de recuperação usa `scripts/rehearse_recovery.py` e o script de estresse é `scripts/verify_candidate.ps1`. Identificador, commit, SHA-256 do pacote, amostras de comparação, execução e PR são registrados após as verificações, no mesmo relatório. A candidata não é aprovada para distribuição enquanto persistir o bloqueio legal ou a decisão institucional estiver pendente.
