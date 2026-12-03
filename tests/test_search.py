from src.models.tcc import Tcc
from src.services.search_service import search
def test_partial_case_and_accents():
    t=Tcc(id="1",titulo="Gestão de Projetos",autores=["Ana"],curso="ADS",orientador="João",ano="2025",palavras_chave=["redes", "Segurança"],resumo="Automação industrial",tipo_documental="Artigo")
    assert search([t],"gestao") == [t]
    assert search([t],"ANA") == [t]
    assert search([t],"automacao") == [t]
    assert search([t],"ads") == [t]
    assert search([t],"ARTIGO") == [t]
    assert search([t],"ana") == [t]
    assert search([t],"ADS") == [t]
    assert search([t],"seguranca") == [t]
    assert search([t],"joao") == [t]
    assert search([t],"2025") == [t]
    assert search([t],"redes") == [t]
def test_search_by_code_keeps_status_and_combined_filters():
    from src.models.tcc import Tcc
    from src.services.search_service import search
    active = Tcc(id="code-unique-001", titulo="Título sem código", curso="ADS")
    archived = Tcc(id="code-unique-002", titulo="Outro", curso="GE", status="ARQUIVADO")
    assert search([active, archived], text="CODE-UNIQUE-001", curso="ADS") == [active]
    assert search([active, archived], text="code-unique-001", curso="GE") == []
    assert search([active, archived], text=archived.id) == []
