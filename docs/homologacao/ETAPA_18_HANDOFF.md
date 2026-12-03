# Handoff técnico — Etapa 18

Informações para manutenção e para a futura documentação institucional, que será produzida separadamente. Os números da candidata atual ficam nos [ajustes finais](AJUSTES_FINAIS_DOCX_PARSER_REVISAO.md).

## Arquitetura final

- Aplicativo desktop Windows em Python 3.13 e PySide6, distribuído como pasta portátil (`BibliotecaTcc.exe` e `_internal`). Não há servidor, banco de dados, internet ou serviço pago.
- `App` (programa, somente leitura para alunos) e `Library` (dados, em SMB ou disco local) são pastas separadas. `App\Data\settings.json` aponta para a `Library`.
- Cada trabalho é uma pasta com `metadata.json` e o documento original, identificado por SHA-256. Contas, cursos, preferências, diários e logs são arquivos JSON ou JSONL.
- A interface executa disco e rede em `QThreadPool`. PDF e DOCX são abertos em processo auxiliar (MuPDF), reiniciado se falhar.

| Camada | Módulos principais | Responsabilidade |
| --- | --- | --- |
| Início | `src/main.py`, `library_setup.py`, `setup_dialog.py`, `src/version.py` | Composição dos serviços, modo `--maintenance`, identificação do build |
| Interface | `src/ui/main_window.py`, `admin_console.py`, `import_dialog.py`, `viewer_view.py`, `workers.py` | Telas, sessão, encerramento com operações em curso |
| Serviços | `tcc_service.py`, `batch_import_service.py`, `import_journal.py`, `metadata_extraction_service.py`, `integrity_service.py`, `log_service.py` | Regras de negócio, lotes, extração, integridade, histórico |
| Contas | `user_repository.py`, `authentication.py`, `password_recovery.py`, `admin_recovery.py`, `login_throttle.py` | Credenciais, papéis pela origem do arquivo, recuperação offline |
| Armazenamento | `storage/local_storage.py`, `shared_file.py`, `path_safety.py` | Publicação atômica, locks, Lixeira, diário, recusa de links |
| Manutenção | `scripts/backup_library.py`, `fatec_package.py`, `build_fatec.ps1`, `verify_candidate.ps1`, `rehearse_recovery.py` | Backup, build, verificação da candidata, ensaio de recuperação |

## Decisões que não são óbvias no código

- **Locks.** O arquivo `.lock` é criado com `O_EXCL` e mantido aberto. No Windows, o arquivo aberto não pode ser renomeado, então outra estação não toma um lock ativo mesmo com o prazo vencido. O prazo e o heartbeat tratam o caso de dono encerrado.
- **Movimentação.** Lixeira, restauração e mudança de curso usam rename no mesmo volume e diário em `Dados\operacoes`. Uma falha comum desfaz a mudança de curso. Uma queda deixa o diário para recuperação. Casos ambíguos exigem decisão humana e nada é apagado.
- **Ausente não é inacessível.** `strict_exists` só devolve falso para “não encontrado”. Erro de rede nunca reabre a criação do primeiro administrador.
- **Encerramento.** Na expiração, a janela some imediatamente e o login só reaparece quando as operações terminam. Uma chamada SMB presa adia o retorno até o Windows devolver erro.
- **Desmonte do Qt.** `close_application` apaga as janelas e o `QApplication` antes do fim do Python. Sem isso o PySide as apaga em ordem arbitrária e o processo pode cair ao fechar.
- **Listas de seleção.** `src/ui/combo.py`: digitar só sugere e o índice muda ao confirmar, então `currentData` e os sinais seguem o contrato de uma lista comum. A lista flutuante pertence ao `QCompleter` e não pode ser apagada pelo desmonte.
- **DOCX derivado.** `src/services/docx_preview.py` converte com o LibreOffice da estação, se houver; `preview_state` em `local_storage.py` só aceita derivado cujo SHA-256 e o do original conferem.
- **Motivos de revisão.** `field_notes` em `src/ui/admin_common.py` é a única fonte dos motivos por campo.
- **PDF recomposto.** Arquivo reparado pelo MuPDF vai para revisão, porque pode ter páginas em branco.
- **Configuração inicial.** `src/services/library_setup.py` decide entre abrir, configurar, recuperar ou bloquear. Só é nova a pasta cuja leitura completa comprove isso (`inspect_library`). `complete_setup` grava sob lock: registro `em_andamento`, estrutura, teste de escrita, `settings.json`, registro `configurada`. O registro `inicializada`, após o primeiro administrador, impede que uma biblioteca desaparecida vire instalação nova.
- **Servidor fora do ar.** Os erros 53 e 67 do Windows chegam ao Python como arquivo inexistente; `strict_exists` os trata como rede.
- **Segurança real.** A fronteira é a ACL do Windows. O papel na interface não protege arquivos que a identidade Windows consegue ler.

