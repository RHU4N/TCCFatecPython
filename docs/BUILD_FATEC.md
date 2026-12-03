# Compilar e verificar a candidata no Windows

## Ambiente de manutenção

Use CPython **3.13.17 x64** (versão de `.python-version`), Git e PowerShell. A versão foi escolhida para reproduzir o ambiente Windows x64 do último CI da Etapa 17. A PSF publicou correções adicionais em 3.13.18, que é distribuído como código-fonte. Antes de liberar a entrega, a TI deve revisar o risco das correções e testar um runtime Windows corrigido se a avaliação exigir atualização. [Versão usada](https://www.python.org/downloads/release/python-31317/) · [Correções posteriores](https://www.python.org/downloads/release/python-31318/)

Abra uma árvore limpa no commit de origem escolhido. Execute em uma venv separada na máquina de manutenção. O público da biblioteca usa a pasta portátil pronta, com o executável e `_internal`.

```powershell
python -m venv .venv-build
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\build_fatec.ps1 -PythonExe .\.venv-build\Scripts\python.exe
```

Para build offline, guarde as 32 wheels do lock em uma pasta restrita e confira o SHA-256 de cada arquivo. Passe o caminho pelo parâmetro `-Wheelhouse`. O build instala somente desse local, valida o lock por hash, roda `pip check`, compila fontes e executa pytest antes de empacotar. O build nunca escolhe um pacote pelo nome da pasta anterior.

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\build_fatec.ps1 -PythonExe .\.venv-build\Scripts\python.exe -Wheelhouse C:\manutencao\wheels
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\verify_candidate.ps1 -Candidate "dist\etapa18\<build-id>" -Repeats 6
```

O build tem uma única configuração. Ela retira o teclado virtual do Qt, o Qt PDF e os recursos opcionais de IA e desenvolvimento do PyMuPDF, que o aplicativo não usa. A análise PE mantém dependências estáticas e importações atrasadas de binários retidos. Os smokes também verificam carregamentos dinâmicos.

## Conteúdo e prova de identidade

Em `dist/etapa18/<build-id>`, a pasta `BibliotecaTcc` é a raiz do ZIP. A candidata tem `build.json`, `MANIFEST.sha256`, `PACOTE.sha256`, `wheels.json`, `sbom.cdx.json`, `inventario-arquivos.json`, `selecao.json` e evidências de execução. O manifesto cobre toda a pasta distribuível. O SHA-256 do ZIP fica fora dele para evitar autorreferência. O relatório de estresse confere os hashes da pasta ativa e das entradas comprimidas antes de executar o pacote.

Verifique em **Ajuda > Sobre** o identificador e o commit. As mesmas informações aparecem em **Administração > Configurações > Diagnóstico**. Um build independente com as mesmas entradas pode ter diferenças de metadados binários. Homologue um único ZIP por hash, preserve a geração anterior em local restrito para rollback e anote ambos na ficha de entrega.

A candidata continua bloqueada para distribuição definitiva enquanto houver pendência de licenças, verificação de segurança ou decisão de infraestrutura. O CI publica metadados de verificação do PR. Guarde o pacote aprovado e o código-fonte correspondente em local institucional autorizado depois de formalizar o direito de redistribuição. [Licenças](LICENCAS_FATEC.md) · [Ficha de entrega](homologacao/FICHA_ENTREGA.md)


## Cópia institucional do código-fonte

O build cria, ao lado do pacote, o ZIP `fonte-<commit>.zip` com a árvore Git do commit de origem. Preserve-o e confira `FONTE.sha256`. Revise o conteúdo antes de transferi-lo. Instruções posteriores podem acompanhar o fonte como documentação complementar, identificadas pelo commit correspondente. [Identificação da candidata](homologacao/MANUTENCAO_E_CONTINUIDADE.md#candidata).

| Conjunto | Conteúdo e finalidade |
| --- | --- |
| Pacote portátil | ZIP homologado, executável, `_internal`, configuração de exemplo e avisos. É o conjunto instalado em **App**. |
| Código-fonte | Fontes editáveis, testes, scripts, versões, locks, exemplo de configuração, documentação aprovada e licenças. Permite verificar, manter e compilar a aplicação. |
| Dados da biblioteca | **Library** em produção, com acervo, metadados, contas, configurações compartilhadas e logs. A TI controla o acesso. |
| Backup institucional | Cópia verificada de **Library** e da configuração de implantação, em destino restrito, com retenção e restauração testadas. [Procedimento](DEPLOY_FATEC.md#8-backup-e-recuperação). |

### Preparar a cópia autorizada

1. Separe um destino institucional restrito e crie uma pasta de preparação fora da árvore de desenvolvimento. Se a árvore inteira do commit tiver aprovação para transferência, use o ZIP do fonte já gerado. Se precisar excluir materiais de homologação, exporte uma seleção que mantenha os fontes e todas as entradas necessárias ao build. O comando abaixo gera a base técnica do commit validado. Substitua o destino fictício por uma pasta **já criada** para a entrega.

   ~~~powershell
   $commit = 'COMMIT-DA-CANDIDATA'
   $destino = 'C:\Entrega-Autorizada'
   $arquivo = Join-Path $destino 'fonte-validado-base.zip'
   git archive --format=zip "--output=$arquivo" $commit -- .gitignore .python-version requirements.txt requirements-build.txt README.md CONTRIBUTING.md Data src scripts tests docs/BUILD_FATEC.md docs/DEPLOY_FATEC.md docs/LICENCAS_FATEC.md docs/MANUAL_USUARIO.md docs/RUNBOOK_FATEC.md docs/homologacao/CHECKLIST_PRESENCIAL.md docs/homologacao/FICHA_ENTREGA.md docs/manuais
   if ($LASTEXITCODE -ne 0) { throw 'Falha na exportação do fonte.' }
   Get-FileHash -Algorithm SHA256 -LiteralPath $arquivo
   ~~~

2. Revise o conteúdo do ZIP e os documentos complementares. Inclua também as instruções aplicáveis. Complete licenças, avisos e Código-Fonte Correspondente de terceiros conforme a rota autorizada. Compare com o SBOM e o inventário do pacote. Exclua ambientes virtuais, caches, credenciais, contas, acervo, logs reais e evidências sensíveis.
3. Registre na ficha de entrega a versão, o ID do build, o commit completo, o SHA-256 do ZIP executável e o SHA-256 do arquivo-fonte efetivamente entregue. Uma exportação selecionada tem hash próprio. Anexe o manifesto da candidata, a relação de arquivos de cada volume e a versão da documentação complementar. Valide a leitura e os hashes a partir da cópia recebida pela TI.
4. Para recompilar sem internet, arquive também CPython 3.13.17 x64, Git, as wheels do lock e suas licenças, nos termos de redistribuição aplicáveis. Preserve o inventário do wheelhouse e teste a instalação com `-Wheelhouse` em uma estação sem internet. O pacote portátil e a operação cotidiana dispensam Python instalado na estação cliente.
5. O script de build exige um commit Git e uma árvore limpa. Um ZIP do fonte pode virar um repositório **local** de manutenção sem conexão com GitHub. Após extrair a base e revisar as entradas, configure a identidade autorizada do mantenedor, registre a importação e anote na mensagem a autoria original e o commit de origem. A nova compilação terá commit e hash próprios e precisará de homologação.

   ~~~powershell
   Set-Location 'C:\Entrega-Autorizada\fonte-validado-base'
   git init
   git add -- .
   git commit -m 'Importa fonte de Rhuan Santana da Silva (origem COMMIT-DA-CANDIDATA)'
   python -m venv .venv-build
   powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\build_fatec.ps1 -PythonExe .\.venv-build\Scripts\python.exe -Wheelhouse C:\manutencao\wheels
   ~~~

Um bundle Git do histórico original só pode ser transferido se todas as referências e ancestrais incluídos tiverem aprovação de privacidade. Mantenha a cadeia histórica na guarda privada enquanto essa decisão estiver pendente. A equipe da biblioteca pode operar o executável e a TI pode manter a cópia autorizada com suas próprias identidades. [Relatório de continuidade](homologacao/MANUTENCAO_E_CONTINUIDADE.md).
