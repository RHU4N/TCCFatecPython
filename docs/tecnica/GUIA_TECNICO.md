# Guia técnico de manutenção — Biblioteca de Trabalhos Acadêmicos

**Autor:** Rhuan Santana da Silva · Estágio supervisionado, DSM, Fatec Cotia (2026).  
**Revisão:** 02/12/2026 · versão de referência 1.0.2, commit de build `da9d8fd677df0baf27852224b3d9e6eb42d4c1bc`.  
**Base de código conferida:** `1ac84bf1a0ea27154986b723b866790aa720d577`, main, PR #7 incorporado.

O autor informou a entrega da aplicação à Fatec. O guia é dirigido a quem assume a manutenção, sem depender do autor. Não é laudo de aceite presencial: a versão realmente instalada e as permissões efetivas devem constar do registro institucional. Não há mudança de executável nesta revisão.

## 1. Escopo e decisões de arquitetura

O objetivo é organizar o acervo acadêmico e restringir sua consulta às estações autorizadas pela instituição, com busca, filtros, visualização protegida e registro de consultas. A biblioteca mantém o catálogo; a TI mantém a infraestrutura e as permissões. O estudante se cadastra localmente sem informar curso e consulta todos os trabalhos ativos. Curso é informação obrigatória do TCC, não requisito de identidade. Não há validação automática de conformidade ABNT, OCR ou autenticação SIGA/Microsoft.

A solução utiliza Python, PySide6 (Qt), PyMuPDF/MuPDF, python-docx/lxml e PyInstaller. O servidor é um servidor de arquivos SMB, **não** um backend. Não há API, banco dedicado, serviço em nuvem ou dependência de internet. O LibreOffice é opcional e separado, utilizado na estação que importa DOCX. A escolha reduz infraestrutura e facilita operação offline; em contrapartida, a segurança depende das ACLs, a latência depende da rede e os processos precisam coordenar gravações.

```mermaid
flowchart LR
  A["Estação de aluno / Qt"] -->|Atalho UNC| P["App: EXE + _internal"]
  B["Estação da biblioteca / Qt"] -->|Atalho UNC| P
  A -->|Leitura e escrita permitidas| L["Library: arquivos JSON, PDF/DOCX e logs"]
  B -->|Operações administrativas| L
  P -.->|settings.json aponta para| L
  B --> D["Processo auxiliar de documentos"]
  A --> E["Processo auxiliar de documentos"]
  D --> L
  E --> L
```

Cada estação executa seu próprio processo, usa CPU/RAM locais e mantém sessão própria. Atualizar App central, com todas as instâncias encerradas, altera os atalhos sem reinstalar Python em cada estação.

## 2. Mapa de implementação

