# Guia rápido de solução de problemas
## Início e acesso
- **Atalho não abre.** Confira a presença de BibliotecaTcc.exe e _internal, o destino UNC, a conta Windows e as políticas de antivírus e SmartScreen com a TI. Compare o SHA-256 com a ficha.
- **Raiz indisponível.** Confira App/Data/settings.json, regras de precedência, rede e ACL do perfil atual. Evite criar uma nova biblioteca para contornar a falha.
- **Login negado.** Verifique o modo aluno ou administrativo, aguarde o período indicado e use a recuperação presencial. Acione a TI se Contas estiver indisponível.

## Acervo e importação
- **Catálogo antigo.** Corrija conexão e permissão de leitura. Clique em Atualizar catálogo e abra novamente o documento.
- **Importação foi interrompida.** Abra Lotes interrompidos, confira acesso à origem e o resultado de cada item. Retome ou encerre sem apagar as origens.
- **Erro depois de mudar curso ou restaurar.** Use Integridade e Operações interrompidas. Guarde as duas pastas se o estado for ambíguo.
- **Lock na rede.** Aguarde a operação da outra estação e verifique a conectividade. Somente a TI pode avaliar um lock abandonado depois de identificar o dono e garantir que a aplicação parou.
- **Hash divergente.** Compare com o backup e consulte a biblioteca. Registre a diferença e preserve as cópias para revisão.

## Estabilidade e recuperação
- **Viewer fechou ou perdeu a imagem.** Reabra a consulta. Registre versão, build, último fluxo e horário no diagnóstico. A TI pode consultar o Event Viewer e coletar dump local somente em base sintética.
- **Falha de armazenamento.** Feche as estações, identifique a causa, confirme a integridade e restaure backup em pasta nova. Valide em cópia e reaplique ACLs antes de ativar.
- **Build nova falhou.** Execute o rollback do pacote identificado e confira os dados. Registre o motivo e mantenha evidências sob acesso restrito.
