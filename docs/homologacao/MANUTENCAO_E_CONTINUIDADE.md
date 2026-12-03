# Manutenção e continuidade

Relatório consolidado de 30/11/2026. Substitui a preparação para publicação feita pelo Codex, cujo conteúdo útil foi incorporado.

**Atualização de 03/12/2026:** a cópia limpa no endereço original foi auditada e o autor informou ter consultado a Fatec, sem restrições à publicação. Por decisão do autor, foi incluída a [licença AGPL-3.0-or-later](../../LICENSE). O repositório novo tornou-se público em 03/12/2026; o histórico continua privado. Os pareceres abaixo registram a situação histórica da candidata; não são prova de aceite presencial nem de conformidade integral da distribuição do binário. Consulte [licenciamento](../LICENCAS_FATEC.md) para o estado atual.

## Parecer

| Pergunta | Resposta | Motivo |
| --- | --- | --- |
| Homologação presencial | **Apto** | Testes locais aprovados; falta a rede real da Fatec (técnico e infraestrutura) |
| Publicação do código | **Publicado** | Cópia limpa e auditada, sem o histórico, pública desde 03/12/2026 sob AGPL-3.0-or-later |
| Distribuição definitiva do executável | **A cargo da Fatec** | Licença adotada. Avisos e código-fonte correspondente de cada cópia distribuída, aceites e homologação devem ser registrados pela instituição |

## Candidata

| Item | Valor |
| --- | --- |
| Build | `1.0.2-da9d8fd677df-20261130T181208383440Z` |
| Commit | `da9d8fd677df0baf27852224b3d9e6eb42d4c1bc` |
| SHA-256 do ZIP | `13d9bf06469d245e11e9921a664db09d8667f539be172eb19e499d87efa584db` |
| SHA-256 do EXE | `7ada0c76a137ea1b028a4a0252d86cacfe8d1e581be0c08d6fe8aa41112003ce` |
| SHA-256 do código-fonte | `7c4d9acd05068d34c967810a9612528965f658fe72812ff437eec0a992874e46` |
| Mudança | O aluno não informa curso no cadastro. Contas antigas mantêm o valor gravado; cursos dos trabalhos não mudam |
| Dependências | As mesmas da anterior (`requirements-build.txt`, Python 3.13.17 x64) |
| Alternativa | `af1c387`: igual, mas pede curso no cadastro. EXE `6bca2fabc0e35735c13f2a99484c4ae2776eb353e1ad856ae08ea946d5eee6d1` |
| Reserva | `06fd5e6`, sem a escolha gráfica da pasta. EXE `e211e7ff2be9034a1bdfb22427ff738d40dc1cc4d0d4d04d462fb92db45590ee` |

Este relatório é posterior ao build. Commits depois de `da9d8fd` mudam apenas documentação.

## Testes

| Verificação | Resultado |
| --- | --- |
| Testes afetados pela mudança | 174 de 176; os 2 restantes exigiam o campo removido, foram atualizados e aprovados. 5 testes novos |
| Self-test do EXE `da9d8fd` | 6 de 6, na candidata e na cópia de entrega |
| QA-smoke do EXE `da9d8fd` | 16 de 16 nos plugins `offscreen` e `windows`, sem quedas |
| Suíte completa (candidata `af1c387`, sem repetição) | 686 de 686 antes do ajuste de acessibilidade |
| Mutação das proteções (antes da `af1c387`) | 11 de 11 detectadas |
| Interface real do Windows (EXE `af1c387`, sem repetição) | 35 de 35 na configuração inicial, que não mudou |

Não verificado: rede SMB com duas estações, ACLs da Fatec, antivírus, SmartScreen, captura física, leitor de tela e Excel institucional.

## Configuração inicial

