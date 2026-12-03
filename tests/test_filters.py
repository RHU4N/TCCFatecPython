from src.models.tcc import Tcc
from src.services.search_service import search
def test_combined_filters():
    a=Tcc(id="a",titulo="A",curso="ADS",palavras_chave=["Gestão", "IA"],ano="2023",orientador="João",tipo_documental="TCC")
    b=Tcc(id="b",titulo="B",curso="ADS",palavras_chave=["IA", "Python"],ano="2024",orientador="Maria")
    assert search([a,b],curso="ADS",ano="2023") == [a]
    assert search([a,b],palavra_chave="python",orientador="Maria") == [b]
    assert search([a,b],tipo_documental="TCC",ano="2023") == [a]
    assert search([a,b], curso="ADS") == [a,b]
    assert search([a,b], palavra_chave="ia") == [a,b]
    assert search([a,b], curso="ads", palavra_chave="gestao", ano="2023", orientador="JOAO") == [a]
    assert search([a,b], ano="2024") == [b]
    assert search([a,b], orientador="João") == [a]
