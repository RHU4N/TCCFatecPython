# Documentação técnica

Referência: versão 1.0.2, build `da9d8fd`, em que o aluno não informa curso no cadastro. Revisão documental 1.1, de 03/12/2026. Autor: Rhuan Santana da Silva, estágio supervisionado na Fatec Cotia.

**Atualização de licenciamento (03/12/2026):** o código autoral adota [AGPL-3.0-or-later](../../LICENSE). O PDF e os capítulos LaTeX foram atualizados na revisão 1.1 para registrar a licença e a publicação; o conteúdo técnico é o da revisão de entrega de 02/12. Consulte a [situação atual](../LICENCAS_FATEC.md) e o [guia de continuidade](../CONTINUIDADE.md).

| Documento | Arquivos |
| --- | --- |
| Documentação técnica (39 páginas) | [PDF](Documentacao_Tecnica.pdf) · [fonte LaTeX](artefatos.tex) · [capítulos](capitulos) · [referências](referencias.bib) |
| Guia técnico | [GUIA_TECNICO.md](GUIA_TECNICO.md) |
| Continuidade | [CONTINUIDADE.md](../CONTINUIDADE.md) |
| Manuais da biblioteca, da TI e do estudante | [docs/manuais](../manuais/README.md) |

## Capítulos

| Arquivo | Assunto |
| --- | --- |
| [01-contexto](capitulos/01-contexto.tex) | Contexto, finalidade e requisitos |
| [02-arquitetura](capitulos/02-arquitetura.tex) | Arquitetura e organização do código |
| [03-dados](capitulos/03-dados.tex) | Persistência e contratos de dados |
| [04-autenticacao](capitulos/04-autenticacao.tex) | Inicialização, autenticação e sessão |
| [05-acervo](capitulos/05-acervo.tex) | Catálogo e ciclo de vida do acervo |
| [06-parser](capitulos/06-parser.tex) | Extração de metadados e revisão humana |
| [07-visualizador](capitulos/07-visualizador.tex) | Visualizador, DOCX e processamento de documentos |
| [08-concorrencia](capitulos/08-concorrencia.tex) | Concorrência, consistência e recuperação de falhas |
| [09-logs-seguranca](capitulos/09-logs-seguranca.tex) | Histórico, segurança e privacidade |
| [10-implantacao](capitulos/10-implantacao.tex) | Implantação em Windows e rede SMB |
| [11-manutencao](capitulos/11-manutencao.tex) | Desenvolvimento, build e manutenção |
| [12-validacao](capitulos/12-validacao.tex) | Qualidade, testes e resultados da candidata |
| [13-continuidade](capitulos/13-continuidade.tex) | Licenciamento, continuidade e entrega técnica |

## Compilar

Nesta pasta, com MiKTeX ou TeX Live:

```sh
latexmk -pdf artefatos.tex
```

A compilação gera `artefatos.pdf`. Para atualizar a versão publicada, renomeie-o para `Documentacao_Tecnica.pdf`. Sem `latexmk`, use `pdflatex`, `bibtex` e `pdflatex` duas vezes. O `artefatos.bbl` versionado permite compilar sem regenerar a bibliografia. Os diagramas são TikZ, editáveis no próprio capítulo.