Na primeira execução, uma conta Windows autorizada escolhe a pasta pela interface, testa o acesso e confirma. O endereço fica em `App\Data\settings.json` e vale para todas as estações. Comportamento por situação: [implantação, seção 3](../DEPLOY_FATEC.md#3-configurar-a-pasta-da-biblioteca).

- Só é nova a pasta cuja leitura completa comprove isso. Rede, permissão, legado e restos de biblioteca bloqueiam.
- `App\Data\instalacao.json` permite retomar uma interrupção e impede que uma biblioteca desaparecida vire instalação nova.
- A gravação ocorre sob lock entre estações; a segunda usa o endereço da primeira.
- O administrador pode mudar o endereço depois. Nada é movido, e a permissão Windows continua obrigatória.
- Corrigido: servidor fora do ar (erros 53 e 67) era lido como arquivo ausente.
- Corrigido: `settings.json` corrompido caía em `App\Library`. Agora bloqueia e preserva o arquivo.
- Corrigido: perder só a pasta `Contas` de um acervo em uso permitia criar outro primeiro administrador.

## Trabalho integrado do Codex

Aproveitados os cinco commits (`c015f98` a `16f9a6a`): README, contribuição por fork, backup e rollback, cópia institucional do fonte, licenças, índice de imagens, exemplo de configuração e docstring de `docx_preview.py` (sem mudança de lógica). Descartado: o relatório separado, unificado aqui, e os comandos presos ao commit antigo.

Por decisão do autor, relatórios e capturas de etapas antigas e os scripts de medição saíram do Git e ficam na cópia privada.

## Privacidade

| Classe | Situação |
| --- | --- |
| Credenciais, tokens e chaves | Nenhum encontrado na árvore, no histórico e nas conversas |
| Trabalhos acadêmicos, contas e logs reais | Nenhum. PDFs históricos são documentos do projeto |
| Nomes e títulos reais de terceiros | Removidos da árvore atual. No histórico: 4 nomes e 2 títulos, em 3 arquivos, e um exemplo em comentário |
| Identificadores da máquina do autor | Removidos da árvore atual. No histórico: capturas, relatórios e logs de build antigos |
| E-mail pessoal nos metadados de commits e tag | Permanece no histórico; depende do autor |
| Artefatos do Actions | 19 pacotes antigos com executável, até 10 a 12/12/2026. Dois de 58 logs não puderam ser lidos |
| Não confirmado | Capturas antigas foram vistas por amostragem e OCR |

## Publicação

Remover da árvore não remove do histórico, e as referências de PR do GitHub não podem ser reescritas pelo autor. Situação em 03/12/2026, por decisão do autor:

1. O repositório original foi renomeado para `RHU4N/TCCFatecPython-Historico` e continua privado, com todos os commits, branches, tags, PRs e artefatos do Actions.
2. O endereço original, `RHU4N/TCCFatecPython`, recebeu uma cópia nova, sem o histórico antigo: a árvore auditada, num commit com o e-mail `noreply` do GitHub do autor. O código é o do `da9d8fd`.
3. A cópia nova tornou-se pública em 03/12/2026. O autor informou não haver restrições institucionais após consulta à Fatec e decidiu adotar a AGPL-3.0-or-later ([situação](../LICENCAS_FATEC.md#rota-recomendada)). O histórico original deve permanecer privado.
4. A distribuição pública deve partir de um commit do repositório novo.

Auditoria da árvore publicada na cópia nova: nenhum nome ou título real de terceiros, nenhum identificador da máquina ou do usuário do autor, nenhum e-mail pessoal e nenhuma credencial. As 52 imagens passaram por OCR, e as telas com caminhos, computadores e usuários foram conferidas visualmente; só mostram dados fictícios. Os e-mails dos testes são exemplos de domínio público usados para testar recusa.

## Licenciamento

Licença adotada em 03/12/2026: AGPL-3.0-or-later. Registro da decisão e obrigações em [LICENCAS_FATEC.md](../LICENCAS_FATEC.md#rota-recomendada). Autoria: Rhuan Santana da Silva, em estágio supervisionado na Fatec Cotia.

## Continuidade

Fork, ambiente, testes e atualização: [CONTRIBUTING](../../CONTRIBUTING.md). Cópia do fonte sem GitHub: [BUILD_FATEC](../BUILD_FATEC.md#cópia-institucional-do-código-fonte). Materiais para os documentos institucionais: [docs/tecnica](../tecnica/README.md).