| Responsabilidade | Arquivos principais |
| --- | --- |
| Composição e ciclo de vida | [main.py](../../src/main.py), [version.py](../../src/version.py) |
| Configuração inicial | [library_setup.py](../../src/services/library_setup.py), [settings_service.py](../../src/services/settings_service.py), [setup_dialog.py](../../src/ui/setup_dialog.py) |
| Domínio | [Tcc](../../src/models/tcc.py), [User](../../src/models/user.py) |
| Identidade e sessão | [authentication.py](../../src/services/authentication.py), [identity.py](../../src/services/identity.py), [user_repository.py](../../src/services/user_repository.py), [login_throttle.py](../../src/services/login_throttle.py) |
| Recuperação | [password_recovery.py](../../src/services/password_recovery.py), [admin_recovery.py](../../src/services/admin_recovery.py) |
| Acervo | [tcc_service.py](../../src/services/tcc_service.py), [search_service.py](../../src/services/search_service.py), [course_catalog.py](../../src/services/course_catalog.py) |
| Importação | [batch_import_service.py](../../src/services/batch_import_service.py), [entry_sync_service.py](../../src/services/entry_sync_service.py), [import_journal.py](../../src/services/import_journal.py) |
| Parser | [metadata_extraction_service.py](../../src/services/metadata_extraction_service.py), [metadata/](../../src/services/metadata/) |
| Persistência e integridade | [library_paths.py](../../src/services/library_paths.py), [local_storage.py](../../src/storage/local_storage.py), [shared_file.py](../../src/storage/shared_file.py), [path_safety.py](../../src/storage/path_safety.py), [integrity_service.py](../../src/services/integrity_service.py) |
| Visualização | [document_runtime.py](../../src/services/document_runtime.py), [document_handlers.py](../../src/services/document_handlers.py), [docx_preview.py](../../src/services/docx_preview.py), [viewer_view.py](../../src/ui/viewer_view.py), [capture_protection.py](../../src/ui/capture_protection.py) |
| Interface administrativa | [admin_console.py](../../src/ui/admin_console.py), [admin_catalog.py](../../src/ui/admin_catalog.py), [admin_common.py](../../src/ui/admin_common.py), [admin_users.py](../../src/ui/admin_users.py), [admin_settings.py](../../src/ui/admin_settings.py) |
| Operações em segundo plano | [workers.py](../../src/ui/workers.py), [main_window.py](../../src/ui/main_window.py), [combo.py](../../src/ui/combo.py) |
| Histórico e manutenção | [log_service.py](../../src/services/log_service.py), [backup_library.py](../../scripts/backup_library.py), [build_fatec.ps1](../../scripts/build_fatec.ps1), [verify_candidate.ps1](../../scripts/verify_candidate.ps1) |

A camada UI coordena interações; serviços aplicam regras; storage gerencia o filesystem. Não transferir lógica de autorização para widgets nem misturar escrita do acervo com renderização de documentos. Preservar invariantes documentados nas docstrings.

## 3. Persistência e contratos

```text
BibliotecaTCC/
  App/
    BibliotecaTcc.exe
    _internal/
    Data/settings.json
    Data/instalacao.json
  Library/
    Entrada/
    TCCs/<curso>/<UUID>/document.pdf (ou document.docx)
    TCCs/<curso>/<UUID>/metadata.json
    TCCs/<curso>/<UUID>/.visualizacao.pdf (opcional)
    TCCs/<curso>/<UUID>/.visualizacao.json (opcional)
    Lixeira/<UUID>/...
    Contas/admins.json
    Contas/installation.json
    Contas/admin_recovery.json
    Contas/recovery.json
    Contas/students/users.json
    Contas/users.json (legado, quando presente)
    Dados/courses.json
    Dados/allowed_email_domains.json
    Dados/app_settings.json
    Dados/operacoes/
    Dados/lotes/
    Dados/importacoes-preparo/
    Logs/<data UTC>/<computador>_<sessao>.jsonl
```

Os caminhos de dados são centralizados em LibraryPaths. Diretórios e arquivos administrativos podem surgir sob demanda. O catálogo não depende de catalog.json: o conjunto de registros individuais é a fonte de verdade. Não editar arquivos à mão em produção.

| Campo de Tcc | Semântica |
| --- | --- |
| id | Identidade estável |
| titulo, autores, curso, ano | Obrigatórios para publicação; autores são lista |
| orientador, resumo, palavras_chave, tipo_documental | Metadados de busca; palavras-chave são lista |
| referencia_documento, sha256, nome_arquivo_original | Vínculo controlado ao original e verificação de conteúdo |
| status, status_anterior | ATIVO, REVISAO ou ARQUIVADO e referência para recuperação |
| origem_metadados, campos_editados_manual, evidencias_metadados | Proveniência, proteção da decisão humana e justificativas da extração |
| importado_em, atualizado_em | Datas do registro |

