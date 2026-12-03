# A análise mantém QtTest para os smokes e o runtime necessário a PDF/DOCX.
import os
from pathlib import Path

from scripts.fatec_package import prune_analysis

root = Path(os.environ["FATEC_BUILD_ROOT"])
work = Path(os.environ["FATEC_BUILD_WORK"])
a = Analysis(
    [str(root / "src" / "main.py")],
    pathex=[str(root)],
    datas=[
        (str(root / "src" / "ui" / "assets"), "src/ui/assets"),
        (str(work / "_build_info.json"), "src"),
    ],
    hiddenimports=["docx", "src.services.document_runtime", "scripts.backup_library"],
    excludes=["pymupdf.layout", "pymupdf.pymupdf4llm", "pymupdf4llm", "onnxruntime"],
)
prune_analysis(a, work / "selecao.json")
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="BibliotecaTcc", console=False,
          upx=False, version=str(work / "win-version.txt"))
bundle = COLLECT(exe, a.binaries, a.datas, upx=False, name="BibliotecaTcc")
