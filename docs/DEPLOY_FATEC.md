# Manual de Instalação e Implantação — Fatec (Windows)

Guia simples e objetivo destinado à equipe da biblioteca e à TI da Fatec para instalar, configurar, atualizar, fazer backup e diagnosticar o **Biblioteca Fatec** (versão **1.0.2 — Etapa 18**) em servidor de rede ou computador local.

> **Importante:** Todos os nomes de servidor e caminhos abaixo (como `\\SERVIDOR-EXEMPLO\BibliotecaTCC`) são **exemplos ilustrativos**. Substitua pelo endereço real informado pela TI da Fatec.

---

## 1. Visão geral da arquitetura de pastas

A implantação separa **o programa (`App`)** dos **dados da biblioteca (`Library`)**:

```text
\\SERVIDOR-EXEMPLO\BibliotecaTCC\     (pasta raiz do compartilhamento — exemplo ilustrativo)
├── App\                              # Pasta do programa (pode ser somente leitura para alunos)
│   ├── BibliotecaTcc.exe             # Executável principal
│   ├── _internal\                    # Dependências obrigatórias do programa (NUNCA apagar/omitir)
│   ├── Data\
│   │   ├── settings.example.json     # Modelo de configuração
│   │   └── settings.json             # Arquivo que aponta para a pasta Library (criar antes do 1º uso)
│   ├── docs\                         # Documentação copiada no build
│   └── README.md
│
└── Library\                          # Pasta de dados compartilhados (LibraryRoot)
    ├── Entrada\                      # Onde a equipe deposita PDF/DOCX para "Sincronizar Entrada"
    ├── TCCs\                         # Acervo organizado em <CURSO>\<UUID>\document.* + metadata.json
    ├── Lixeira\                      # Trabalhos removidos do catálogo (criada no 1º envio à Lixeira)
    ├── Logs\                         # Registros diários por sessão (Logs\AAAA-MM-DD\<PC>_<UUID>.jsonl)
    ├── Contas\                       # Contas administrativas, recuperação e alunos
    │   ├── admins.json               # Administradores (protegido por ACL)
    │   ├── admin_recovery.json       # Hash PBKDF2 da chave de recuperação ADMIN (protegido por ACL)
    │   ├── recovery.json             # Códigos de recuperação de alunos (somente hashes)
    │   ├── installation.json         # Marcador de instalação já iniciada
    │   └── students\users.json       # Autocadastro de alunos (Primeiro acesso)
    └── Dados\                        # Configurações e cadastros compartilhados
        ├── courses.json              # Cursos cadastrados e apelidos
        ├── allowed_email_domains.json# Domínios institucionais permitidos
        ├── app_settings.json         # Preferências compartilhadas (cache, captura, inatividade)
        ├── lotes\                    # Planos e retomada de importações em lote (sem acesso a alunos)
        ├── importacoes-preparo\      # Área transitória de publicação atômica (sem acesso a alunos)
        └── operacoes\                # Diário de operações da Lixeira e mudança de curso (recuperação)
```

---

## 2. Copiar a distribuição portátil (`App\`)

Nos computadores da biblioteca **não é necessário instalar Python, pip, Word, LibreOffice ou bibliotecas extras**. Todo o runtime vai dentro do pacote portátil (`onedir`).