User contém id, ra, nome, email_institucional, role, active, password_hash, password_salt, created_at, updated_at, curso (legado, pode ficar vazio), must_change_password e password_changed_at. account_store é origem em memória, não dado confiável do JSON. Preservar defaults, nomes e tipos dos campos. O curso discente não é usado como autorização. Curso do trabalho é resolvido por nome e apelidos; renomear curso não move automaticamente a pasta. Alterar safe_course_folder_name sem migração pode invalidar caminhos existentes.

## 4. Inicialização, identidade e segurança

```mermaid
flowchart TD
  A[Iniciar EXE] --> B[Resolver configuração e inspecionar raiz]
  B --> C{Situação}
  C -->|Nova e autorizada| D[Selecionar pasta, testar, confirmar sob lock]
  C -->|Biblioteca válida| E[Validar contas]
  C -->|Falha, corrupção ou inconsistência| F[Diagnóstico; interromper]
  D --> G{Primeiro ADMIN necessário?}
  G -->|Sim| H[Criar ADMIN sob lock e guardar chave]
  G -->|Não| E
  H --> I[Administração]
  E --> J[Login]
```

Precedência: TCC_LIBRARY_ROOT (ou TCC_STORAGE_PATH legado), configuração central, e App/Library quando já contiver biblioteca. Caminho relativo parte de App. instalacao.json registra a situação da implantação e impede que desaparecimento da biblioteca seja interpretado como instalação nova. settings.json ilegível ou corrompido não autoriza fallback. O endereço pode ser alterado em Administração > Configurações, com permissão Windows, aviso e reinício; os dados permanecem na origem.

Primeiro ADMIN: e-mail e senha; sem senha padrão. A chave administrativa de 24 caracteres deve ficar fora do compartilhamento, sob custódia institucional. Recuperação administrativa é offline, com chave global e e-mail ativo; rotação recuperável em três fases. Aluno cria conta com RA, nome, e-mail de domínio autorizado e senha confirmada. O domínio é validação sintática, não prova matrícula ou controle do e-mail. Senha própria da biblioteca: mínimo 8 caracteres, letra e número. PBKDF2-HMAC-SHA256, salt individual e 310.000 iterações; não há senha em texto claro. Cinco falhas consecutivas geram espera local de 30 s, com crescimento até 5 min. Recuperação discente: código presencial de 12 caracteres, uso único e validade de 24 h ou senha temporária com troca obrigatória. Sessão em memória; inatividade padrão de 20 min, aviso um minuto antes. Encerrar oculta documentos e aguarda operações em andamento.

A autoridade ADMIN é Contas/admins.json, não a flag role inserida em JSON discente. Legado administrativo exige migração revisada; não confiar em promoção automática. Windows continua sendo a fronteira de autorização. A interface não concede privilégios do sistema operacional. Ver [ACLs](../DEPLOY_FATEC.md), [licenças](../LICENCAS_FATEC.md) e [handoff](../homologacao/ETAPA_18_HANDOFF.md).

## 5. Acervo, importação e revisão

```mermaid
flowchart LR
  S[PDF ou DOCX + curso escolhido] --> V[Validar documento e calcular SHA-256]
  V --> H{Duplicado / inválido?}
  H -->|Sim| X[Recusar e preservar origem]
  H -->|Não| P[Extrair metadados]
  P --> Q[Publicar original e JSON sob lock]
  Q --> R{Informações confiáveis?}
  R -->|Sim| A[ATIVO]
  R -->|Não| B[REVISAO]
  B -->|Correção e aprovação| A
  A --> C[ARQUIVADO]
  A --> L[Lixeira]
  B --> L
  C --> L
  L -->|Restaurar| D[Estado recuperado]
```

O curso escolhido pelo operador prevalece sobre o texto encontrado, sem apagar evidência da divergência. O lote aceita arquivos e pastas, com processamento em segundo plano e diário; cancelamento interrompe novas gravações em ponto seguro e não desfaz itens já publicados. Duplicidade por SHA-256 considera acervo, arquivados, Lixeira e lote. Na sincronização da Entrada, só remover a cópia operacional após confirmação da identidade da origem, metadados e hash do destino e se o operador marcou a opção. Não apagar originais externos.

