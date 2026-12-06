"""Build helper: write a PyInstaller --version-file from VERSION in launcher.py.

Unsigned exes without a version resource score worse with static-ML antivirus engines.
Usage: py make_version_info.py <out_file>
"""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

TEMPLATE = """VSVersionInfo(
  ffi=FixedFileInfo(filevers={t}, prodvers={t}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'MerlinWarage'),
      StringStruct('FileDescription', 'LlamaRunner - launcher for llama.cpp llama-server and llama-bench'),
      StringStruct('FileVersion', '{s}'),
      StringStruct('InternalName', 'LlamaRunner'),
      StringStruct('LegalCopyright', 'Copyright (c) 2026 MerlinWarage. MIT License.'),
      StringStruct('OriginalFilename', 'LlamaRunner.exe'),
      StringStruct('ProductName', 'LlamaRunner'),
      StringStruct('ProductVersion', '{s}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def main():
    src = (HERE / "launcher.py").read_text(encoding="utf-8")
    m = re.search(r'^VERSION\s*=\s*["\']v?([\d.]+)', src, re.M)
    if not m:
        sys.exit("VERSION not found in launcher.py")
    nums = [int(x) for x in m.group(1).split(".")[:4]]
    nums += [0] * (4 - len(nums))
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "version_info.txt")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(TEMPLATE.format(t=tuple(nums), s=".".join(map(str, nums))), encoding="utf-8")
    print("version file:", out, ".".join(map(str, nums)))


if __name__ == "__main__":
    main()
