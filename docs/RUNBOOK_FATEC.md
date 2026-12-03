# Runbook do Teste Presencial — Fatec

Este roteiro orienta a execução presencial dos testes na Fatec. **Registre os resultados objetivos diretamente no [Checklist Presencial](homologacao/CHECKLIST_PRESENCIAL.md)** (que inicia com todos os itens em **`NÃO TESTADO`**).

> **Documentos complementares:**
> - [Checklist Presencial (preenchimento em campo)](homologacao/CHECKLIST_PRESENCIAL.md)
> - [Manual de Instalação e Implantação](DEPLOY_FATEC.md)
> - [Manual do Usuário (Aluno e Administração)](MANUAL_USUARIO.md)
> - [Validação e continuidade](homologacao/MANUTENCAO_E_CONTINUIDADE.md)

> **Regra de segurança:** Todos os caminhos de servidor mencionados abaixo (como `\\SERVIDOR-EXEMPLO\BibliotecaTCC`) são **exemplos ilustrativos**. Nunca publique caminhos internos reais da Fatec, RAs reais, nomes de usuários reais, logs ou PDFs de TCCs no repositório. **Nunca desative antivírus ou proteções do Windows** para contornar avisos; se houver bloqueio de rede/SmartScreen, registre e trate formalmente com a TI.

---

## 1. Preparação antes da visita