O parser usa PyMuPDF e python-docx, não OCR. MetadataExtractionService inicia por quatro páginas e amplia em blocos de quatro, até dezesseis páginas, com orçamento de leitura de quatro segundos. As heurísticas consideram layout, estrutura, classificação e evidências de cada campo. Não inventar informações, nem abaixar confiança para aumentar aprovação. PDF recomposto ou sem texto exige atenção. Listas de palavras-chave preservam grafia e expressões compostas, priorizam português e só usam inglês na ausência de lista em português. O filtro normaliza caixa, acentos e espaços sem mudar metadados originais. A Central de Revisão mostra Situação, Conferir e Motivo (ausente, ambíguo, conflitante, baixa confiança); título, autores, curso e ano são obrigatórios. Reprocessar oferece prévia e preserva campos editados manualmente. Só um ADMIN aprova.

Consulta: catálogo ativa filtros combinados, pesquisa normalizada, 30 cartões por lote. O aluno só vê registros ATIVO. Arquivar não destrói; Lixeira é recuperável. Conferir integridade antes de reparar; não apagar diários ou originais para esconder erros.

## 6. Leitura de documentos e proteção

Qt envia trabalho lento a workers; a leitura/renderização usa processo auxiliar de documentos, reiniciado em falha com limite. O visualizador recebe páginas rasterizadas, aplica marca-d'água, mantém cache limitado e miniaturas. A sessão é encerrada em ordem; evitar callbacks em widgets destruídos ou destruir manualmente popup do QCompleter. Restrições de atalhos, menu e captura Windows são medidas de redução de risco, não DRM.

DOCX é mantido como original. Se LibreOffice estiver disponível na estação de importação, docx_preview cria derivado PDF uma vez com perfil isolado, campos ativos e destinos externos tratados, timeout e finalização de processo. O par .visualizacao.pdf/.visualizacao.json vincula SHA-256 do original e derivado. Derivado inválido é ignorado; fallback é leitura simplificada, sem fidelidade de imagens e paginação. Não instala LibreOffice nos clientes. O derivado acompanha a pasta no backup, Lixeira e mudança de curso. Fontes ausentes podem mudar aparência.

## 7. Consistência entre estações e histórico

```mermaid
sequenceDiagram
  participant A as Estação A
  participant B as Estação B
  participant L as Lock / Library
  A->>L: adquirir lock e conferir revisão
  B->>L: solicitar lock
  A->>L: gravar temporário, fsync e replace
  A->>L: liberar lock
  B->>L: adquirir e reler revisão
  L-->>B: conflito se revisão mudou
```

shared_file_lock cria lock com O_EXCL, mantém handle, renova heartbeat e recupera lock abandonado conservadoramente após 600 s sem renovação. No Windows, não renomear lock ativo aberto. JSON usa temporário no mesmo diretório, flush/fsync e substituição atômica com retentativa de violação de compartilhamento. strict_exists diferencia ausência e falha de acesso. A publicação do original usa SHA-256 em streaming e valida conteúdo copiado. A mudança de curso, Lixeira e restauração usam rename no mesmo volume e diário de operações; após interrupção, validar origem, destino e revisão, sem destruir casos ambíguos. A edição detecta revisão divergente; atualizar catálogo antes de editar de novo.

Cada sessão grava JSONL em UTC com sessionId, userId, ra, userName, role, computerName, eventType e campos de consulta quando aplicáveis. platform.node() é o computador do processo, não o servidor SMB. Em RDP, registra o host remoto. Falha de escrita pode impedir registro; logs não são invioláveis. CSV tem proteção contra fórmulas e exportação controlada.

## 8. Implantação e operação segura