## Dependências e build

Versões e hashes em `requirements-build.txt` e runtime em `.python-version`. Dependências diretas em execução: PySide6, PyMuPDF, python-docx e lxml. Instruções no [guia de build](../BUILD_FATEC.md). Licenças e pendências em [LICENCAS_FATEC.md](../LICENCAS_FATEC.md).

## Operação

[Implantação](../DEPLOY_FATEC.md), [runbook](../RUNBOOK_FATEC.md), [manual do usuário](../MANUAL_USUARIO.md), [manuais por público](../manuais/README.md), [checklist presencial](CHECKLIST_PRESENCIAL.md) e [ficha de entrega](FICHA_ENTREGA.md).

Antes de um rollback para `1.0.1`, resolva **Operações interrompidas** na versão nova: a anterior não conhece o diário de mudança de curso.

## Referência de comportamento

Detalhes que antes ficavam no README.

### Persistência

Os metadados, cursos e logs antigos continuam legíveis. As contas antigas possuem o fluxo conservador descrito abaixo: ADMIN legado exige revisão explícita. Campos novos têm defaults; nenhum arquivo antigo deve ser apagado. O catálogo não usa `catalog.json`. A ferramenta de migração da estrutura de TCCs continua disponível para cópias explícitas, sem sobrescrever a origem.

Escritas JSON mantêm lock de filesystem, temporário no mesmo diretório, flush/fsync e substituição atômica (com retentativa curta contra violação de compartilhamento durante leituras concorrentes). Importações verificam SHA-256 em streaming, inclusive na cópia de destino; documento alterado durante a importação é recusado. Cadastro normal e sincronização compartilham o lock do catálogo. Locks ativos renovam sua validade; recuperação conservadora ocorre após dez minutos sem renovação.

Falhas de inicialização geram registro técnico local sanitizado em `%LOCALAPPDATA%\BibliotecaFatec\diagnostico` (3 × 256 KB, sem telemetria), com a opção **Copiar diagnóstico**.

### Acesso e sessão

1. Execute o aplicativo com a conta autorizada e escolha a pasta em **Configuração inicial da biblioteca** ([implantação](../DEPLOY_FATEC.md)).
2. Somente em **instalação nova** (sem `Contas/admins.json`, sem `Contas/installation.json`, sem contas de alunos e sem ADMIN legado aguardando migração) aparece **CONFIGURAÇÃO INICIAL** para criar o primeiro administrador solicitando **somente E-mail** (qualquer domínio sintaticamente válido) e **Senha**, seguida da exibição única da **Chave de recuperação administrativa** (24 caracteres, 120 bits, armazenada apenas em hash PBKDF2 em `Contas/admin_recovery.json`, devendo ser guardada fora da pasta do sistema). A verificação ocorre novamente sob lock para impedir bootstrap concorrente. Arquivo administrativo corrompido, ilegível, inacessível pela rede ou ausente em instalação existente **nunca** reabre a configuração inicial.
3. A administração abre após a configuração inicial. Cadastre os cursos em **Administração > Cursos** (ou durante a importação via **+ Criar curso**) e confira **Administração > Configurações** (chave de recuperação administrativa, domínios permitidos, preferências compartilhadas e **Testar acesso**).
4. Nas próximas execuções, a tela padrão é **Login do aluno**: RA ou e-mail institucional e senha local.
5. **Primeiro acesso?** permite ao aluno informar RA, nome completo (ao menos duas palavras), e-mail institucional, senha e confirmação (sem curso: todos consultam todos os trabalhos), sem aprovação da biblioteca e sem lista prévia de alunos. O perfil será sempre STUDENT ativo. RA/e-mail duplicados (na forma canônica) são recusados. O e-mail precisa ter um **domínio autorizado pelo ADMIN** (padrão `aluno.cps.sp.gov.br`, correspondência exata). Após o cadastro, a sessão abre automaticamente.
6. **Área administrativa** possui entrada separada (**E-mail**, **Senha**, **Entrar**, **Esqueci minha senha**, **Voltar ao login do aluno**; sem RA e sem autocadastro público) e exige conta `ADMIN`.
7. **Esqueci minha senha**: para alunos, exige código presencial gerado pela biblioteca (12 caracteres, 24 h, uso único) ou senha temporária; para administradores, funciona offline com qualquer e-mail `ADMIN` ativo + a **Chave de recuperação administrativa** global da instalação, rotacionando a chave em protocolo recuperável de três fases após o uso (e permitindo configuração/substituição autenticada em **Configurações**). Não há envio automático por e-mail/SMTP. Usuários autenticados usam **Alterar minha senha** no cabeçalho.
8. A sessão vale para toda a navegação (sem novo login). **Sair** fecha documentos e janelas administrativas e volta ao login; fechar o aplicativo registra `APP_CLOSED` (exceto quedas abruptas de energia/sistema). Após o tempo de inatividade configurado (padrão 20 min; 0 desativa), um aviso aparece 1 min antes e, sem resposta, o documento é ocultado e um novo login é exigido.
9. Após 5 falhas consecutivas para o mesmo RA/e-mail no mesmo computador, o login aguarda 30 s; novas falhas dobram a espera até 5 min. A contagem é por processo/estação (não é compartilhada entre PCs), separada para aluno, Área administrativa e recuperação, zera após sucesso e nunca bloqueia a conta permanentemente. As mensagens não revelam se o RA/e-mail existe.