O leiaute segue o [template Fatec](https://github.com/RHU4N/template-Fatec/tree/89aaf83eb8b93bd2ed3c1140cb7a83b5d01e04db), sob licença MIT. Preserve a atribuição em [LICENSE-template.txt](LICENSE-template.txt) e os logotipos originais em [imgs/base](imgs/base). O uso das marcas institucionais depende de aprovação da Fatec.

As referências bibliográficas apontam para o ramo `main` do repositório. A matriz de funcionalidades citada no capítulo 1 é registro interno e não está no repositório.

### Capturas no PDF

A macro `\screen{arquivo.png}{legenda}{rótulo}` inclui `imgs/telas/arquivo.png` quando o arquivo existe; sem ele, nada é inserido. Esta revisão não tem capturas no PDF: as figuras são diagramas. Para incluir, copie para `imgs/telas` uma imagem do índice abaixo, com o nome esperado pelo capítulo:

| Nome em `imgs/telas` | Origem sugerida |
| --- | --- |
| `configuracao-inicial.png` | `configuracao-inicial/02-teste-de-acesso-e-estrutura.png` |
| `primeiro-admin.png` | `configuracao-inicial/07-primeiro-administrador.png` |
| `login-aluno.png` | `validacao-final/03-login.png` |
| `catalogo.png` | `validacao-final/09-catalogo-aluno.png` |
| `filtros.png` | `validacao-final/10-pesquisa-e-filtros.png` |
| `importacao.png` | `validacao-final/23-importacao.png` |
| `revisao-lista.png`, `revisao-detalhe.png` | `ajustes-finais/revisao-lista.png`, `ajustes-finais/revisao-detalhe.png` |
| `visualizador.png` | `validacao-final/12-visualizador.png` |
| `docx-preview.png` | `ajustes-finais/docx-lo.png` |
| `historico.png` | `validacao-final/17-administracao-historico.png` |
| `configuracoes.png` | `configuracao-inicial/09-administracao-configuracoes.png` |

As origens ficam em `docs/homologacao/evidencias/`. Antes de incluir, confira que a imagem corresponde à versão e não mostra chave de recuperação, caminho, computador, RA, e-mail ou título reais.

## Índice de capturas

As capturas foram feitas no aplicativo com dados sintéticos, conforme os relatórios. São evidências históricas, não da implantação real. Não use a captura antiga de Primeiro acesso para ensinar o cadastro da da9d8fd: ela pode mostrar o campo curso removido. Não publique chaves, caminhos ou dados pessoais; as marcas dependem de autorização. Reutilize as imagens nos locais de origem. Para os fluxos alterados na candidata **06fd5e6**, prefira as capturas em `ajustes-finais`. O conjunto `validacao-final` documenta a candidata anterior e inclui telas que continuaram iguais. Confira a tela correspondente à versão escolhida antes de diagramar os manuais. [Validação final](../homologacao/VALIDACAO_FINAL_CANDIDATA.md#19-evidências-para-documentação) · [Ajustes finais](../homologacao/AJUSTES_FINAIS_DOCX_PARSER_REVISAO.md).

| Uso | Capturas |
| --- | --- |
| Primeiro acesso, login, recuperação e troca de senha | [Login](../homologacao/evidencias/validacao-final/03-login.png), [primeiro acesso](../homologacao/evidencias/validacao-final/04-primeiro-acesso.png), [recuperação estudantil](../homologacao/evidencias/validacao-final/06-recuperacao-de-senha.png), [troca de senha](../homologacao/evidencias/validacao-final/08-alterar-senha.png). |
| Catálogo do estudante, busca e visualizador | [Catálogo](../homologacao/evidencias/validacao-final/09-catalogo-aluno.png), [filtros](../homologacao/evidencias/validacao-final/10-pesquisa-e-filtros.png), [sugestões](../homologacao/evidencias/validacao-final/10c-sugestoes-do-filtro.png), [visualizador](../homologacao/evidencias/validacao-final/12-visualizador.png) e [proteção de captura](../homologacao/evidencias/validacao-final/13-visualizador-protegido.png). |
| Catálogo administrativo e importação | [Catálogo](../homologacao/evidencias/validacao-final/11-catalogo-administrador.png), [importação](../homologacao/evidencias/validacao-final/23-importacao.png) e [resultado da importação](../homologacao/evidencias/validacao-final/24-importacao-concluida.png). |
| Central de Revisão | [Lista](../homologacao/evidencias/ajustes-finais/revisao-lista.png), [motivos e campos](../homologacao/evidencias/ajustes-finais/revisao-detalhe.png) e [1024 × 768 a 150%](../homologacao/evidencias/ajustes-finais/revisao-1024x768-150.png). |
| Administração, acervo e usuários | [Acervo](../homologacao/evidencias/validacao-final/14-administracao-acervo.png), [integridade](../homologacao/evidencias/validacao-final/15-administracao-integridade.png), [usuários](../homologacao/evidencias/validacao-final/16-administracao-usuarios.png), [histórico](../homologacao/evidencias/validacao-final/17-administracao-historico.png), [Lixeira](../homologacao/evidencias/validacao-final/19-administracao-lixeira.png) e [cursos](../homologacao/evidencias/validacao-final/20-administracao-cursos.png). |
| Implantação e suporte | [Configuração inicial](../homologacao/evidencias/validacao-final/01-configuracao-inicial.png), [configurações](../homologacao/evidencias/validacao-final/18-administracao-configuracoes.png), [diagnóstico](../homologacao/evidencias/validacao-final/21-diagnostico.png), [ajuda](../homologacao/evidencias/validacao-final/26-ajuda.png) e [sobre](../homologacao/evidencias/validacao-final/27-sobre.png). |
| Configuração inicial e mudança da pasta (telas novas, caminhos fictícios) | [Seleção da pasta](../homologacao/evidencias/configuracao-inicial/01-selecao-da-pasta.png), [teste de acesso e estrutura](../homologacao/evidencias/configuracao-inicial/02-teste-de-acesso-e-estrutura.png), [confirmação](../homologacao/evidencias/configuracao-inicial/03-confirmacao.png), [destino recusado](../homologacao/evidencias/configuracao-inicial/04-destino-recusado.png), [1024 × 768 a 150%](../homologacao/evidencias/configuracao-inicial/05-tela-1024x768-150.png), [recuperação do endereço](../homologacao/evidencias/configuracao-inicial/06-recuperacao-do-endereco.png), [primeiro administrador](../homologacao/evidencias/configuracao-inicial/07-primeiro-administrador.png), [chave fictícia](../homologacao/evidencias/configuracao-inicial/08-chave-de-recuperacao-ficticia.png), [configurações](../homologacao/evidencias/configuracao-inicial/09-administracao-configuracoes.png) e [alteração da pasta](../homologacao/evidencias/configuracao-inicial/10-alteracao-da-pasta.png). |
| Fidelidade do DOCX | [Referência do Word](../homologacao/evidencias/ajustes-finais/docx-word.png), [PDF derivado](../homologacao/evidencias/ajustes-finais/docx-lo.png) e [leitor simplificado](../homologacao/evidencias/ajustes-finais/docx-leitor.png). |

Antes de publicar qualquer imagem, confira a proveniência, as marcas institucionais, a marca-d'água e os dados visíveis. Para ensinar recuperação, use uma imagem com a chave ocultada ou um exemplo gráfico, ainda que o ambiente de origem seja descartável. O [relatório de continuidade](../homologacao/MANUTENCAO_E_CONTINUIDADE.md) registra a situação da auditoria.
