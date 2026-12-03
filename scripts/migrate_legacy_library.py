"""Copia uma biblioteca no formato antigo para uma LibraryRoot nova, sem alterar a origem."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.services.legacy_migration import apply_migration, detect_legacy_library


def main() -> int:
    parser = argparse.ArgumentParser(description="Detecta e copia uma biblioteca legada para LibraryRoot.")
    parser.add_argument("--source", required=True, help="Raiz da instalação/estrutura antiga")
    parser.add_argument("--library-root", required=True, help="Nova pasta raiz do sistema")
    parser.add_argument("--apply", action="store_true", help="Executa a cópia; sem esta opção é apenas dry-run")
    parser.add_argument("--confirm", help="Para aplicar, informe exatamente COPIAR")
    args = parser.parse_args()

    plan = detect_legacy_library(args.source, args.library_root)
    print("DRY RUN - nenhuma origem será apagada" if not args.apply else "PLANO DE MIGRAÇÃO")
    print(f"TCCs encontrados: {len(plan.tccs)}")
    for item in plan.tccs:
        print(f"  TCC: {item.source_directory} -> {item.destination_directory}")
    for item in plan.files:
        print(f"  {item.kind}: {item.source} -> {item.destination}")
    for warning in plan.warnings:
        print(f"  AVISO: {warning}")

    if not args.apply:
        print("Use --apply --confirm COPIAR somente após revisar este plano.")
        return 0
    if args.confirm != "COPIAR":
        parser.error("a migração real exige --confirm COPIAR")
    apply_migration(plan)
    print("Migração copiada e validada. A origem foi preservada.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