Senhas locais usam **PBKDF2-HMAC-SHA256, salt aleatório individual e 310.000 iterações**. **Crie uma senha própria para a biblioteca**: novas senhas exigem ao menos 8 caracteres, pelo menos uma letra e um número (caracteres especiais e senhas longas são permitidos); senhas antigas continuam válidas. Não forneça senha Microsoft, SIGA ou CPS.

### Contas separadas e legado

`Contas/admins.json` é a única autoridade para ADMIN. O repositório atribui o perfil pela origem do registro; ignora `role=ADMIN` e `account_store=admin` no JSON de estudantes. Identidades administrativas têm prioridade e não podem ser sobrescritas por IDs, RAs ou e-mails inseridos no arquivo de alunos. Um arquivo administrativo inválido não reabre o bootstrap.

**Proteger apenas o atributo “Somente leitura” não basta.** A ACL deve proteger o arquivo ADMIN e a pasta `Contas/` que o contém, inclusive contra substituição/exclusão. Não conceda escrita ampla em `Contas/` esperando que a senha da aplicação proteja `admins.json`. O programa não altera ACLs nem eleva privilégios.

O ADMIN local pode gerenciar alunos usando a UI e as permissões de `Contas/students/`. Criar, editar, promover, desativar ou redefinir senha de administradores, bem como gerar/cancelar códigos de recuperação em `Contas/recovery.json`, exige uma conta Windows com escrita no armazenamento administrativo. O último ADMIN ativo continua protegido nos fluxos da aplicação.

Não selecione automaticamente todos os registros marcados ADMIN no legado: esse campo era gravável por alunos. A seleção representa a aprovação humana da origem administrativa. Se o arquivo mudar após a revisão, a migração é recusada. ADMINs não aprovados ficam no legado, sem privilégio no sistema novo. Hashes/salts PBKDF2 são preservados; não há sobrescrita de contas já presentes no destino nem remoção de `users.json`. Colisões após normalização ou contas incompatíveis exigem revisão.

Enquanto não houver arquivo novo de estudantes, STUDENTs legados com formato válido continuam legíveis; na primeira gravação de alunos, são copiados ao armazenamento novo, sem alterar o legado. Depois disso, o arquivo novo é a fonte dos alunos. Havendo ADMIN legado e nenhum ADMIN protegido, a tela orienta concluir a migração em vez de confiar no perfil antigo. Os computadores clientes continuam usando apenas o pacote EXE.

