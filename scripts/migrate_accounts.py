"""Review legacy accounts and explicitly authorize the administrative trust store."""

# O texto acima é a descrição pública de --help. O script separa a revisão do
# cadastro legado da confirmação explícita dos administradores da instalação.
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.services.account_migration import legacy_account_plan, migrate_legacy_accounts
from src.services.library_paths import LibraryPaths
from src.services.log_service import LogService
from src.services.user_repository import UserRepository


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library-root", required=True)
    parser.add_argument("--admin-id", action="append", default=[])
    parser.add_argument("--expected-sha256")
    parser.add_argument("--confirm", choices=["MIGRAR_CONTAS"])
    args = parser.parse_args()
    paths = LibraryPaths(args.library_root)
    repository = UserRepository(paths.users_path, paths.courses_path)
    try:
        if args.confirm:
            result = migrate_legacy_accounts(repository, args.admin_id, args.expected_sha256, args.confirm)
            if not LogService(paths.logs_root).event("ACCOUNTS_MIGRATED", details=json.dumps(result)):
                print("Migração concluída, mas não foi possível registrar o evento de auditoria.", file=sys.stderr)
        else:
            result = legacy_account_plan(repository)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
