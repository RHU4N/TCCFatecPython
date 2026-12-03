"""Inventário administrativo em CSV, a partir de uma leitura completa do acervo."""
import csv
import os
import tempfile
from pathlib import Path

from src.models.tcc import course_label
from src.services.spreadsheet import spreadsheet_text
from src.storage.path_safety import reject_links
from src.storage.shared_file import retry_sharing_violation


FIELDS = ("Código", "Título", "Autores", "Orientador", "Curso", "Ano", "Resumo", "Palavras-chave",
          "Tipo documental", "Situação", "Data de cadastro (UTC)", "Data de atualização (UTC)")
STATUSES = {"ATIVO": "Disponível", "REVISAO": "Revisão pendente", "ARQUIVADO": "Arquivado"}


def export_inventory(service, session, target, predicate=None):
    """Grava o inventário fora da biblioteca e devolve a quantidade de linhas.

    Recusa-se a exportar com registros ilegíveis: um inventário parcial pareceria
    completo. ``predicate`` é o filtro da tela.
    """
    if getattr(session, "role", "") != "ADMIN":
        raise PermissionError("Esta ação exige perfil de administrador.")
    target = reject_links(Path(target).absolute())
    library = service.storage.root.parent.resolve()
    if target.resolve().is_relative_to(library) or target.suffix.casefold() != ".csv":
        raise ValueError("Escolha um arquivo CSV fora da pasta compartilhada da biblioteca.")
    records = service.refresh()
    if service.invalid_records:
        raise ValueError("Há registros ilegíveis. Confira a aba Integridade antes de exportar o inventário.")
    count = 0
    with tempfile.TemporaryDirectory(prefix="inventario-", dir=target.parent) as directory:
        staged = Path(directory) / "inventario.csv"
        with staged.open("w", encoding="utf-8-sig", newline="") as output:
            writer = csv.writer(output, delimiter=";")
            writer.writerow(FIELDS)
            for item in records:
                if predicate and not predicate(item):
                    continue
                values = (item.id, item.titulo, " | ".join(item.autores), item.orientador, course_label(item), item.ano,
                          item.resumo, " | ".join(item.palavras_chave), item.tipo_documental,
                          STATUSES.get(item.status, item.status), item.importado_em, item.atualizado_em)
                writer.writerow(map(spreadsheet_text, values))
                count += 1
            output.flush()
            os.fsync(output.fileno())
        retry_sharing_violation(lambda: os.replace(staged, target))
    return count