- [ ] Gerar (ou conferir na ficha da entrega) a pasta completa `BibliotecaTcc` da candidata única da Etapa 18 (`1.0.2`, identificada por Build ID, commit e SHA-256).
- [ ] Levar a pasta completa (`BibliotecaTcc.exe`, `_internal\`, `Data\settings.example.json`, `README.md`, `docs\`) em pendrive e cópia reserva.
- [ ] Separar somente **documentos autorizados para teste** (PDFs reais autorizados e, se houver, DOCX reais legíveis autorizados, além de um arquivo `.doc` legado de teste para conferir a recusa amigável).
- [ ] Ter em mãos este runbook, o [CHECKLIST_PRESENCIAL.md](homologacao/CHECKLIST_PRESENCIAL.md) e o [MANUAL_USUARIO.md](MANUAL_USUARIO.md) para consulta offline.

---

## 2. Ensaios na Estação 1 (Administração e implantação)

1. **Implantação em rede:** copiar a pasta completa do pacote para a pasta `App\` no compartilhamento definido pela TI (preservando `_internal\`). Abrir pelo caminho UNC com a conta autorizada e concluir a **Configuração inicial da biblioteca**, escolhendo a pasta `Library\` compartilhada (conforme [DEPLOY_FATEC.md](DEPLOY_FATEC.md)).
2. **Abertura sem Python:** executar `BibliotecaTcc.exe` a partir do caminho UNC do servidor (ou atalho) em um PC da biblioteca **sem Python, Word ou LibreOffice instalados**. Registrar versão/edição/build do Windows e o nome genérico da estação.
3. **Bootstrap autorizado e chave administrativa:** com a conta Windows autorizada da equipe, abrir **CONFIGURAÇÃO INICIAL**, informar somente **E-mail** (qualquer domínio válido) e **Senha**, criar o primeiro ADMIN e **copiar e guardar a Chave de recuperação administrativa** em local seguro fora da pasta da aplicação. Em seguida testar logout, login em **Área administrativa** (E-mail + Senha), fluxo **Esqueci minha senha** com a chave (verificando que uma nova chave rotacionada é gerada e a anterior deixa de valer) e rotação em **Administração → Configurações → Chave de recuperação administrativa (offline)**. Caso haja `users.json` legado de teste, executar antes a migração revisada; nunca promover ADMINs automaticamente.
4. **Configurações e estrutura:** abrir **Administração > Configurações**, conferir os caminhos em **Estrutura gerenciada** e clicar em **Testar acesso**. Confirmar criação de `Entrada\`, `TCCs\`, `Logs\`, `Contas\` e `Dados\`.
5. **Domínios e preferências:** em **Configurações**, validar o domínio institucional real usado pelos alunos (padrão `aluno.cps.sp.gov.br`), ajustar inatividade/captura se necessário e clicar em **Salvar preferências**.
6. **Cursos:** abrir **Administração > Cursos**, cadastrar cursos de teste (ex.: `DSM`, `ADS`) e confirmar que aparecem ativos.
7. **Importação em lote (`Adicionar documentos`):**
   - Abrir **Acervo > Adicionar documentos**, selecionar múltiplos PDFs/DOCX (ou uma pasta com subpastas) e escolher o curso (único metadado obrigatório).
   - Confirmar que o curso escolhido prevalece sobre eventual curso citado no texto e verificar os contadores (`Integrado`, `Revisão necessária`, `Já está no acervo`, `Arquivo inválido`).
   - Testar também um arquivo `.doc` legado para confirmar a recusa clara e um PDF duplicado para confirmar o bloqueio por SHA-256.
8. **Sincronização da `Entrada`:** copiar arquivos autorizados para subpastas de `Library\Entrada\`, abrir **Sincronizar Entrada**, testar **Usar sugestões de curso**, importar e verificar que documentos duplicados/inválidos ficam na `Entrada` e os válidos só saem após conferência do SHA-256.
9. **Parser com TCCs reais e Revisão Contínua:** registrar quantos trabalhos reais autorizados foram integrados automaticamente e quantos foram para **Central de revisão e aprovação**. Durante um lote grande, clicar em **Continuar em segundo plano**, testar **Revisar agora** / **Fila de revisão (N)**, conferir o destaque nos campos pendentes e evidências, clicar em **Abrir documento**, corrigir e clicar em **Corrigir e aprovar** ou **Aprovar** enquanto a importação prossegue, e confirmar que o SHA-256 do arquivo original não mudou. Testar **Reprocessar…** verificando a prévia antes de salvar e a preservação do curso e campos manuais.
10. **Viewer, marca-d'água e captura:** abrir um documento, verificar marca-d'água com identificador e data/hora, atalhos (`Ctrl++`, `Ctrl+-`, `Ctrl+0`, setas, `PageUp`/`PageDown`, `Home`/`End`, `Esc`, campo de página) e executar os testes de captura listados na seção 4.
11. **Primeiro acesso e login de aluno:** fazer **Sair**, clicar em **Primeiro acesso?**, criar um aluno de teste (sem informar curso), confirmar login automático com perfil `Aluno` e confirmar que o botão **Administração** não aparece.

---

## 3. Ensaios na Estação 2 (Multiestação, permissões e recuperação)

- Abra a mesma revisão em duas estações. Salve na primeira e tente salvar na segunda. Registre a mensagem de conflito e confira que o primeiro salvamento aparece após atualizar a lista.
- Em biblioteca de teste, feche o processo durante um lote. Em outra sessão ADMIN, abra **Lotes interrompidos**, consulte os resultados e autorize a retomada. Confirme os hashes e a ausência de duplicação. Repita com uma origem removida e com uma desconexão controlada.
- Com todas as estações fechadas, verifique uma cópia da instalação com SHA-256 e restaure em pasta nova. Confirme a configuração isolada antes de abrir o aplicativo.

1. **Execução simultânea e `App\` somente leitura:** com a conta Windows comum de aluno, abrir o atalho apontando para o mesmo `BibliotecaTcc.exe` no servidor com `App\` configurada como somente leitura. Confirmar abertura sem gravar nada em `App\`.
2. **Nomes das estações nos logs:** entrar com o aluno criado na Estação 1 (ou criar outro na Estação 2), realizar uma consulta e confirmar em **Administração > Histórico** (na Estação 1) que os nomes distintos das duas estações aparecem corretamente na coluna **Computador**.
3. **Catálogo somente leitura e concorrência:**
   - Na Estação 2 (conta Windows comum sem escrita em `TCCs\`), clicar em **Atualizar catálogo** e confirmar que funciona sem erros e sem criar arquivos/locks em `TCCs\`.
   - Editar o mesmo TCC em duas estações de forma controlada: confirmar que a primeira gravação vence e a segunda pede atualização do catálogo em vez de sobrescrever silenciosamente.
4. **Arquivamento, Lixeira recuperável e conflitos:**
   - Arquivar um trabalho de teste na Estação 1 e confirmar na Estação 2 (STUDENT) que ele desaparece após **Atualizar catálogo**; restaurar e confirmar retorno.
   - Clicar em **Enviar para Lixeira** (confirmar que não existe exclusão permanente). Verificar criação de `Lixeira\<UUID>\` no mesmo volume com `deletion_info.json`.
   - Testar **Operações interrompidas** e **Relatório de itens antigos** (CSV) na aba **Lixeira**.
   - Restaurar o item pela aba **Lixeira** e conferir que o SHA-256 permanece idêntico.
5. **Integridade ampliada:** abrir **Administração > Integridade**, executar **Verificar problemas no acervo** (com e sem conferência completa de SHA-256) e confirmar detecção sem alteração de arquivos.
6. **Recuperação de senha e limite de tentativas:**
   - Errar a senha 5 vezes seguidas na Estação 2, confirmar espera temporária de 30 s e confirmar que a Estação 1 não é afetada.
   - Na Estação 1 (**Usuários > Gerar código**), gerar código para o aluno de teste; na Estação 2 (**Esqueci minha senha**), resgatar o acesso e confirmar que o mesmo código falha em uma segunda tentativa.
   - Testar também **Senha temporária** (troca obrigatória antes de abrir o catálogo) e **Alterar minha senha**.
7. **Inatividade:** configurar 1 minuto em **Configurações > Preferências compartilhadas**, reiniciar, abrir um documento, aguardar o aviso e verificar o ocultamento automático ao expirar.
8. **Queda de rede controlada:** desconectar brevemente o cabo/Wi-Fi durante atualização do catálogo ou consulta e confirmar que o sistema mantém o catálogo anterior com aviso claro, sem corromper arquivos ou abrir bootstrap indevido.
9. **Desempenho, resolução e DPI:** medir tempo de abertura pela rede, carga do catálogo, busca, abertura de PDF e lote nas máquinas reais; inspecionar layout e legibilidade nas resoluções e escalas reais dos monitores da biblioteca.
10. **Backup e restauração:** realizar cópia de backup da `Library\` e `App\Data\settings.json`, simular restauração de um item ou de `admins.json` em pasta/cenário controlado de teste e validar integridade após restaurar.

---

## 4. Testes físicos de captura no Viewer

Executar durante a consulta de um documento na estação alvo e registrar no checklist:

- [ ] `Print Screen` (tecla física)
- [ ] `Alt + Print Screen`
- [ ] `Win + Shift + S`
- [ ] Ferramenta de Captura (Snipping Tool) — imagem
- [ ] Ferramenta de Captura (Snipping Tool) — gravação de tela (se disponível)
- [ ] Xbox Game Bar / acesso remoto utilizado pela TI (se aplicável)
- [ ] Perda e retorno de foco (Alternar janela com `Alt+Tab` ou clicar fora: página e miniaturas devem ser ocultadas pelo shield imediatamente)

---

## 5. Verificação física de permissões (ACLs) — Contexto de aluno

Executar no Windows Explorer / PowerShell usando a **conta Windows comum dos alunos** (nunca publicar caminhos internos reais):

- **Pasta `App\`:** consegue executar `BibliotecaTcc.exe`? Consegue gravar/alterar `Data\settings.json` ou `_internal\`? *(Esperado: executa, NÃO grava).*
- **Pasta `Library\TCCs\`:** consegue clicar **Atualizar catálogo** no app? Consegue listar e abrir/copiar PDF diretamente pelo Explorer? Consegue criar ou apagar arquivos em `TCCs\`? *(Esperado: atualiza catálogo sem gravar; NÃO cria/apaga; registrar se leitura direta permite copiar PDFs pelo Explorer).*
- **Pasta `Library\Lixeira\`:** aluno consegue listar ou abrir? Está no mesmo volume de `TCCs\`? *(Esperado: NÃO acessa; mesmo volume).*
- **Pasta `Library\Contas\`:** aluno consegue ler `admins.json` para login? Consegue editar, renomear, substituir ou excluir `admins.json` / `admin_recovery.json` / `recovery.json` / `installation.json`? Consegue escrever apenas em `Contas\students\`? *(Se conseguir alterar ou substituir `admins.json`, `admin_recovery.json` ou criar/substituir arquivos na pasta `Contas\`, a fronteira ADMIN está comprometida — NÃO aprovar implantação).*
- **Pasta `Library\Dados\`:** consegue ler? Consegue modificar `courses.json` ou `app_settings.json`? Consegue listar ou acessar `Dados\lotes\` ou `Dados\importacoes-preparo\`? *(Esperado: lê `Dados\`, NÃO modifica; NÃO acessa `lotes\` nem `importacoes-preparo\`).*
- **Pasta `Library\Logs\`:** consegue gravar novo log de sessão? Consegue editar ou apagar arquivo `.jsonl` existente pelo Explorer? *(Registrar exatamente o resultado real).*
- **Pastas administrativas:** aluno consegue abrir, autenticar e consultar com `Entrada/` e `Lixeira/` restritas e `App/`, `TCCs/`, `Dados/` e `admins.json` sem escrita? A inicialização normal não cria essas pastas. Validar as ACLs reais com a TI.

---

## 6. Modelo rápido de registro de campo

*(Para o checklist completo item a item com status inicial `NÃO TESTADO`, utilize [homologacao/CHECKLIST_PRESENCIAL.md](homologacao/CHECKLIST_PRESENCIAL.md).)*

Data: ____/____/______ · Responsável: ____________ · Versão do app: `Biblioteca Fatec 1.0.2` (Build/SHA-256 na Ficha)

| PC (identificação genérica) | Windows (edição/build) | Cenário testado | Resultado | Observação |
|---|---|---|---|---|
| | | Execução via servidor sem Python e `App\` somente leitura | NÃO TESTADO | |
| | | ACLs (`TCCs`, `Contas`, `Dados`, `Logs`, `Lixeira`, `Entrada`) | NÃO TESTADO | |
| | | Importação em lote, `Entrada` e parser com TCCs reais | NÃO TESTADO | |
| | | Viewer, atalhos, marca-d'água e captura de tela | NÃO TESTADO | |
| | | Dois PCs: catálogo, logs, concorrência e queda de rede | NÃO TESTADO | |
| | | Desempenho, resolução/DPI, backup e restauração | NÃO TESTADO | |
