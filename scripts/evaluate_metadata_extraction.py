"""Avalia o parser de metadados contra um gabarito MANUAL, sem alterar documentos.

Uso típico (documentos reais ficam fora do Git):

    python scripts/evaluate_metadata_extraction.py TCCs C:/amostras \
        --gabarito avaliacao_local/gabarito.json \
        --detalhado avaliacao_local/relatorio_detalhado.json \
        --agregado avaliacao_local/relatorio_agregado.json

O gabarito identifica cada documento pelo SHA-256 (não pelo nome) e registra,
por campo, o valor lido no documento; ``null`` significa que o campo NÃO existe
no documento e ``"INCERTO"`` que não pôde ser verificado. O resumo é descrito por
(início, fim) para avaliar completude, truncamento e contaminação sem copiar o
texto inteiro.

Estados por campo:
- CORRETO; INCORRETO (valor extraído divergente = falso positivo);
- AUSENTE (existe no documento, mas nada foi extraído = falso negativo);
- NAO_APLICAVEL (não existe e nada foi extraído); INCERTO (não verificável).

Precisão = corretos / valores extraídos avaliáveis.
Cobertura = corretos / campos presentes e avaliáveis.

O relatório agregado não contém títulos, nomes nem trechos: só contagens.
Sem documentos ou sem gabarito, o script informa a limitação e termina com
código 2 — uma avaliação vazia nunca é tratada como sucesso.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FIELDS = ("titulo", "autores", "orientador", "ano", "curso", "resumo", "palavras_chave", "tipo")
ESSENTIAL = ("titulo", "autores", "ano")  # curso vem do operador na importação real
SUPPORTED = {".pdf", ".docx", ".doc"}


def norm(value) -> str:
    text = "".join(c for c in unicodedata.normalize("NFD", str(value or "")) if unicodedata.category(c) != "Mn")
    text = re.sub(r"[^\w]+", " ", text.casefold())
    return " ".join(text.split())


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def empty(value) -> bool:
    return value in (None, "", [])


def compare_text(actual, expected):
    if expected == "INCERTO":
        return "INCERTO", {}
    if expected is None:
        return ("NAO_APLICAVEL" if empty(actual) else "INCORRETO"), {}
    if empty(actual):
        return "AUSENTE", {}
    return ("CORRETO" if norm(actual) == norm(expected) else "INCORRETO"), {}


def compare_list(actual, expected):
    if expected == "INCERTO":
        return "INCERTO", {}
    actual = [item for item in (actual or []) if str(item).strip()]
    if expected is None:
        return ("NAO_APLICAVEL" if not actual else "INCORRETO"), {"extras": len(actual)}
    if not actual:
        return "AUSENTE", {"omitidos": len(expected)}
    got, want = {norm(item) for item in actual}, {norm(item) for item in expected}
    detail = {"extras": len(got - want), "omitidos": len(want - got), "acertos": len(got & want)}
    return ("CORRETO" if got == want else "INCORRETO"), detail


def compare_abstract(actual, expected):
    """expected = [início, fim] do resumo original em português."""
    if expected == "INCERTO":
        return "INCERTO", {}
    if expected is None:
        return ("NAO_APLICAVEL" if empty(actual) else "INCORRETO"), {}
    if empty(actual):
        return "AUSENTE", {}
    text, start, end = norm(actual), norm(expected[0]), norm(expected[1])
    starts, has_end = text.startswith(start), end in text
    extra_after = len(text) - (text.rfind(end) + len(end)) if has_end else 0
    if starts and has_end and extra_after <= 3:
        return "CORRETO", {}
    problem = "truncado" if starts and not has_end else "contaminado" if has_end else "inicio_incorreto"
    return "INCORRETO", {"problema": problem}


COMPARATORS = {"autores": compare_list, "palavras_chave": compare_list, "resumo": compare_abstract}


def extract(path: Path):
    from src.services.metadata_extraction_service import MetadataExtractionService
    service = MetadataExtractionService()
    started = time.perf_counter()
    try:
        result = service.extract(path)
        error = ""
    except Exception as exc:  # documento inválido: registrado, não interrompe
        result, error = {}, f"{type(exc).__name__}: {exc}"
    elapsed = time.perf_counter() - started
    result = dict(result)
    result["tipo"] = result.pop("tipo_documental", "")
    return result, error, elapsed, getattr(service, "last_pages_read", None)


def import_status(result):
    """Status que a importação daria com o curso informado pelo operador."""
    from src.services.tcc_service import requires_review
    simulated = {key: value for key, value in result.items()}
    simulated["tipo_documental"] = simulated.pop("tipo", "")
    simulated["curso"] = "Curso escolhido pelo operador"
    simulated["campos_editados_manual"] = ["curso"]
    return "REVISAO" if requires_review(simulated) else "ATIVO"


def evaluate(files, reference):
    by_hash = {row["sha256"]: row for row in reference.get("documentos", [])}
    rows = []
    for path in files:
        digest = sha256(path)
        expected = by_hash.get(digest)
        result, error, elapsed, pages = extract(path)
        row = {"id": expected["id"] if expected else None, "conjunto": (expected or {}).get("conjunto", ""),
               "arquivo": str(path), "formato": path.suffix.casefold(), "erro": error,
               "tempo_s": round(elapsed, 3), "paginas_lidas": pages, "campos": {}, "extraido": {}}
        if expected is None:
            row["situacao"] = "SEM_GABARITO"
        elif expected.get("invalido"):
            row["situacao"] = "INVALIDO_RECUSADO" if error else "INVALIDO_ACEITO"
        else:
            row["situacao"] = "ACADEMICO" if expected.get("academico") else "NAO_ACADEMICO"
            row["status_importacao"] = "RECUSADO" if error else import_status(result)
            for field in FIELDS:
                truth = expected.get(field) if expected.get("academico") else None
                state, detail = COMPARATORS.get(field, compare_text)(result.get(field), truth)
                row["campos"][field] = {"estado": state, **detail}
                row["extraido"][field] = result.get(field)
        rows.append(row)
    return rows


def aggregate(rows, subset=None):
    selected = [row for row in rows if row["situacao"] in {"ACADEMICO", "NAO_ACADEMICO"}
                and (subset is None or row["conjunto"] == subset)]
    academic = [row for row in selected if row["situacao"] == "ACADEMICO"]
    fields = {}
    for field in FIELDS:
        counts = {state: 0 for state in ("CORRETO", "INCORRETO", "AUSENTE", "NAO_APLICAVEL", "INCERTO")}
        for row in selected:
            counts[row["campos"][field]["estado"]] += 1
        extracted = counts["CORRETO"] + counts["INCORRETO"]
        present = sum(1 for row in academic if row["campos"][field]["estado"] in {"CORRETO", "INCORRETO", "AUSENTE"})
        info = dict(counts, falsos_positivos=counts["INCORRETO"], falsos_negativos=counts["AUSENTE"],
                    precisao=round(counts["CORRETO"] / extracted, 3) if extracted else None,
                    cobertura=round(counts["CORRETO"] / present, 3) if present else None)
        if field in {"autores", "palavras_chave"}:
            info["itens_extras"] = sum(row["campos"][field].get("extras", 0) for row in selected)
            info["itens_omitidos"] = sum(row["campos"][field].get("omitidos", 0) for row in selected)
        if field == "resumo":
            for problem in ("truncado", "contaminado", "inicio_incorreto"):
                info[problem] = sum(row["campos"][field].get("problema") == problem for row in selected)
        fields[field] = info

    def wrong(row, names):
        return any(row["campos"][name]["estado"] == "INCORRETO" for name in names)

    def full(row):
        return all(row["campos"][name]["estado"] in {"CORRETO", "NAO_APLICAVEL", "INCERTO"} for name in FIELDS)

    active = [row for row in academic if row.get("status_importacao") == "ATIVO"]
    return {
        "documentos_avaliados": len(selected), "academicos": len(academic),
        "nao_academicos": len(selected) - len(academic),
        "campos": fields,
        "totalmente_corretos": sum(full(row) for row in academic),
        "essenciais_corretos": sum(all(row["campos"][n]["estado"] in {"CORRETO", "NAO_APLICAVEL"} for n in ESSENTIAL) for row in academic),
        "integrados_automaticamente": len(active),
        "encaminhados_revisao": sum(row.get("status_importacao") == "REVISAO" for row in academic),
        "integrados_com_essencial_incorreto": sum(wrong(row, ESSENTIAL) for row in active),
        "integrados_com_algum_campo_incorreto": sum(wrong(row, FIELDS) for row in active),
        "nao_academicos_integrados": sum(row.get("status_importacao") == "ATIVO" for row in selected if row["situacao"] == "NAO_ACADEMICO"),
        "tempo_total_s": round(sum(row["tempo_s"] for row in selected), 3),
        "tempo_max_s": max((row["tempo_s"] for row in selected), default=0),
    }


def print_table(title, summary):
    print(f"\n== {title}: {summary['documentos_avaliados']} documentos "
          f"({summary['academicos']} acadêmicos, {summary['nao_academicos']} não acadêmicos)")
    print(f"{'campo':<15}{'certo':>6}{'errado':>7}{'ausente':>8}{'n/a':>5}{'precisão':>10}{'cobertura':>10}")
    for field, info in summary["campos"].items():
        pct = lambda value: "—" if value is None else f"{value:.0%}"
        print(f"{field:<15}{info['CORRETO']:>6}{info['INCORRETO']:>7}{info['AUSENTE']:>8}{info['NAO_APLICAVEL']:>5}"
              f"{pct(info['precisao']):>10}{pct(info['cobertura']):>10}")
    for key in ("totalmente_corretos", "essenciais_corretos", "integrados_automaticamente", "encaminhados_revisao",
                "integrados_com_essencial_incorreto", "integrados_com_algum_campo_incorreto",
                "nao_academicos_integrados", "tempo_total_s", "tempo_max_s"):
        print(f"{key}: {summary[key]}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pastas", nargs="*", type=Path, help="pastas com documentos (leitura recursiva)")
    parser.add_argument("--gabarito", type=Path, required=False)
    parser.add_argument("--detalhado", type=Path, help="relatório LOCAL com valores extraídos (não publicar)")
    parser.add_argument("--agregado", type=Path, help="relatório anonimizado (somente contagens)")
    parser.add_argument("--comparar", type=Path, help="relatório agregado anterior para comparação")
    args = parser.parse_args(argv)
    files = sorted({path for folder in args.pastas if folder.exists() for path in folder.rglob("*")
                    if path.is_file() and path.suffix.casefold() in SUPPORTED}, key=lambda p: str(p).casefold())
    if not files:
        print("LIMITAÇÃO: nenhum documento encontrado; nada foi avaliado.")
        return 2
    if not args.gabarito or not args.gabarito.exists():
        print("LIMITAÇÃO: gabarito manual ausente; sem gabarito não há métrica de acerto.")
        return 2
    reference = json.loads(args.gabarito.read_text(encoding="utf-8"))
    rows = evaluate(files, reference)
    missing = sum(row["situacao"] == "SEM_GABARITO" for row in rows)
    invalid = [row for row in rows if row["situacao"].startswith("INVALIDO")]
    summary = {"geral": aggregate(rows), "desenvolvimento": aggregate(rows, "dev"), "avaliacao_final": aggregate(rows, "aval"),
               "arquivos": len(rows), "sem_gabarito": missing,
               "invalidos_recusados": sum(row["situacao"] == "INVALIDO_RECUSADO" for row in invalid),
               "invalidos_aceitos": sum(row["situacao"] == "INVALIDO_ACEITO" for row in invalid),
               "formatos": {ext: sum(row["formato"] == ext for row in rows) for ext in sorted({row["formato"] for row in rows})}}
    print(f"Arquivos: {len(rows)}; sem gabarito: {missing}; inválidos recusados: {summary['invalidos_recusados']}/{len(invalid)}")
    for name in ("geral", "desenvolvimento", "avaliacao_final"):
        if summary[name]["documentos_avaliados"]:
            print_table(name, summary[name])
    if args.comparar and args.comparar.exists():
        before = json.loads(args.comparar.read_text(encoding="utf-8"))["geral"]["campos"]
        print("\n== Comparação (precisão/cobertura antes → depois)")
        for field, info in summary["geral"]["campos"].items():
            old = before.get(field, {})
            print(f"{field:<15} {old.get('precisao')} → {info['precisao']} | {old.get('cobertura')} → {info['cobertura']}")
    if args.detalhado:
        args.detalhado.write_text(json.dumps(rows, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    if args.agregado:
        args.agregado.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    if not summary["geral"]["academicos"]:
        print("LIMITAÇÃO: nenhum documento acadêmico avaliado.")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