Os comandos da migração revisada estão na [seção 6 da implantação](../DEPLOY_FATEC.md#6-primeira-configuração-e-criação-autorizada-do-primeiro-admin).

### Identidade local

RA usa uma única função (`src/services/identity.py`): `123456789`, `123.456.789` e ` 123-456-789 ` tornam-se `123456789`. Zeros à esquerda são preservados; letras, barras, caracteres arbitrários e dígitos Unicode semelhantes são recusados. O limite padrão conservador é 1 a 20 dígitos para preservar cadastros curtos da POC; `ra_min_length` e `ra_max_length` no repositório permitem ajustar a política sem inventar um tamanho institucional oficial. Administradores podem usar identificador ASCII apropriado.

E-mails são normalizados com trim e casefold, sem aceitar espaços internos. Cadastro, login, duplicidade, busca de usuários e novas sessões usam os valores canônicos. Filtros do histórico reconhecem RA formatado sem regravar logs antigos. **Validar formato não comprova que o RA existe oficialmente na Fatec.**

### Catálogo e administração

- **Acervo** oferece atualização a partir do disco, inventário CSV e consulta de lotes interrompidos. O ADMIN pode retomar as origens verificadas ou encerrar o lote, mantendo o que já foi cadastrado.
- A Central de Revisão oferece o filtro **Situação** para localizar documentos possivelmente não acadêmicos, sem texto pesquisável ou com metadados a conferir.

Nomes, títulos, resumos, mensagens de erro e dicas de contexto derivados de dados são exibidos literalmente. O Qt não interpreta HTML desses valores nem carrega imagens locais/UNC embutidas em nomes ou documentos.

A interface usa paleta própria, fonte do Windows, filtros de seleção com seta e pesquisa por título, autor, curso, assunto, orientador, ano, resumo e tipo. Os filtros combinam entre si, incluem Todos e ordenam anos do mais recente para o mais antigo. Há 30 cards por lote; **Carregar mais** amplia os resultados. Em janelas baixas, **Mostrar filtros** abre o painel recolhível; formulários longos possuem rolagem.

A administração contém **Acervo, Integridade, Usuários, Histórico, Configurações, Lixeira e Cursos**. Todas as tabelas têm pesquisa com debounce, filtros recolhíveis, ordenação por coluna, paginação (25/50/100), contagem e estado vazio; ações sempre usam o ID estável do registro selecionado:

- **Adicionar documentos (importação em lote não bloqueante)**: motor único (`src/services/batch_import_service.py` / `src/ui/import_dialog.py`) para importar um ou vários PDF/DOCX, pastas (com ou sem subpastas) e arrastar/soltar. **O curso é o único metadado obrigatório** informado pelo operador: ele precisa estar cadastrado e ativo, **prevalece** sempre sobre o texto lido do documento (que vira apenas aviso de divergência) e fica protegido como edição manual contra reprocessamentos. O lote exibe total, processados, pendentes, contadores por situação, percentual, tempo decorrido e estimativa, permite **Continuar em segundo plano** mantendo outras áreas e a revisão desbloqueadas, impede dois lotes simultâneos na mesma sessão e interrompe novas gravações com segurança em cancelamento ou expiração de sessão. O catálogo é lido **uma única vez por lote**, com índice incremental antes de cada gravação. Duplicidades por SHA-256 são verificadas contra acervo, arquivados, Lixeira e o próprio lote.
- **Sincronizar Entrada**: utiliza o mesmo motor de lote assíncrono para documentos depositados em `Entrada/`, inclusive em subpastas históricas sem padrão. O nome da pasta é apenas sugestão de curso; pastas sem curso definido permanecem na `Entrada`. A cópia operacional na `Entrada` só é removida se a opção estiver marcada e após conferência de `metadata.json`, SHA-256 da cópia gravada e identidade da origem; duplicados, formatos não suportados e falhas ficam preservados em `Entrada`.
- **Cursos**: adicionar, editar/renomear (o nome antigo vira apelido; nenhum documento ou pasta é movido), apelidos definidos pela biblioteca, ativar/desativar (curso inativo some da importação, sem ocultar trabalhos), consultar vínculos e remover somente sem vínculos. `Dados/courses.json` antigo (lista) continua legível e ganha cópia `courses.v1.backup.json` na primeira alteração.
- **Central de revisão e aprovação contínua**: fila persistente (`status == "REVISAO"`) com contador na aba/menu lateral (`Acervo (N rev.)`), notificações agrupadas não bloqueantes durante importações, formulário que destaca somente os campos com dúvida, com o motivo específico e evidências de extração (página e trecho), botão **Abrir documento** para consultar no viewer sem fechar a fila nem perder edições, **Aprovar** / **Corrigir e aprovar**, **Salvar p/ depois**, **Reprocessar…** (prévia protegendo campos manuais), **Arquivar** e **Enviar p/ Lixeira**. Trabalhos em revisão permanecem ocultos aos alunos até serem aprovados.
- **Editar**: usa a lista de cursos cadastrados (sem criar curso por digitação) e permite corrigir metadados e confirmar revisão humana. Campos confirmados são preservados em reanálises, inclusive ausências opcionais aceitas pelo administrador.
- **Arquivar**: preserva documento e metadados e oculta o trabalho para STUDENT. **Restaurar** retorna à situação anterior quando os metadados permitem; caso contrário, exige revisão.
- **Lixeira recuperável** (substitui a antiga exclusão permanente, removida na Etapa 02): exige ADMIN e motivo opcional. Sob lock, verifica referência relativa, pasta, ID, revisão do `metadata.json`, SHA-256 do documento e ausência de links/junctions; grava intenção prévia no diário (`Dados/operacoes/`), **renomeia** a pasta inteira para `Lixeira/<UUID>` no mesmo volume e grava `deletion_info.json`. Se `TCCs/` e `Lixeira/` estiverem em volumes diferentes, a operação é recusada sem alterar nada. Ao abrir a aba **Lixeira**, operações interrompidas seguras são concluídas ou descartadas automaticamente e casos ambíguos ficam em **Operações interrompidas** para verificação manual. Itens sem `deletion_info.json` permanecem listados com diagnóstico, podem ser restaurados e possuem **Reconstruir registro** (apenas com dados comprovados); arquivos ilegíveis viram `deletion_info.ilegivel.json` sem serem apagados. Conflitos de restauração (ID, SHA-256 ou destino ocupado) mostram **Localizar no Acervo**. Inclui ainda **Relatório de itens antigos** em CSV para avaliação manual. **O aplicativo nunca apaga documentos e não oferece "esvaziar Lixeira"**: a remoção física é tarefa manual, fora do programa, do responsável autorizado.
- Edição, arquivamento, restauração e envio à Lixeira verificam a revisão carregada de `metadata.json`. Se outro PC alterou o cadastro, a operação é recusada e pede atualizar o catálogo, evitando sobrescrita silenciosa.
- **Integridade ampliada**: verificação estritamente não destrutiva de acervo, arquivados, Lixeira (sem registro, registro ilegível, metadata inválido, documento ausente, SHA-256 divergente, duplicidade acervo × Lixeira), operações interrompidas, links/junctions, cursos não cadastrados e conferência opcional sob demanda do SHA-256 de todos os documentos (apenas compara, nunca recalcula/substitui o hash cadastrado).
- **Usuários**: pesquisar, filtrar, editar, ativar/desativar, gerar/cancelar código de recuperação, definir senha temporária e abrir histórico do usuário. O último ADMIN ativo é preservado. Estudantes criados ou com e-mail alterado pelo ADMIN seguem a mesma política de domínio.
- **Configurações**: separa o endereço da `LibraryRoot` (implantação em `App/Data/settings.json`), as preferências compartilhadas (`Dados/app_settings.json`), a lista de **domínios de e-mail permitidos** e o diagnóstico.

**Atualizar catálogo** é somente leitura: não cria lock nem arquivo e funciona com permissão apenas de leitura em `TCCs/`. Se a leitura for interrompida (rede/permissão), o catálogo anterior é mantido com aviso de que pode estar desatualizado. Antes de abrir o viewer, o registro é relido do disco (documento movido, arquivado ou enviado à Lixeira não é aberto).

STUDENT consulta somente documentos `ATIVO`; `REVISAO` e `ARQUIVADO` aparecem apenas para administradores.

### Parser e formatos

A extração (`src/services/metadata/`) utiliza **leitura adaptativa de 4 até 16 páginas** (blocos de 4 páginas, com limite de tempo de 4 segundos por documento), classificando a estrutura acadêmica (capa, folha de rosto, aprovação, ficha catalográfica, artigo, resumo, sumário e corpo). O sumário é ignorado e a leitura é interrompida assim que resumo e palavras-chave ou a introdução/referências são localizados (documentos não acadêmicos param nas 4 páginas iniciais).

Os thresholds conservadores são **0,85** por campo; candidatos rejeitados, conflitantes ou de documentos sem estrutura acadêmica reconhecida ficam vazios (ou como sugestão) e exigem revisão humana. Nome do arquivo é apenas sugestão de baixa confiança. As evidências ficam registradas em `evidencias_metadados`, mantendo compatibilidade com registros antigos. Documentos digitalizados sem camada textual precisam de cadastro/revisão manual; **não há OCR automático**.

Os resultados medidos estão nos [ajustes finais](AJUSTES_FINAIS_DOCX_PARSER_REVISAO.md) e na [validação da candidata](VALIDACAO_FINAL_CANDIDATA.md). A amostra é pequena. **O parser é assistivo e não garante extração perfeita.**

**PDF** usa consulta rasterizada. Para **DOCX**, o parser lê estilos, alinhamento e quebras de página com `python-docx`. No visualizador, o MuPDF renderiza o derivado válido ou usa a apresentação simplificada disponível na aplicação. O DOCX original é preservado e identificado por SHA-256.

Com LibreOffice instalado na estação que importa, o DOCX ganha um PDF derivado para consulta (ver [implantação](../DEPLOY_FATEC.md), seção 7.1). Sem ele, a apresentação DOCX no viewer **não reproduz fielmente o layout do Word**: imagens, objetos incorporados, cabeçalhos/rodapés, campos e recursos avançados não são exibidos; tabelas e paginação podem mudar. Links e conteúdo externo não são executados. Para preservar a aparência, prefira importar PDF. O PDF derivado fica na pasta do registro e é usado somente se o SHA-256 dele e o do original conferirem.

`.doc` legado é detectado, registrado e recusado com: “Formato .doc legado ainda não suportado. Converta para PDF ou DOCX.” Os handlers de formato permitem extensão futura.

### Leitor protegido

O leitor mantém marca-d'água com RA e horário, exclusão de captura Win32 quando disponível (`WDA_EXCLUDEFROMCAPTURE` com fallback `WDA_MONITOR`), shield ao perder foco, bloqueios de copiar/salvar/imprimir/menu de contexto, miniaturas lazy, página direta, ajuste de página/largura e logs de abertura/fechamento com duração.

| Ação | Atalho |
|---|---|
| Aumentar zoom | `Ctrl++`, `Ctrl+=` ou `Ctrl+roda do mouse` |
| Diminuir zoom | `Ctrl+-` ou `Ctrl+roda do mouse` |
| Zoom 100% | `Ctrl+0` |
| Anterior / próxima | `PageUp` / `PageDown`, setas |
| Primeira / última | `Home` / `End` |
| Encerrar consulta | `Esc` |

Com foco no campo de página, setas esquerda/direita, `Home` e `End` editam o número e `Enter` navega para a página. Em janelas estreitas, as miniaturas são recolhidas para priorizar a leitura. O cache mantém no máximo o número configurado de páginas (padrão 3) e 7 miniaturas. A renderização ocorre em processo auxiliar serial (`ProcessPoolExecutor`) com recuperação automática controlada em caso de falha nativa do MuPDF. O documento é lido da rede uma vez por consulta e mantido na memória do processo auxiliar.

### Histórico

O JSONL técnico continua com UTC, `eventType` original, `sessionId`, `userId`, RA, nome, role, `computerName`, `tccId`, título, detalhes e duração. A tela mostra **Data/Hora local, Usuário, Ação, Categoria, Documento, Computador e Duração**, com nomes em português. Há filtros por categoria, ação, computador, período local (seletor de data) e pesquisa textual; duplo clique ou **Detalhes técnicos** mostra o registro original. **Exportar CSV** executa em segundo plano preservando nomes técnicos e UTC.

O painel carrega janelas de até **200.000 eventos** por vez com paginação por cursor (**Ver eventos anteriores** sem repetir nem omitir registros com timestamps idênticos), além do botão **Todo histórico** (desde 2000). A ação **Exportar CSV — todos os resultados do filtro** relê o período em streaming (`iter_period`) e exporta integralmente todos os eventos que atendem aos filtros ativos, mesmo além do limite em tela. Linhas parciais/inválidas são ignoradas sem alterar os arquivos originais.

## Pendências e responsáveis

| Pendência | Responsável |
| --- | --- |
| Licença da aplicação, regime AGPL do MuPDF e avisos da cadeia nativa | Titulares do código e Fatec |
| Aceite da leitura direta, do autocadastro e dos limites de captura | Biblioteca |
| ACLs efetivas, duas estações em SMB, antivírus e SmartScreen | TI |
| Avaliação do CPython 3.13.18 (correções publicadas só em fonte) | TI e manutenção |
| Leitor de tela, DPI físico e Excel institucional | Biblioteca e TI |
| Documentação institucional em PDF e diagramas | Atividade separada |
