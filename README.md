# Biblioteca de Trabalhos Acadêmicos da Fatec Cotia

Aplicativo Windows para organizar, pesquisar e consultar trabalhos acadêmicos da biblioteca. Desenvolvido por **Rhuan Santana da Silva** como projeto de estágio supervisionado na **Fatec Cotia**.

**Versão de referência:** 1.0.2, build `da9d8fd`. O autor informou em 02/12/2026 que a aplicação foi entregue à Fatec. O código desta árvore é o do commit `da9d8fd`. Os commits citados na documentação pertencem ao histórico de desenvolvimento, mantido em repositório privado. Este repositório é a referência de manutenção; a identificação da instalação real e os aceites devem permanecer nos registros institucionais. [Documentação técnica (PDF)](docs/tecnica/Documentacao_Tecnica.pdf) · [Guia técnico](docs/tecnica/GUIA_TECNICO.md) · [Manuais](docs/manuais/README.md).

**Sumário** · [Apresentação](#apresentação) · [Funcionalidades](#funcionalidades) · [Arquitetura](#arquitetura) · [Instalação](#instalação-centralizada) · [Desenvolvimento](#desenvolvimento) · [Validação](#validação) · [Continuidade](#continuidade-do-projeto) · [Documentação](#documentação)

## Apresentação

### Problema

Os trabalhos ficavam em arquivos soltos, sem pesquisa, sem controle de consulta e sem registro de acesso. A biblioteca precisava de uma solução que funcionasse na infraestrutura existente: computadores Windows e uma pasta compartilhada.

### Objetivos

- Centralizar a consulta nas estações da biblioteca, com pesquisa, filtros e visualizador.
- Reduzir a digitação com extração de metadados e revisão humana dos campos que exigem conferência.
- Preservar os originais cadastrados e permitir operação e manutenção independentes.

## Funcionalidades

| Para estudantes | Para a biblioteca |
| --- | --- |
| Primeiro acesso com RA, nome, e-mail de domínio autorizado e senha | Importação de arquivos, pastas e da pasta `Entrada`, em segundo plano |
| Pesquisa por texto, com filtros por curso, ano, orientador, tipo e palavras-chave | Extração automática de metadados de PDF e DOCX |
| Leitor protegido com marca-d'água e miniaturas | Central de Revisão com o motivo de cada dúvida |
| Recuperação de senha com código entregue no balcão | Cursos, usuários, domínios, arquivamento e Lixeira recuperável |
| Encerramento por inatividade | Integridade por SHA-256, histórico e inventário CSV |

Para manutenção técnica, há diagnóstico, migração do legado, backup verificado, restauração e verificação da distribuição portátil.

Capturas do sistema com dados sintéticos. Veja as demais telas no [índice de imagens](docs/tecnica/README.md#índice-de-capturas).

<a href="docs/homologacao/evidencias/validacao-final/10-pesquisa-e-filtros.png"><img src="docs/homologacao/evidencias/validacao-final/10-pesquisa-e-filtros.png" width="420" alt="Catálogo do estudante com pesquisa e filtros"></a>
<a href="docs/homologacao/evidencias/ajustes-finais/revisao-lista.png"><img src="docs/homologacao/evidencias/ajustes-finais/revisao-lista.png" width="420" alt="Central de Revisão com os campos a conferir"></a>

## Tecnologias

| Tecnologia | Uso |
| --- | --- |
| CPython 3.13.17 x64 e PySide6 | Aplicativo Windows, interface Qt e tarefas em segundo plano. |
| PyMuPDF/MuPDF | Extração estrutural e renderização de documentos. |
| python-docx e lxml | Leitura da estrutura e dos metadados de DOCX. |
| LibreOffice | Conversão opcional de DOCX em PDF derivado na estação de importação. |
| PyInstaller | Pacote portátil com o executável, o runtime Python e as bibliotecas necessárias. |
| pytest e GitHub Actions | Testes automatizados e verificação do pacote em Windows x64. |

O [lock de dependências](requirements-build.txt) registra as versões e os hashes.

## Arquitetura

O aplicativo executa na estação Windows que abre o atalho. **App** contém o programa portátil e a configuração de implantação. **Library** contém documentos originais, metadados, contas, diários e logs em arquivos, com JSON e JSONL para os dados estruturados.

O programa funciona sem internet ou GitHub. Em rede, precisa do compartilhamento SMB disponível. A arquitetura dispensa API, banco de dados dedicado e serviços em nuvem. Os logs registram o computador Windows que executou o processo.

```mermaid
flowchart LR
    E["Estação Windows<br/>Processo Python e PySide6"] -->|"Executa pelo caminho UNC"| A["App<br/>Executável, _internal e configuração"]
    E -->|"Lê e grava via SMB conforme as ACLs"| L["Library<br/>Documentos, metadados, contas e logs"]
    A -.->|"settings.json indica a raiz"| L
```

## Instalação centralizada

Uma única cópia do programa atende todas as estações. Elas **não precisam de Python, Word, LibreOffice ou internet**.

1. Solicite o ZIP homologado à TI ou ao responsável pela entrega. Confirme a autorização de distribuição e o SHA-256 na [ficha de entrega](docs/homologacao/FICHA_ENTREGA.md).
2. Copie a pasta `BibliotecaTcc` **inteira**, com `_internal`, para a pasta `App` do compartilhamento.
3. Com a conta Windows autorizada, abra o programa pelo caminho UNC. Na **Configuração inicial da biblioteca**, escolha a pasta, teste o acesso e confirme. Não é preciso editar arquivos. [Tela](docs/homologacao/evidencias/configuracao-inicial/02-teste-de-acesso-e-estrutura.png)
4. Crie o primeiro administrador e guarde a chave de recuperação, exibida uma única vez, fora da pasta do sistema.
5. Aplique as [permissões](#permissões-windows) antes de liberar o uso.
6. Em **Administração**, teste o acesso à Library, confira os domínios de e-mail e cadastre os cursos ativos para os trabalhos. O estudante não informa curso ao criar sua conta; pode consultar todos os trabalhos ativos. Em uma instalação legada, siga o procedimento de migração. A TI pode instalar o LibreOffice na estação de importação para gerar PDFs derivados de DOCX. [Implantação](docs/DEPLOY_FATEC.md).

```text
\\SERVIDOR-EXEMPLO\BibliotecaTCC\App\BibliotecaTcc.exe
\\SERVIDOR-EXEMPLO\BibliotecaTCC\App\_internal\...
\\SERVIDOR-EXEMPLO\BibliotecaTCC\App\Data\settings.json
\\SERVIDOR-EXEMPLO\BibliotecaTCC\Library\...
```

Os caminhos são fictícios. A TI deve ajustar servidor, compartilhamento, pastas e grupos Windows à sua rede. [Manual de implantação](docs/DEPLOY_FATEC.md).

### Atalhos nas estações

Crie em cada computador um atalho cujo **Destino** seja o caminho UNC do executável no servidor. O campo **Iniciar em** é indiferente. O primeiro início é mais lento, porque o Windows lê o programa pela rede.

### Configuração

O endereço escolhido na interface fica em `App\Data\settings.json` e vale para todas as estações. A TI também pode defini-lo antes da primeira abertura:

```json
{
  "library_root": "\\\\SERVIDOR-EXEMPLO\\BibliotecaTCC\\Library"
}
```

| Item | Ordem de prioridade |
| --- | --- |
| Endereço da biblioteca | `TCC_LIBRARY_ROOT` (ou `TCC_STORAGE_PATH`) > `App\Data\settings.json` > `App\Library`, se já contiver uma biblioteca |
| Preferências (cache do leitor, captura, inatividade) | `Library\Dados\app_settings.json` > `settings.json` antigo > padrão |

O administrador pode mudar o endereço em **Configurações**, sem mover os dados. Caminhos relativos partem da pasta `App`. Alterações exigem reiniciar o aplicativo. Um arquivo inacessível gera erro, e um valor inválido nunca desliga a proteção de captura.

### Permissões Windows

O programa usa as permissões da conta Windows que o executa e não altera ACLs. Use **contas Windows distintas** para alunos e administração.

| Local | Alunos | Administração |
| --- | --- | --- |
| `App\` | Ler e executar | Gravar só para atualizar |
| `Library\TCCs\` | Ler | Ler e gravar |
| `Library\Contas\` e arquivos administrativos | Ler, sem criar, trocar ou excluir | Ler e gravar |
| `Library\Contas\students\` | Ler e gravar (primeiro acesso) | Ler e gravar |
| `Library\Dados\` | Ler (sem acesso a `lotes` e `importacoes-preparo`) | Ler e gravar |
| `Library\Logs\` | Criar e acrescentar | Ler e gravar |
| `Library\Entrada\`, `Library\Lixeira\` | Sem acesso | Ler e gravar |

A matriz completa e os cuidados com `icacls` estão na [seção 4 do manual](docs/DEPLOY_FATEC.md#4-permissões-windows-acls--matriz-recomendada).

### Identificação das estações no histórico

O programa executa na memória da estação, mesmo aberto do servidor. Por isso, `computerName` e o nome do arquivo de log trazem o computador do usuário, e não o servidor. Cada sessão grava em arquivo próprio, com horário em UTC. Em Área de Trabalho Remota, o nome registrado é o do computador remoto, onde o processo executa.

## Desenvolvimento

A máquina de manutenção precisa de Windows x64, Git e CPython **3.13.17**. Clone o repositório ou, quando estiver público, use **Fork** e clone a URL da sua cópia, observando a AGPL-3.0-or-later e os avisos de terceiros. [Versão do Python](.python-version).

```powershell
git clone https://github.com/RHU4N/TCCFatecPython.git
Set-Location TCCFatecPython
python --version
python -m venv .venv-build
.\.venv-build\Scripts\python.exe -m pip install --require-hashes --only-binary=:all: -r requirements-build.txt
```

O arquivo `requirements.txt` inclui o mesmo lock versionado.

### Executar localmente

Use uma biblioteca descartável, fora do repositório. Nunca aponte o ambiente de desenvolvimento para a biblioteca real.

```powershell
$env:TCC_LIBRARY_ROOT = "$env:TEMP\biblioteca-dev"
.\.venv-build\Scripts\python.exe -m src.main
Remove-Item Env:TCC_LIBRARY_ROOT
```

### Testes

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv-build\Scripts\python.exe -m compileall -q src scripts tests
.\.venv-build\Scripts\python.exe -m pytest -q tests
Remove-Item Env:QT_QPA_PLATFORM
```

Os testes geram documentos e contas fictícios em pastas temporárias. O GitHub Actions repete a suíte e o build em cada PR.

### Compilar o executável

Exige árvore Git limpa. O script instala as dependências por hash, executa os testes, gera o pacote e o verifica.

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\build_fatec.ps1 -PythonExe .\.venv-build\Scripts\python.exe
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\verify_candidate.ps1 -Candidate 'dist\etapa18\BUILD-ID' -Repeats 6
```

Substitua `BUILD-ID` pelo identificador da candidata. A verificação pode ser usada com um pacote preservado e grava evidências de `--self-test` e `--qa-smoke` em uma nova subpasta. [Build e verificação offline](docs/BUILD_FATEC.md).

### Contribuir

O guia cobre o fluxo de branches, dados sintéticos, módulos críticos e critérios de revisão. [CONTRIBUTING.md](CONTRIBUTING.md).

## Estrutura do código

```text
src/            código do aplicativo
  models/       trabalhos e usuários
  services/    regras da aplicação e parser
  storage/     arquivos locais ou compartilhados
  ui/          telas e tarefas em segundo plano
scripts/        build, manutenção e medições
tests/          testes (somente dados sintéticos)
Data/           exemplo de configuração de implantação
docs/           implantação, manuais, build, licenças
.github/        verificação automática do PR
```

| Área | Onde começar |
| --- | --- |
| Inicialização e configuração inicial | [main.py](src/main.py), [library_setup.py](src/services/library_setup.py) e [setup_dialog.py](src/ui/setup_dialog.py). |
| Interface e catálogo | [janela principal](src/ui/main_window.py), [catálogo administrativo](src/ui/admin_catalog.py) e [tarefas da interface](src/ui/workers.py). |
| Pesquisa e filtros | [search_service.py](src/services/search_service.py) e [tcc_service.py](src/services/tcc_service.py). |
| Parser e palavras-chave | [metadata_extraction_service.py](src/services/metadata_extraction_service.py) e [regras por campo](src/services/metadata/fields.py). |
| Importação e Central de Revisão | [import_dialog.py](src/ui/import_dialog.py), [serviço de lote](src/services/batch_import_service.py), [diário](src/services/import_journal.py) e [motivos por campo](src/ui/admin_common.py). |
| Visualizador e conversão DOCX | [viewer_view.py](src/ui/viewer_view.py), [processo de leitura](src/services/document_runtime.py) e [docx_preview.py](src/services/docx_preview.py). |
| Autenticação, recuperação e usuários | [authentication.py](src/services/authentication.py), [recuperação estudantil](src/services/password_recovery.py), [recuperação administrativa](src/services/admin_recovery.py) e [user_repository.py](src/services/user_repository.py). |
| Logs, armazenamento e concorrência | [log_service.py](src/services/log_service.py), [raiz de dados](src/services/library_paths.py), [local_storage.py](src/storage/local_storage.py) e [locks e escritas](src/storage/shared_file.py). |
| Backup e build | [backup_library.py](scripts/backup_library.py), [build_fatec.ps1](scripts/build_fatec.ps1) e [especificação PyInstaller](scripts/BibliotecaTcc.spec). |

O [handoff técnico](docs/homologacao/ETAPA_18_HANDOFF.md) descreve a persistência, os fluxos e as decisões de implementação.

## Validação

A identificação da candidata atual (build, commit e hashes) e seus testes estão em [Manutenção e continuidade](docs/homologacao/MANUTENCAO_E_CONTINUIDADE.md#candidata). Cada linha indica de onde vem o resultado.

| Verificação | Evidência |
| --- | --- |
| Testes automatizados | Suíte completa com `compileall` e `pip check`, repetida no CI a cada PR. [Candidata atual](docs/homologacao/MANUTENCAO_E_CONTINUIDADE.md#testes). |
| Configuração inicial | 50 testes: pastas locais e UNC, instalações existentes, legadas, corrompidas e interrompidas, duas estações e permissões. [Testes](tests/test_configuracao_inicial.py). |
| Documentos reais | 23 arquivos na amostra local, com 36 verificações aprovadas e os originais intactos, na candidata `06fd5e6` (parser inalterado desde então). [Resultados](docs/homologacao/AJUSTES_FINAIS_DOCX_PARSER_REVISAO.md#3-parser). |
| Concorrência | 53 de 53 no roteiro de contas, administração, falhas e processos concorrentes. [Cenários](docs/homologacao/VALIDACAO_FINAL_CANDIDATA.md#6-testes-práticos). |
| Entrega presencial | Entrega informada pelo autor. Resultados de duas estações, ACLs, antivírus, SmartScreen, captura, leitor de tela, DPI e Excel não comprovados nesta revisão. [Checklist](docs/homologacao/CHECKLIST_PRESENCIAL.md). |

O CI da candidata está registrado no PR #7 do repositório histórico, que é privado. O [relatório de continuidade](docs/homologacao/MANUTENCAO_E_CONTINUIDADE.md) identifica a candidata atual, os testes e a situação da publicação.

## Continuidade do projeto

Quando o repositório estiver público, faça um fork, clone a sua cópia, abra uma branch e implemente a alteração, respeitando a licença. Execute os testes, gere uma nova candidata identificada por commit e hash, e homologue-a em biblioteca isolada. Com aceite da TI e da biblioteca, faça backup, substitua **App** e preserve **Library**.

A biblioteca opera sem conta no GitHub. Quem assumir a manutenção usa sua própria conta ou a cópia institucional do fonte. [Guia de contribuição](CONTRIBUTING.md) · [Entrega institucional do fonte](docs/BUILD_FATEC.md#cópia-institucional-do-código-fonte).

### Fluxo de execução

1. A configuração é procurada na pasta do executável, nunca no diretório de trabalho do atalho.
2. Sem endereço, a [configuração inicial](#instalação-centralizada) o define. Uma biblioteca inacessível gera erro; o programa não abre outra no lugar.
3. Após o login, o catálogo fica em memória. Ao abrir um documento, o registro é reconferido no disco.
4. Toda gravação usa lock entre estações e publica de forma atômica. Ao sair, o programa espera as gravações.

### Backup e restauração

Com todas as estações fechadas, use o próprio executável. O recibo JSON precisa ser novo e ficar fora da origem e do destino.

```powershell
$p = Start-Process .\BibliotecaTcc.exe -Wait -PassThru -ArgumentList '--maintenance backup "C:\Exemplo\Library" "C:\Exemplo\App\Data\settings.json" "D:\Backup-Novo" "C:\Exemplo\recibo.json"'
$p.ExitCode   # 0 e "ok": true no recibo indicam sucesso
```

`--maintenance verify` confere uma cópia e `--maintenance restore` restaura em pasta **nova**. As ACLs precisam ser reaplicadas. Consulte a [seção 8 do manual](docs/DEPLOY_FATEC.md#8-backup-e-recuperação).

### Atualização e rollback

1. Feche o programa em todas as estações e faça um backup verificado.
2. Substitua `BibliotecaTcc.exe`, `_internal`, `docs` e `LICENSES` pelos do mesmo pacote. Preserve `App\Data\settings.json`, `App\Data\instalacao.json` e a `Library`.
3. Confira **Ajuda > Sobre** e o checklist.
4. Para voltar, reinstale o pacote anterior guardado. Antes de voltar para 1.0.1, resolva **Operações interrompidas**, pois essa versão não conhece o diário de mudança de curso.

Os atalhos não mudam: atualizar a pasta `App` atualiza todas as estações.

## Documentação

| Público | Documento |
| --- | --- |
| Estudantes | [Manual do estudante (PDF)](docs/manuais/Manual_Estudante.pdf) · [texto](docs/manuais/ESTUDANTES.md) |
| Biblioteca | [Manual da biblioteca (PDF)](docs/manuais/Manual_Biblioteca.pdf) · [texto](docs/manuais/BIBLIOTECA.md) · [Manual do usuário](docs/MANUAL_USUARIO.md) |
| TI | [Manual da TI (PDF)](docs/manuais/Manual_TI.pdf) · [texto](docs/manuais/TI.md) · [Implantação](docs/DEPLOY_FATEC.md) · [Solução de problemas (PDF)](docs/manuais/Guia_Solucao_Problemas.pdf) · [texto](docs/manuais/SOLUCAO_DE_PROBLEMAS.md) |
| Homologação | [Runbook](docs/RUNBOOK_FATEC.md) · [Checklist presencial](docs/homologacao/CHECKLIST_PRESENCIAL.md) · [Ficha de entrega](docs/homologacao/FICHA_ENTREGA.md) |
| Manutenção | [Contribuir](CONTRIBUTING.md) · [Build](docs/BUILD_FATEC.md) · [Handoff técnico](docs/homologacao/ETAPA_18_HANDOFF.md) · [Manutenção e continuidade](docs/homologacao/MANUTENCAO_E_CONTINUIDADE.md) |
| Resultados | [Ajustes finais](docs/homologacao/AJUSTES_FINAIS_DOCX_PARSER_REVISAO.md) · [Validação da candidata](docs/homologacao/VALIDACAO_FINAL_CANDIDATA.md) |
| Documentação técnica | [Documentação técnica (PDF)](docs/tecnica/Documentacao_Tecnica.pdf) · [fontes LaTeX, capítulos e capturas](docs/tecnica/README.md) · [Guia técnico completo para manutenção](docs/tecnica/GUIA_TECNICO.md) · [Termo de continuidade](docs/CONTINUIDADE.md). |

## Limitações

- **A proteção não é DRM.** Quem lê `TCCs` pelo Windows pode copiar o arquivo. A captura de tela é reduzida, não impedida.
- **A segurança real são as ACLs.** Se alunos e equipe usarem a mesma conta Windows, não há isolamento.
- **Identidade local.** RA e e-mail têm o formato conferido, mas não comprovam vínculo com a Fatec. Não há integração com Microsoft ou SIGA.
- **Escrita dos alunos.** Quem grava em `Contas\students` pode adulterar contas de alunos, nunca obter ADMIN. Logs editáveis pelo Explorer não são prova inviolável.
- **Parser assistivo.** Não há OCR. Documentos digitalizados e casos ambíguos exigem conferência humana.
- **DOCX** sem PDF derivado é exibido sem imagens e com paginação simplificada. A fidelidade do derivado depende do LibreOffice da estação de importação, das fontes e do documento. `.doc` não é aceito.
- **Aceite em campo:** a entrega foi informada pelo autor, mas a ficha preenchida não foi disponibilizada nesta revisão. Consulte a TI para os resultados efetivos e não confunda os ensaios locais com homologação institucional.

## Licenciamento e autoria

Autoria de **Rhuan Santana da Silva** ([RHU4N](https://github.com/RHU4N)), em estágio supervisionado na Fatec Cotia. O projeto não é mantido oficialmente pela Fatec.

O código autoral deste repositório é disponibilizado sob a **GNU Affero General Public License, versão 3 ou posterior (AGPL-3.0-or-later)**. Consulte o texto integral em [LICENSE](LICENSE). A escolha foi confirmada pelo autor em 03/12/2026, que informou não haver restrição institucional à publicação após consulta à Fatec. As dependências, o template MIT e as marcas institucionais conservam seus próprios termos e direitos. A licença não abrange documentos do acervo, contas, dados pessoais ou marcas de terceiros, nem substitui as obrigações relativas ao código-fonte correspondente e aos avisos do executável distribuído. [Licenciamento e avisos](docs/LICENCAS_FATEC.md).