Use a pasta App completa e preserve _internal. Configure raiz UNC fictícia `\\SERVIDOR-EXEMPLO\BibliotecaTCC\Library`. A TI cria atalhos para `\\SERVIDOR-EXEMPLO\BibliotecaTCC\App\BibliotecaTcc.exe`. Não distribuir apenas EXE, não criar conta padrão e não apontar a biblioteca para o ambiente de desenvolvimento.

| Área | Estudantes | Biblioteca / TI |
| --- | --- | --- |
| App | Leitura e execução | Escrita autorizada para implantação |
| TCCs | Leitura | Gerenciar |
| Entrada, Lixeira, diários, lotes e preparo | Sem acesso | Gerenciar |
| Contas e autoridade ADMIN | Leitura necessária; nunca alterar, excluir ou substituir | Gerenciar sob conta autorizada |
| Contas/students | Escrita necessária ao autocadastro | Gerenciar |
| Dados | Leitura necessária, áreas administrativas restritas | Gerenciar |
| Logs | Criação/acréscimo conforme ACL validada | Consulta e gestão |

A ACL de diretório pai precisa impedir substituição de arquivos administrativos. A mesma identidade Windows com leitura de documentos pode acessar bytes fora do programa. Alunos com escrita no arquivo de estudantes podem adulterá-lo; os logs podem ser alteráveis por quem tem escrita. Se a política institucional exigir proteção absoluta, a arquitetura precisa ser reavaliada. Não liberar acesso sem autorização. Consulte [implantação](../DEPLOY_FATEC.md), [manuais](../manuais/README.md) e [checklist](../homologacao/CHECKLIST_PRESENCIAL.md).

## 9. Desenvolvimento, build, backup e rollback

Use Windows x64, CPython 3.13.17, Git e dependências fixadas em requirements-build.txt. A máquina de consulta não precisa deles.

```powershell
python -m venv .venv-build
.\.venv-build\Scripts\python.exe -m pip install --require-hashes --only-binary=:all: -r requirements-build.txt
$env:TCC_LIBRARY_ROOT = "$env:TEMP\biblioteca-dev"
.\.venv-build\Scripts\python.exe -m src.main
Remove-Item Env:TCC_LIBRARY_ROOT
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv-build\Scripts\python.exe -m compileall -q src scripts tests
.\.venv-build\Scripts\python.exe -m pytest -q tests
Remove-Item Env:QT_QPA_PLATFORM
```

Nunca usar dados reais no desenvolvimento. Consulte [CONTRIBUTING](../../CONTRIBUTING.md) e [BUILD_FATEC](../BUILD_FATEC.md). Com árvore limpa, use scripts/build_fatec.ps1 e verify_candidate.ps1. Registre versão, commit, hashes ZIP/EXE/fonte, manifesto e avisos. CI não é implantação automática.

Antes de atualizar: encerrar todas as estações, resolver operações interrompidas, fazer backup da Library e configurações centrais (settings.json e instalacao.json) em armazenamento restrito, verificar hash e ensaiar restauração em destino novo. O EXE possui modo --maintenance backup, verify e restore, com sintaxe em [Implantação](../DEPLOY_FATEC.md). Reaplicar ACLs após restauração. Substituir App completo por um único build, preservando Data e Library. Não misturar versões. Rollback para 1.0.1 requer resolver diários de mudança de curso; a passagem de da9d8fd para a reserva não está comprovada. Usar cópia isolada antes de voltar.

## 10. Evidências e identidade da versão

