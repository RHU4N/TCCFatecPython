# Como contribuir

Guia para quem assume a manutenção do projeto. Comece pelo [README](README.md) e pelo [handoff técnico](docs/homologacao/ETAPA_18_HANDOFF.md).

## Regras que não mudam

1. **Somente dados sintéticos.** Nunca coloque no Git documentos, nomes, RAs, e-mails, contas, logs, caminhos ou capturas reais. Vale também para testes, comentários, mensagens de commit e PRs.
2. **Nunca use a biblioteca real** em desenvolvimento ou testes. Trabalhe em uma pasta temporária.
3. **Documentos originais são intocáveis.** O programa não apaga nem reescreve um PDF ou DOCX.
4. **Compatibilidade de dados.** Uma versão nova precisa ler tudo o que a anterior gravou.
5. **Sem infraestrutura nova** sem decisão da Fatec: nada de banco de dados, servidor, internet, serviço pago ou conta externa.

## 1. Preparar o ambiente

Use Windows x64, Git e CPython 3.13.17. Selecione **Fork** no GitHub e escolha sua própria conta. O código é AGPL-3.0-or-later: mantenha a licença, a atribuição e os avisos. Substitua `SEU-USUARIO` pelo login do mantenedor. Para trabalhar sem internet, use a cópia institucional do fonte. [.python-version](.python-version) · [Repositório](https://github.com/RHU4N/TCCFatecPython) · [Cópia institucional](docs/BUILD_FATEC.md#cópia-institucional-do-código-fonte).

```powershell
git clone https://github.com/SEU-USUARIO/TCCFatecPython.git
Set-Location TCCFatecPython
python --version
python -m venv .venv-build
.\.venv-build\Scripts\python.exe -m pip install --require-hashes --only-binary=:all: -r requirements-build.txt
```

Execute com uma biblioteca descartável e cadastre contas e cursos fictícios. Use documentos gerados para teste. Revise também capturas e artefatos antes de anexá-los a um PR.

```powershell
$env:TCC_LIBRARY_ROOT = "$env:TEMP\biblioteca-dev"
.\.venv-build\Scripts\python.exe -m src.main
Remove-Item Env:TCC_LIBRARY_ROOT
```

## 2. Executar os testes

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv-build\Scripts\python.exe -m compileall -q src scripts tests
.\.venv-build\Scripts\python.exe -m pytest -q tests\test_palavras_chave.py
.\.venv-build\Scripts\python.exe -m pytest -q tests
Remove-Item Env:QT_QPA_PLATFORM
```

Não rode a suíte enquanto um build reinstala dependências no mesmo ambiente. Documentos para testes são criados por [tests/synthetic_docs.py](tests/synthetic_docs.py).

Para avaliar o parser com uma amostra real autorizada, use `python -m scripts.evaluate_metadata_extraction --help`. O gabarito e os relatórios detalhados ficam em `avaliacao_local/`, que o Git ignora.

## 3. Criar uma branch

Parta da branch ou da tag que corresponde à versão a manter. O exemplo usa a branch principal do seu fork.

```powershell
git switch main
git pull --ff-only
git switch -c correcao/descricao-curta
```

Não trabalhe direto na `main`. Não reescreva o histórico publicado nem use force push.

## 4. Implementar a correção

1. Reproduza o defeito em biblioteca isolada e registre um teste direcionado quando a suíte ainda não cobrir o caso. Para melhorias, descreva o resultado esperado e a compatibilidade antes de alterar.
2. Faça a menor mudança que o corrija.
3. Leia a docstring do módulo antes: ela registra invariantes e o motivo das proteções.
4. Escreva comentários em português, sobre o porquê. Não descreva o que a linha já diz.
5. Mantenha disco e rede fora da thread da interface (`OperationWorker` e `connect_worker`).
6. Atualize o manual quando o comportamento visível mudar.

### Módulos que exigem testes específicos

Não altere estes módulos sem executar, e quando necessário ampliar, os testes indicados.

| Módulo | Risco | Testes |
| --- | --- | --- |
| `src/storage/shared_file.py` | Perda de dados entre estações | `test_shared_file_lock`, `test_etapa13_confiabilidade`, `test_etapa18_delivery` |
| `src/storage/local_storage.py` | Registro pela metade, duplicado ou perdido | `test_local_storage`, `test_etapa13_acervo_concorrente`, `test_archive_delete`, `test_etapas0506_import_trash`, `test_etapa18_delivery` |
| `src/storage/path_safety.py` | Saída da pasta controlada | `test_filesystem_hardening`, `test_etapa02_catalog_runtime` |
| `src/services/user_repository.py`, `authentication.py`, `login_throttle.py` | Acesso administrativo indevido ou contas perdidas | `test_authentication`, `test_real_auth`, `test_account_hardening`, `test_etapa02_auth`, `test_etapas0304_services` |
| `src/services/admin_recovery.py`, `password_recovery.py` | Código reutilizado ou biblioteca sem administrador | `test_etapa12_admin_acaba`, `test_etapa13_confiabilidade`, `test_etapas0304_services` |
| `src/services/settings_service.py`, `library_paths.py`, `library_setup.py`, `src/ui/setup_dialog.py` | Abrir a biblioteca errada ou criar outro primeiro administrador | `test_configuracao_inicial`, `test_server_execution`, `test_library_root`, `test_etapa02_settings_session`, `test_etapa13_infra_acl` |
| `src/services/log_service.py` | Histórico incompleto ou atribuído à estação errada | `test_settings_and_logs`, `test_server_execution`, `test_etapa13_historico` |
| `src/services/batch_import_service.py`, `import_journal.py`, `entry_sync_service.py` | Duplicidade e lotes que não retomam | `test_batch_import`, `test_entry_sync`, `test_etapa15_importacao_revisao`, `test_etapa16_resilience` |
| `src/services/metadata/`, `metadata_extraction_service.py` | Dados errados aceitos sem conferência | `test_metadata_extraction`, `test_parser_hardening`, `test_conservative_metadata`, `test_etapas0506_parser`, `test_validacao_final_parser`, `test_palavras_chave` |
| `src/ui/admin_common.py`, `admin_catalog.py` | Revisão sem motivo ou edição sobrescrita | `test_revisao_motivos`, `test_etapa15_importacao_revisao`, `test_etapas0506_ui` |
| `src/services/document_runtime.py`, `document_handlers.py`, `docx_preview.py` | Travamento com documento malformado | `test_documents`, `test_docx_preview`, `test_viewer_infra`, `test_etapa02_catalog_runtime` |
| `src/ui/viewer_view.py`, `capture_protection.py` | Consulta desprotegida ou queda ao fechar | `test_viewer`, `test_viewer_focus`, `test_viewer_infra`, `test_etapa02_settings_session` |
| `src/main.py`, `src/ui/main_window.py`, `workers.py` | Queda no encerramento ou sessão anterior visível | `test_etapa02_settings_session`, `test_deployment_and_ui`, `test_validacao_final_ui`, `test_etapa18_delivery` |
| `scripts/backup_library.py` | Backup inválido | `test_etapa16_resilience`, `test_docx_preview` e `scripts/rehearse_recovery.py` |
| `scripts/fatec_package.py`, `BibliotecaTcc.spec`, `build_fatec.ps1` | Pacote que não abre | Build completo e `scripts/verify_candidate.ps1` |

Em `src/main.py`, o bloco inicial com `freeze_support()` e `--maintenance` precisa continuar **antes** das importações do Qt.

## 5. Preservar a compatibilidade

- Campo novo em `metadata.json`, contas ou configurações precisa de valor padrão. Não renomeie nem remova campos.
- Não mude o número de iterações do PBKDF2 sem guardar o valor por conta: as senhas atuais deixariam de valer.
- Não mude `safe_course_folder_name` nem os nomes das pastas de `Library`.
- Mantenha os nomes técnicos dos eventos do histórico. Só a apresentação pode mudar.
- Uma regra nova do parser precisa de mensagem em `_RULE_TEXT` (`src/ui/admin_common.py`).
- Decisão humana prevalece: campos em `campos_editados_manual` nunca são sobrescritos pela extração.
- Teste abrir, com a versão nova, uma biblioteca sintética gravada pela anterior. Registre se a anterior ainda abre depois disso (rollback).

## 6. Abrir um Pull Request

1. Faça commits pequenos, com mensagem que identifique o módulo e a mudança. Use uma descrição como `fix(parser): preserva termos compostos`.
2. Rode `git diff --check` e revise o diff em busca de dados reais, caminhos da sua máquina e arquivos gerados. Abra o PR a partir da branch do fork e selecione a base correspondente.
3. Descreva o problema, a causa, a solução, os testes e o que não foi testado.
4. Aguarde o GitHub Actions: a suíte e o build precisam passar.
5. Outra pessoa revisa. O merge é decisão do responsável pelo projeto.

## 7. Gerar a distribuição

1. Atualize `VERSION` em [src/version.py](src/version.py) quando for uma versão nova.
2. Com a árvore Git limpa, siga [BUILD_FATEC.md](docs/BUILD_FATEC.md).
3. Verifique com `scripts/verify_candidate.ps1` e ensaie com `scripts/rehearse_recovery.py`.
4. Registre versão, commit e SHA-256 do ZIP e do EXE. Cada build tem identidade própria: homologue um único ZIP.
5. Confira as [pendências de licença](docs/LICENCAS_FATEC.md) antes de distribuir.

Dependências novas exigem justificativa, versão fixa com hash em `requirements-build.txt` e revisão de licença.

## 8. Atualizar o sistema instalado

1. Combine uma janela de manutenção, feche as estações e resolva operações interrompidas. Use `--maintenance backup` para copiar **Library** e `App\Data\settings.json` para um destino restrito, fora da Library. Use `--maintenance verify` e ensaie `--maintenance restore` em uma pasta nova. [Backup e recuperação](docs/DEPLOY_FATEC.md#8-backup-e-recuperação).
2. Após o aceite, instale o pacote **App** completo, preserve `App\Data` (`settings.json` e `instalacao.json`) e mantenha **Library** separada. Confirme o hash, teste o atalho UNC e verifique os fluxos do checklist. Guarde a versão anterior e registre o backup compatível. [Atualização](docs/DEPLOY_FATEC.md#7-atualizações-futuras-do-programa).
3. Se o piloto falhar, pare as estações. Se a versão anterior lê os dados atuais, restaure o **App** anterior e sua configuração. Para voltar à 1.0.1, resolva os diários da versão nova primeiro. Se houve alteração incompatível, restaure o backup em uma pasta separada e avalie com a TI as operações posteriores ao backup antes de trocar **Library**.

Guarde o ZIP aprovado, o código-fonte e as wheels em local institucional autorizado. A instalação, a restauração e a manutenção offline usam essa cópia.

## 9. Evitar regressões

- Todo defeito corrigido ganha um teste.
- Não relaxe um teste para fazê-lo passar sem entender por que falhou.
- Em concorrência, teste dois processos. Threads no mesmo processo não provam o lock entre estações.
- Em interface, confira 1366×768 e 1024×768 com escala de 150%.
- Em documentos, teste arquivo vazio, truncado, protegido por senha e sem texto.
- Simulação local não comprova SMB real, ACLs, antivírus ou captura física. Diga isso no relatório.
