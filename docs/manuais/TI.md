# Manual de instalação e manutenção para TI
## Preparar a implantação
1. Confirme autorização de distribuição e uma única candidata. Compare a versão, commit e SHA-256 do ZIP com a ficha.
2. Feche as estações. Copie a pasta **BibliotecaTcc** inteira para o diretório central App, incluindo _internal, Data, docs e avisos.
3. Com a conta Windows autorizada, abra o programa pelo caminho UNC. Na **Configuração inicial da biblioteca**, informe a pasta, use **Testar acesso** e confirme. O endereço fica em App/Data/settings.json e vale para todas as estações. Quem preferir pode criar esse arquivo antes.
4. Crie atalhos para o executável no SMB. Valide em duas estações Windows independentes, incluindo uma sem Python e sem ferramentas de desenvolvimento.
5. Em instalação nova, crie o ADMIN sob identidade Windows autorizada. Guarde a chave em custódia e confirme logins com as duas identidades.

## Permissões efetivas
- Aluno lê e executa App e lê o acervo exposto. Proíba escrita em App, TCCs, Dados e na autoridade ADMIN. Confirme exclusão, substituição e herança NTFS/SMB.
- Reserve Entrada, Lixeira, preparo e diários à administração. Autorize ao estudante apenas a escrita necessária em Contas/students e criação/acréscimo do próprio log.
- Valide criação de contas e logs com o aplicativo real. Um teste na estação administrativa não comprova o acesso dos estudantes.
- A identidade que lê o PDF para o visualizador também pode ler seu conteúdo no Explorer. Se esse acesso contrariar a política, suspenda o uso do compartilhamento para documentos restritos.

## Backup portátil em janela parada
Com todas as estações encerradas, use o EXE em modo de manutenção. Passe caminhos absolutos, com aspas, e um recibo JSON novo fora da origem e do destino.
- Backup: BibliotecaTcc.exe --maintenance backup Library settings.json destino-novo recibo.json
- Verificar: BibliotecaTcc.exe --maintenance verify backup recibo-novo.json
- Restaurar: BibliotecaTcc.exe --maintenance restore backup destino-isolado recibo-novo.json
No PowerShell, use Start-Process com -Wait e -PassThru para capturar o código de saída. Saída 0 e ok=true no recibo indicam sucesso. Consulte o guia de implantação para o comando completo.
A restauração exige destino novo. Reaplique ACLs e aponte a configuração copiada para a Library restaurada antes de iniciar o aplicativo. Só depois verifique originais, catálogo, contas, recuperação, preferências e histórico.
O backup inclui contas e dados pessoais. Armazene sob ACL restrita e confronte o SHA-256 em cada teste de restauração. Preserve o pacote e o settings.json da geração de rollback.

## Atualizar e retornar
1. Registre os hashes anterior e novo e crie um backup verificado em janela parada.
2. Instale a candidata integralmente e preserve App/Data/settings.json e App/Data/instalacao.json. Confira **Sobre** e os fluxos do checklist.
3. Se a candidata falhar, feche todas as estações e retorne ao pacote anterior. Confirme a compatibilidade da raiz. Se necessário, restaure dados em destino novo e teste antes de redirecionar os atalhos.
4. Registre o aceite e entregue manuais e procedimentos à biblioteca. Use o guia rápido para incidentes.
