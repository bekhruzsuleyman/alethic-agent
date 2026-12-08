"""Writes deploy/buildinfo.cs so the Windows installer shows the same version as the program (src/alethic/__init__.py)."""
import re

version = re.search(r'__version__ = "(.+?)"', open("src/alethic/__init__.py", encoding="utf-8").read()).group(1)
with open("deploy/buildinfo.cs", "w", encoding="utf-8", newline="\r\n") as f:
    f.write('static class BuildInfo\n{\n    public const string Version = "%s";\n}\n' % version)
print("installer version", version)
