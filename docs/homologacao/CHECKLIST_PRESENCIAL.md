# Checklist único de homologação presencial

**Estado atual: pendente de homologação.** Use duas estações Windows independentes, duas identidades Windows e uma raiz de homologação isolada e autorizada. Leve uma única candidata e compare o SHA-256 antes de copiar. Anote o resultado e o responsável em cada linha. Registre o parecer na [ficha de entrega](FICHA_ENTREGA.md).

| Nº | Natureza | Procedimento e critério de aceitação | Resultado / responsável |
| --- | --- | --- | --- |
| 1 | Decisão institucional | Confirmar direitos de distribuição, fonte correspondente, avisos e registro da candidata por build, commit e hash. | |
| 2 | Local | Conferir as evidências do CI e os smokes da candidata apresentada. Checar versão e build em Sobre. | |
| 3 | SMB real | Abrir o EXE por atalho UNC no computador da biblioteca e em estação limpa sem Python/Word. Verificar runtime auxiliar e importação DOCX. | |
| 4 | Permissões efetivas | Confirmar identidades Windows distintas para aluno e equipe. Aluno pode ler/executar App e não pode alterá-lo ou substituir configuração. | |
| 5 | Permissões efetivas | Aluno lê o acervo exposto, sem modificar ou excluir. Registrar leitura fora do aplicativo com a mesma identidade. Assinar aceitação do limite ou reprovar. | |
| 6 | Permissões efetivas | Verificar Contas e a autoridade ADMIN. Aluno pode atualizar a subpasta STUDENT; escrita, substituição e exclusão de arquivos ADMIN devem falhar. | |
| 7 | Permissões efetivas | Confirmar que Entrada, Lixeira, diários e preparo têm acesso administrativo. Testar escrita/autocadastro e log de sessão pelo cliente discente. | |
| 8 | SMB real | Na primeira abertura, escolher a pasta por UNC na Configuração inicial e conferir, na segunda estação, o mesmo endereço sem nova pergunta. Com conta de aluno, a configuração não pode abrir. Criar conta ADMIN inicial com custódia da chave numa instalação nova de ensaio. Confirmar bootstrap bloqueado numa cópia de instalação existente sem autoridade legível. | |
| 9 | SMB real | Cadastrar curso e estudante. Exercitar RA/e-mail, inatividade, recuperação discente e rotação da chave ADMIN. | |
| 10 | SMB real | Importar PDF e DOCX autorizados, sincronia de Entrada, recusa de inválido e duplicado, revisão e aprovação. Conferir SHA-256 do original e destino. | |
| 11 | SMB real | Fazer duas alterações simultâneas sobre o mesmo registro. Deve haver um vencedor e mensagem de conflito no outro cliente. | |
| 12 | SMB real | Simular desconexão autorizada durante lote e reconectar. Verificar a retomada sem duplicar, lock abandonado e preservação de originais. Nunca use o acervo ativo. | |
| 13 | Simulado / SMB real | Exercitar mudança de curso e operações registradas. Conferir que casos ambíguos ficam para revisão e que fonte e destino não são apagados indevidamente. | |
| 14 | SMB real | Arquivar, enviar à Lixeira, restaurar e executar Integridade. Conferir alterações de estado e orientação da triagem. | |
| 15 | SMB real | Históricos das duas estações distinguem computador e sessão. Confirme as ACLs para criação/acréscimo e para arquivos de outros usuários. | |
| 16 | Estações reais | Verificar arquivos CSV no Excel institucional, teclado, DPI 150%, 1024×768, Narrador/NVDA, captura e proteção ao perder foco. Registrar acessibilidade assistida e limites. | |
| 17 | Estações reais | Executar a candidata sob antivírus, SmartScreen e política corporativa vigentes. Medir tempo e memória na estação mais limitada com lote representativo. | |
| 18 | Simulado / presencial | Backup em janela parada, hash verificado, restauração em pasta nova, reaplicação de ACLs, validação de logins e retomada. Fazer rollback sem sobrescrever a origem. | |
| 19 | Treinamento | Biblioteca opera catálogo, cursos, contas, recuperação, importação, revisão, integridade, CSV e suporte. TI executa update, backup, restore e rollback sem assistência do desenvolvedor. | |
| 20 | Decisão institucional | Registrar aceitação ou reprovação, limitações de leitura direta, captura, autocadastro, logs, retenção e procedimento de incidentes. | |

Os resultados locais de disco, concorrência de processos, NTFS e falhas injetadas são evidência de pré-homologação. Uma permissão observada em uma estação não demonstra o resultado na segunda. O roteiro de operação está no [runbook](../RUNBOOK_FATEC.md) e no [guia de implantação](../DEPLOY_FATEC.md).