| Item | Resultado reportado |
| --- | --- |
| Build de referência | 1.0.2-da9d8fd677df-20261130T181208383440Z |
| Commit | da9d8fd677df0baf27852224b3d9e6eb42d4c1bc |
| SHA-256 EXE | 7ada0c76a137ea1b028a4a0252d86cacfe8d1e581be0c08d6fe8aa41112003ce |
| SHA-256 ZIP | 13d9bf06469d245e11e9921a664db09d8667f539be172eb19e499d87efa584db |
| SHA-256 fonte | 7c4d9acd05068d34c967810a9612528965f658fe72812ff437eec0a992874e46 |
| Cadastro sem curso | 174/176 inicialmente, 2 testes desatualizados corrigidos e aprovados; 5 novos |
| da9d8fd | Self-test 6/6 e QA-smoke 16/16 |
| af1c387 anterior | 686/686 antes do ajuste textual de acessibilidade; 35/35 interface real, 50 testes configuração repetidos |
| 06fd5e6 anterior | 636/636; 19/19 smokes; amostra de 23 arquivos, originais intactos; 14 trabalhos aprovados sem campo incorreto segundo o gabarito |

Na amostra do parser, 18 acadêmicos (14 aprovados, 4 revisão), 3 não acadêmicos revisão, 2 inválidos recusados. Palavras-chave: 57/57 termos e 14/14 listas, com 38/38 casos sintéticos. Título 17/18 (uma referência não confirmada); curso 14/15. A amostra reutilizada não comprova generalização; nenhum DOCX acadêmico legível nela. Os demais dados por campo e limites estão nos [ajustes finais](../homologacao/AJUSTES_FINAIS_DOCX_PARSER_REVISAO.md). Não atribuir a suíte completa anterior à candidata final. Os resultados são relatados, não reexecutados para esta documentação. Conferir build instalado em Ajuda > Sobre e manter ficha de aceites na Fatec.

## 11. Continuidade e licenciamento

A instituição opera o aplicativo sem GitHub. A biblioteca mantém acervo, cursos, revisão e recuperação; TI mantém compartilhamento, ACL, backup e atualizações; futuros mantenedores assumem correções e evolução. Leia [CONTINUIDADE](../CONTINUIDADE.md) antes de modificar. Quando a licença e a auditoria permitirem, faça fork do endereço original, clone sua cópia, crie branch, escreva teste de regressão, abra PR e homologue pacote identificado antes da atualização institucional.

Não publicar histórico original com dados pessoais de terceiros. A árvore atual foi higienizada segundo a auditoria, mas o histórico tem quatro nomes e dois títulos reais, além de identificadores de máquina e e-mail autoral. Preserve cópia privada e faça publicação limpa somente após auditoria do novo snapshot. A licença do projeto ainda não foi definida; AGPL-3.0-or-later é proposta compatível com a rota AGPL do PyMuPDF/MuPDF, não licença já adotada. Confirmar titularidade no termo de estágio, autorização de marcas e avisos e fonte correspondente. Consulte [licenças](../LICENCAS_FATEC.md) e [relatório consolidado](../homologacao/MANUTENCAO_E_CONTINUIDADE.md).

## 12. Referências e próxima manutenção

- [README](../../README.md), [CONTRIBUTING](../../CONTRIBUTING.md), [handoff técnico](../homologacao/ETAPA_18_HANDOFF.md).
- [Implantação](../DEPLOY_FATEC.md), [Build](../BUILD_FATEC.md), [manual do usuário](../MANUAL_USUARIO.md), [runbook](../RUNBOOK_FATEC.md).
- [Manutenção e continuidade](../homologacao/MANUTENCAO_E_CONTINUIDADE.md), [validação anterior](../homologacao/VALIDACAO_FINAL_CANDIDATA.md), [ajustes finais](../homologacao/AJUSTES_FINAIS_DOCX_PARSER_REVISAO.md).
- [Template Fatec](https://github.com/RHU4N/template-Fatec), atribuição MIT em [LICENSE-template.txt](LICENSE-template.txt).
- [Qt for Python](https://doc.qt.io/qtforpython-6/), [PyMuPDF](https://pymupdf.readthedocs.io/), [PyInstaller](https://pyinstaller.org/), [Python](https://docs.python.org/3.13/).

A documentação deve acompanhar a versão efetivamente implantada. A operação corrente não exige a presença do autor.