1. Obtenha a pasta **`BibliotecaTcc`** do ZIP homologado, com o SHA-256 conferido na [ficha de entrega](homologacao/FICHA_ENTREGA.md). Guarde o ZIP em local institucional: a instalação e a restauração não dependem do GitHub.
2. Copie **a pasta inteira** para a pasta `App\` no servidor (ou no PC local), **preservando obrigatoriamente a subpasta `_internal\`** ao lado de `BibliotecaTcc.exe`.
   - **Erro comum a evitar:** copiar apenas o arquivo `BibliotecaTcc.exe` sem a pasta `_internal\`. Sem `_internal\`, o aplicativo não abre.
3. Nunca inclua dentro do pacote de distribuição dados reais de testes, PDFs/DOCX reais, logs antigos ou arquivos de contas reais.

---

## 3. Configurar a pasta da biblioteca

### Pela interface (recomendado)

1. Entre no Windows com a **conta autorizada da implantação**, que grava na pasta `App\` e no local da biblioteca.
2. Abra o `BibliotecaTcc.exe` pelo caminho UNC. Sem endereço configurado, aparece **Configuração inicial da biblioteca**.
3. Digite ou selecione a pasta raiz. O padrão sugerido é `App\Library`. Em rede, use o caminho UNC completo, como `\\SERVIDOR-EXEMPLO\BibliotecaTCC\Library`.
4. Clique em **Testar acesso** e confira a estrutura que será gerenciada. Nada é criado nesse momento.
5. Clique em **Confirmar e continuar**. O programa cria `Entrada`, `TCCs`, `Lixeira`, `Logs`, `Contas`, `Contas\students` e `Dados`, testa a escrita e grava o endereço em `App\Data\settings.json`. Em seguida, cria o primeiro administrador (seção 6).
6. Restrinja as permissões conforme a seção 4 antes de liberar o uso.

| Situação encontrada | O que o programa faz |
| --- | --- |
| Pasta nova ou vazia | Prepara a biblioteca e pede o primeiro administrador |
| Biblioteca existente | Usa as contas dela e apresenta o login normal, sem criar administrador |
| Estrutura preparada sem administrador | Retoma a configuração interrompida |
| Pasta com outros arquivos | Recusa e pede uma pasta vazia ou subpasta |
| Biblioteca antiga com ADMIN em `users.json` | Recusa até a migração revisada (seção 6) |
| Restos de biblioteca sem `admins.json` (acervo, Lixeira, logs, diários, chave) | Recusa. Restaure `Contas` do backup |
| Rede fora do ar, permissão negada ou leitura parcial | Mostra o diagnóstico. Nunca trata como instalação nova |
| `settings.json` corrompido | Bloqueia, preserva o arquivo e pede suporte |
| `settings.json` perdido depois de configurado | Só aceita restaurar o endereço da biblioteca existente |
| Conta sem escrita em `App\` (aluno) | Não abre a configuração; apenas orienta |

Duas estações não configuram ao mesmo tempo: a segunda usa o endereço gravado pela primeira. `App\Data\instalacao.json` registra o andamento e que a biblioteca já teve administrador. **Não o apague:** ele impede que uma biblioteca desaparecida vire instalação nova. Se a TI decidir recomeçar do zero, deve arquivar os dois arquivos de `App\Data` conscientemente.

### Por arquivo (TI)

Quem preferir pode copiar `App\Data\settings.example.json` para `settings.json` (UTF-8) e definir `library_root`. Um endereço já definido é preservado e a tela de configuração não aparece.

### Alterar depois

Em **Administração > Configurações > Endereço da biblioteca**, o administrador digita ou seleciona outra pasta e clica em **Salvar endereço**. O programa informa se o destino está sem biblioteca ou é outra instalação e pede confirmação. **Nada é movido:** documentos, contas e registros continuam na pasta anterior. Todas as estações precisam reiniciar. Faça backup antes. É necessária a permissão Windows de escrita em `App\`.

### Exemplo com caminho UNC (recomendado no servidor da biblioteca)

> **Atenção:** No formato JSON, cada barra invertida `\` precisa ser digitada **duas vezes** (`\\`). Assim, um caminho UNC `\\SERVIDOR-EXEMPLO\BibliotecaTCC\Library` deve ser escrito com quatro barras no início e duas entre as pastas:

```json
{
  "library_root": "\\\\SERVIDOR-EXEMPLO\\BibliotecaTCC\\Library",
  "viewer_cache_size": 3,
  "capture_protection_enabled": true
}
```

### Outros exemplos aceitos (ilustrativos)

- **Unidade mapeada:** `"library_root": "Z:\\BibliotecaTCC\\Library"` (só funciona se a mesma letra `Z:` estiver mapeada em todas as estações).
- **Caminho local (teste ou estação isolada):** `"library_root": "C:\\BibliotecaTCC\\Library"`.
- **Variável de ambiente (override por estação):** `TCC_LIBRARY_ROOT` (ou `TCC_STORAGE_PATH` legado), quando definida no Windows, prevalece sobre `settings.json` e aparece identificada na aba **Configurações > Diagnóstico**.

### Regras de configuração e precedência

- **Precedência da `LibraryRoot`:** variável de ambiente (`TCC_LIBRARY_ROOT` / `TCC_STORAGE_PATH`) > `App\Data\settings.json` > `App\Library` (usada sem `settings.json` somente se já contiver uma biblioteca).
- **Caminhos relativos** em `settings.json` são resolvidos a partir da pasta `App\`, nunca do diretório de trabalho ("Iniciar em") do atalho.
- **Falha de leitura:** se `App\Data\settings.json` existir mas estiver inacessível por queda de rede ou falta de permissão, o programa **não** cai silenciosamente em `App\Library`: ele exibe erro e orienta verificar a rede.
- **Separação de preferências:** depois de conectado à `LibraryRoot`, as opções de `viewer_cache_size`, `capture_protection_enabled` e `inactivity_minutes` passam a ser lidas e salvas pelo administrador em `Library\Dados\app_settings.json` (valem para todas as estações após reiniciar o aplicativo).
- Toda alteração de `LibraryRoot` ou preferências compartilhadas exige **fechar e abrir novamente** o aplicativo nos computadores em uso.

---

## 4. Permissões Windows (ACLs) — Matriz recomendada

O aplicativo executa **sempre com as permissões do usuário Windows que o abriu**. Ele não altera permissões NTFS/SMB, não eleva privilégios e não substitui controles de acesso do Windows.

Configure as ACLs no servidor (com apoio da TI da Fatec) usando **contas Windows distintas** para alunos e para a equipe da biblioteca:

| Pasta / Arquivo | Conta Windows dos alunos | Conta Windows autorizada da equipe | Observação importante |
|---|---|---|---|
| `App\` | **Ler e executar** (somente leitura) | Escrita apenas para quem implanta/atualiza | Alunos e uso diário não precisam gravar na pasta `App\`. |
| `Library\TCCs\` | **Somente leitura** | Ler e gravar | **Atualizar catálogo** é somente leitura. Nota: quem tem leitura no Explorer pode copiar os PDFs diretamente. |
| `Library\Lixeira\` | **Sem acesso** | Ler e gravar | Criada no primeiro envio. **Precisa estar no mesmo volume/compartilhamento de `TCCs\`** (o envio usa rename atômico). |
| `Library\Contas\` e `admins.json`, `admin_recovery.json`, `recovery.json`, `installation.json` | **Ler**; proibido criar, alterar, renomear, substituir ou excluir | Ler e gravar | **Fundamental:** proteger apenas `admins.json` como "Somente leitura" não basta; a ACL da pasta `Contas\` deve impedir substituição/exclusão por alunos. |
| `Library\Contas\students\` | **Ler e gravar** (para `Primeiro acesso?`) | Ler e gravar | Risco aceito do modelo sem servidor backend: permite autocadastro, mas também permite adulterar registros STUDENT (nunca ADMIN). |
| `Library\Dados\` (inclui `operacoes\`) | **Ler** | Ler e gravar | Cursos, domínios, preferências compartilhadas e diário de operações. |
| `Library\Dados\lotes\` e `Library\Dados\importacoes-preparo\` | **Sem acesso** | Ler e gravar | A TI configura a exceção de herança antes do piloto. Os lotes incluem os caminhos das origens e o preparo pode conter cópias ainda não publicadas. `Dados` e `TCCs` precisam estar no mesmo volume. |
| `Library\Logs\` | **Criar arquivos e acrescentar dados** (sem editar/excluir arquivos existentes, se possível) | Ler e gravar | Se alunos puderem editar/apagar arquivos de `Logs\`, a trilha de auditoria pode ser adulterada externamente. |
| `Library\Entrada\` | Sem acesso à escrita (ver nota abaixo) | Ler e gravar | Pasta de depósito para importação em lote. |

> **Atenção ao configurar com `icacls` (verificado na Etapa 13):** use direitos *específicos* (`WD`, `AD`, `WEA`, `WA`, `DE`, `DC`) para negar escrita/exclusão. Os direitos *simples* `W` e `D` incluem `SYNCHRONIZE` e, quando negados, impedem até a **leitura** (o aplicativo não abre). Negar escrita apenas no arquivo `admins.json` também **não** o protege: a gravação atômica cria um arquivo temporário em `Contas\` e substitui o original; por isso a pasta `Contas\` precisa negar criação de arquivos (sem herança, para `Contas\students\` continuar gravável) e os arquivos administrativos precisam negar `DE`.
>
> **Caminhos longos (`MAX_PATH`), UNC e DFS/reparse points:** utilize uma raiz de compartilhamento curta (ex.: `\\SERVIDOR\BibTCC\Library`) para manter margem abaixo de 260 caracteres nos caminhos internos (`TCCs\<curso>\<UUID>\document.*` e pasta transitória de preparo) ou habilite `LongPathsEnabled` no Windows conforme política da TI. O sistema recusa explicitamente links simbólicos, junctions e reparse points (`reject_links()`) para impedir redirecionamento de pastas; por isso, aponte `library_root` diretamente para o compartilhamento SMB real sem namespaces DFS/pontos de montagem com atributo de reparse point.

> **Inicialização restrita (Etapa 11):** bibliotecas já configuradas são abertas somente para leitura de `TCCs`, `Contas` e `Dados`. A abertura não cria pastas administrativas e não exige acesso a `Entrada` ou `Lixeira`. `ensure_structure()` fica reservado à instalação nova autorizada; o bootstrap continua exigindo escrita Windows no armazenamento administrativo protegido. Pasta obrigatória ausente ou contas administrativas inacessíveis produzem diagnóstico, sem liberar novo administrador. A TI ainda deve homologar as ACLs reais em duas estações.

---

## 5. Criação de atalhos nas estações clientes

Em cada computador da biblioteca:

1. Clique com o botão direito na Área de Trabalho (ou pasta desejada) → **Novo** → **Atalho**.
2. No campo **Digite o local do item**, informe o caminho UNC do executável no servidor (exemplo ilustrativo):
   ```text
   \\SERVIDOR-EXEMPLO\BibliotecaTCC\App\BibliotecaTcc.exe
   ```
3. Nomeie o atalho (ex.: `Biblioteca de TCCs Fatec`).
4. O executável roda **na memória da estação cliente**. Assim, cada computador registra seu próprio nome Windows (ex.: `PC-BIB-01`, `PC-BIB-02`) nos arquivos de log, mesmo executando o mesmo `.exe` do servidor. Em Área de Trabalho Remota, registra-se o computador remoto, onde o processo executa.

---

## 6. Primeira configuração e criação autorizada do primeiro ADMIN

1. **Faça login no Windows com a conta autorizada da administração** (com permissão de escrita em `Library\Contas\` e `Library\Dados\`).
2. Abra o `BibliotecaTcc.exe`.
3. Em **instalação nova** (pasta vazia ou apenas preparada: sem administradores, marcador, contas de alunos, acervo, Lixeira, logs ou diários), depois da escolha da pasta o sistema exibirá a tela **CONFIGURAÇÃO INICIAL • Criar primeiro administrador**:
   - Não existe senha padrão.
   - Informe exclusivamente **E-mail** (aceita qualquer domínio sintaticamente válido; não exige e-mail institucional, RA, nome, curso nem internet) e uma **Senha** própria (mínimo 8 caracteres com letras e números).
   - Ao concluir, o sistema exibe **uma única vez** a **Chave de recuperação administrativa** (24 caracteres). Copie e armazene essa chave em **local seguro fora da pasta da aplicação** (cofre de senhas ou envelope lacrado sob responsabilidade da biblioteca/TI). Essa chave é global da instalação (permite redefinir a senha de qualquer conta `ADMIN` ativa em modo offline) e é rotacionada automaticamente a cada utilização.
   - A operação é protegida por lock para impedir criação concorrente caso dois PCs tentem ao mesmo tempo.
4. **Se for uma atualização de instalação antiga que já possuía `Contas\users.json`:**
   - **Não** abra a configuração inicial em cima de legado com ADMIN: execute antes, na máquina de manutenção sob conta autorizada, o script de migração revisada:
     ```powershell
     .\.venv\Scripts\python.exe scripts\migrate_accounts.py --library-root "\\SERVIDOR-EXEMPLO\BibliotecaTCC\Library"
     .\.venv\Scripts\python.exe scripts\migrate_accounts.py --library-root "\\SERVIDOR-EXEMPLO\BibliotecaTCC\Library" --admin-id "ID_REVISADO" --expected-sha256 "SHA256_DO_PLANO" --confirm MIGRAR_CONTAS
     ```
   - Após entrar como administrador em uma instalação migrada/legada sem chave configurada, gere a chave em **Administração → Configurações → Chave de recuperação administrativa (offline)**.
5. **Após entrar na Área administrativa pela primeira vez:**
   - Abra **Configurações**, confira os caminhos em **Estrutura gerenciada** e clique em **Testar acesso**.
   - Confira **Domínios de e-mail permitidos** (padrão: `aluno.cps.sp.gov.br`; ajuste conforme o domínio oficial utilizado pelos alunos da Fatec).
   - Ajuste as **Preferências compartilhadas** (proteção de captura, tamanho do cache do viewer e tempo de inatividade — padrão 20 minutos) e clique em **Salvar preferências**.
   - Abra a aba **Cursos** e cadastre os cursos ativos da unidade (sem cursos ativos, a importação fica bloqueada; o **Primeiro acesso?** não depende de cursos).

> **Importante:** Se `Contas\admins.json` desaparecer ou corromper em uma biblioteca já existente, o programa **bloqueia** a criação automática de novo administrador (`installation.json` e contas de alunos impedem novo bootstrap). Restaure `Contas\admins.json` a partir de backup.

---

## 7. Atualizações futuras do programa

1. Solicite que todos os usuários e administradores **fechem o `BibliotecaTcc.exe`** em todas as estações (os logs/locks não devem estar em uso).
2. Faça um **backup completo** de `App\Data\settings.json` e da pasta `Library\` antes de atualizar.
3. Na pasta `App\` (a troca vale para todas as estações; os atalhos não mudam):
   - **Preserve** `App\Data\settings.json` e `App\Data\instalacao.json` (se existirem) e **não toque** na pasta `Library\`.
   - Substitua `BibliotecaTcc.exe`, `_internal\`, `docs\` e `LICENSES\` pelos arquivos da nova versão (sempre mantendo `BibliotecaTcc.exe` e `_internal\` do mesmo build).
4. Abra o sistema em uma estação administrativa, verifique a versão exibida na tela de login e confira **Configurações > Diagnóstico** e **Integridade**.

---

## 7.1 Visualização fiel de DOCX (opcional)

Para que DOCX sejam consultados com imagens, cabeçalhos e paginação, instale o **LibreOffice** (gratuito, offline, licença MPL) somente no computador da biblioteca que importa trabalhos. Ele não acompanha o pacote e não é necessário nas estações dos alunos. O programa é localizado na pasta padrão; outra pasta pode ser indicada na variável de ambiente `BIBLIOTECA_LIBREOFFICE`. **Configurações > Diagnóstico** informa se foi encontrado.

- Na importação, o sistema gera `.visualizacao.pdf` e `.visualizacao.json` na pasta do registro. O DOCX continua sendo o original, com o mesmo SHA-256. Os dois arquivos acompanham backup, Lixeira e mudança de curso; não os copie nem edite.
- Cada conversão leva de 15 a 30 segundos (mais na primeira vez) e usa até 650 MB de memória na estação da biblioteca. O lote continua em segundo plano.
- A conversão ocorre sem macros, sem vínculos externos e sem rede, em cópia do arquivo. Fontes ausentes na estação são substituídas: instale as fontes usadas pelos trabalhos.
- Sem LibreOffice, ou se a conversão falhar, a importação segue e o DOCX abre na apresentação simplificada. Para gerar depois, use **Reprocessar** no Acervo.
- Alternativa sem instalação: exportar o PDF no Word e importar o PDF.

## 8. Backup e recuperação

### O que incluir no backup

Reserve uma janela de manutenção e feche o aplicativo em todas as estações antes da cópia. Inclua a biblioteca inteira, `App\Data\settings.json`, `Dados\operacoes` e `Dados\lotes`. Armazene a cópia em local aprovado pela TI, com acesso restrito, pois ela contém contas e caminhos de origem dos lotes.

Use o `BibliotecaTcc.exe` em modo de manutenção. Feche todas as estações, escolha destinos novos e recibos JSON exclusivos fora da origem e dos destinos. Os comandos abaixo são exemplos de uma instalação isolada.

~~~powershell
$exe = 'C:\Homologacao\App\BibliotecaTcc.exe'
$backup = '--maintenance backup "C:\Homologacao\Library" "C:\Homologacao\App\Data\settings.json" "D:\Backup-Novo" "C:\Homologacao\backup.json"'
$verify = '--maintenance verify "D:\Backup-Novo" "C:\Homologacao\verify.json"'
$restore = '--maintenance restore "D:\Backup-Novo" "C:\Teste-Apartado\Restaurado" "C:\Homologacao\restore.json"'
$p = Start-Process -FilePath $exe -ArgumentList $backup -Wait -PassThru
$p.ExitCode
~~~

Repita o comando com `$verify` e `$restore` após saída `0` e `ok: true` no recibo da etapa anterior. A restauração valida SHA-256 e publica em destino novo. A configuração copiada mantém a referência à instalação de origem. Aponte a cópia para a raiz isolada, reaplique as ACLs de App, Contas, acervo, logs e diretórios administrativos e teste antes de alterar atalhos. Guarde o pacote anterior identificado para rollback. O Python permanece necessário apenas para desenvolvimento e rebuild. [Build](BUILD_FATEC.md)

- **Prioridade máxima (dados insubstituíveis):** toda a pasta `Library\` (`TCCs\`, `Contas\`, `Dados\`, `Lixeira\`, `Logs\`).
- **Configuração de implantação:** `App\Data\settings.json`.
- Realize o backup preferencialmente fora do horário de uso (ou com todas as estações fechadas) e armazene a cópia em outro disco/servidor ou mídia externa gerenciada pela TI.

### Procedimentos de recuperação

- **Perda ou corrupção de `Contas\admins.json`:** o aplicativo bloqueará novos cadastros administrativos. Restaure `Contas\admins.json` da cópia de backup mais recente (sem apagar `students\users.json` nem `TCCs\`).
- **Esquecimento da senha administrativa ou interrupção durante recuperação (`interrupted_recovery`):** na tela **Área administrativa → Esqueci minha senha**, informe o e-mail administrativo e a chave de recuperação guardada fora da aplicação; o sistema redefine a senha, invalida a chave antiga e exibe a nova chave uma única vez. Se houver falha entre a troca da senha e a exibição da nova chave, acesse com a nova senha e gere outra chave em **Administração → Configurações**.
- **Queda de rede ou energia durante mudança de curso, envio ou restauração na Lixeira:** abra **Administração > Lixeira**. Casos seguros registrados em `Library\Dados\operacoes\` são concluídos ou descartados automaticamente; se restarem pendências, clique em **Operações interrompidas** para avaliação assistida.
- **Suspeita de arquivos ausentes ou alterados no acervo:** execute **Administração > Integridade > Verificar problemas no acervo** (marque **Conferir o SHA-256 de todos os documentos** para validar byte a byte). A ferramenta é somente leitura e nunca altera arquivos.
- **Lixeira:** o programa nunca apaga documentos definitivamente. Se um trabalho foi enviado por engano à Lixeira, use **Administração > Lixeira > Restaurar**.

---

## 9. Diagnóstico de problemas

| Sintoma | Causa provável | Como resolver |
|---|---|---|
| **"Pasta raiz indisponível"** ao abrir | Rede/servidor fora do ar, caminho em `settings.json` incorreto ou falta de permissão na pasta raiz | Verifique conexão de rede/SMB, confira `App\Data\settings.json` (barras duplas no JSON) e clique em **Copiar diagnóstico** para enviar à TI. |
| **"Esta instalação ainda não tem uma biblioteca configurada"** | Primeira abertura com conta Windows sem escrita em `App\` | Abra com a conta autorizada da implantação e conclua a configuração inicial. |
| **"A biblioteca deste endereço já foi inicializada, mas não foi encontrada"** | Compartilhamento desmontado, pasta movida ou apagada | Verifique o compartilhamento ou restaure o backup. Não crie outra biblioteca. |
| **"App/Data/settings.json está corrompido"** | Edição manual inválida ou falha de disco | Corrija ou restaure o arquivo. O original foi preservado. |
| **"Não foi possível ler a configuração do aplicativo"** | `App\Data\settings.json` ilegível por erro de rede ou permissão | Valide acesso de leitura em `App\Data\settings.json` e a sintaxe JSON do arquivo. |
| **"A pasta do aplicativo é somente leitura..."** ao clicar em **Salvar endereço** | Comportamento esperado quando `App\` está protegida como somente leitura | Edite `App\Data\settings.json` diretamente com uma conta administrativa/implantação; não conceda escrita em `App\` aos alunos. |
| **Aviso de variável `TCC_LIBRARY_ROOT` ou `TCC_STORAGE_PATH`** | Existe variável de ambiente configurada no Windows daquela estação | Remova a variável de ambiente no Windows se o PC deve seguir o `settings.json` do servidor. |
| **"Sem permissão para gravar em Contas/ ou Dados/"** | Usuário abriu com conta Windows comum em vez da conta autorizada da equipe | Feche e reabra com a conta Windows da biblioteca autorizada na matriz de ACLs, ou revise as ACLs com a TI. |
| **Windows / SmartScreen / Antivírus bloqueia a execução do `.exe` na rede** | Política de segurança de rede ou assinatura do executável no compartilhamento | **Não desative antivírus ou proteções do Windows.** Solicite à TI da Fatec a liberação formal/política institucional (ex.: zona de intranet confiável ou regra corporativa aprovada para o executável). |
| **Falha inesperada na inicialização** | Erro local ou de ambiente antes de abrir a janela | Clique em **Copiar diagnóstico** na janela de erro ou colete o log local em `%LOCALAPPDATA%\BibliotecaFatec\diagnostico\biblioteca.log` (rotação automática de 3 × 256 KB, sem senhas). |

---

## 10. Segurança e limitações estruturais (o que não está resolvido apenas por software)

Antes da aprovação em produção, a equipe da biblioteca e a TI devem estar cientes de que:

- **Chave administrativa global e guarda externa:** a chave em `Contas\admin_recovery.json` pertence à **instalação inteira** (não a uma única conta) e, embora protegida por PBKDF2 com 120 bits de entropia, deve ser guardada fora da pasta da aplicação pela equipe responsável.
- **Controle de tentativas em memória:** o limite de 5 tentativas consecutivas é por estação/processo (não é compartilhado entre computadores).
- **Domínio permitido não comprova existência do e-mail:** todo e-mail local é apenas conferido pelo sufixo cadastrado e permanece *não verificado*.
- **Microsoft / SIGA não são dependências:** não há integração com conta Microsoft institucional nem consulta de matrícula ativa.
- **Cadastro local sem aprovação:** o **Primeiro acesso?** ativa a conta imediatamente; a autenticação local não comprova vínculo acadêmico real na Fatec.
- **Proteção de captura não é DRM absoluto e PDFs legíveis pelo filesystem:** `WDA_EXCLUDEFROMCAPTURE` depende do suporte do Windows/driver e não impede fotografar a tela; quem possui leitura direta nos arquivos em `TCCs\` consegue copiá-los externamente pelo Windows Explorer.
- **ACLs dependem da TI e conta Windows compartilhada é risco crítico:** se alunos e administração compartilharem a mesma conta Windows, não há isolamento real no sistema de arquivos.
- **Escrita em `Contas/students/` e `Logs/`:** permitir escrita para alunos em `students/` permite adulterar contas STUDENT; permitir editar/excluir arquivos em `Logs/` compromete a auditoria.
- **Parser sem OCR e amostra restrita:** não há leitura óptica de imagens; a acurácia do parser foi medida apenas na amostra local de desenvolvimento/avaliação (23 arquivos, sem DOCX real legível).
- **Concorrência e SMB real ainda não homologado:** timeouts de lock de rede e o cache incremental `content_snapshot()` (que usa tamanho + `mtime_ns` em memória, complementado pela verificação completa de SHA-256 em **Integridade**) ainda aguardam validação em compartilhamento SMB real da Fatec.

---

## 11. Referência rápida de build (máquina de desenvolvimento)

Somente a máquina de desenvolvimento precisa de Python. O script abaixo executa `compileall`, todos os testes (`pytest`), gera a candidata em `dist\etapa18\<identificador>` e a verifica. Detalhes em [BUILD_FATEC.md](BUILD_FATEC.md):

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
python -m venv .venv-build
.\scripts\build_fatec.ps1 -PythonExe .\.venv-build\Scripts\python.exe
```

Teste manual opcional do pacote gerado (em biblioteca temporária com dados sintéticos):

```powershell
$p = Start-Process -FilePath '.\dist\etapa18\<identificador>\BibliotecaTcc\BibliotecaTcc.exe' -ArgumentList '--self-test', 'C:\Temp\biblioteca-smoke.json' -WindowStyle Hidden -Wait -PassThru
$p.ExitCode
Get-Content C:\Temp\biblioteca-smoke.json
```

> **Nota sobre entrega:** instale somente o ZIP homologado, identificado pelo SHA-256. O GitHub Actions publica apenas metadados de verificação, não o executável.
