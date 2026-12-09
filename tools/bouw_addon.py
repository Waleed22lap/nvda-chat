"""Bouwt nvdaChat-<versie>.nvda-addon uit de map addon (met geluiden en vertalingen)."""
import os
import re
import subprocess
import sys
import zipfile

HIER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(HIER)
subprocess.check_call([sys.executable, "tools/maak_geluiden.py", "addon/globalPlugins/nvdaChat/geluiden"])
subprocess.check_call([sys.executable, "i18n/bouw.py"])
versie = re.search(r"^version\s*=\s*(\S+)", open("addon/manifest.ini", encoding="utf-8").read(), re.M).group(1)
uit = "nvdaChat-%s.nvda-addon" % versie
with zipfile.ZipFile(uit, "w", zipfile.ZIP_DEFLATED) as z:
    for map_, _, bestanden in os.walk("addon"):
        if "__pycache__" in map_:
            continue
        for b in sorted(bestanden):
            if b.endswith(".po"):
                continue
            pad = os.path.join(map_, b)
            z.write(pad, os.path.relpath(pad, "addon"))
print(uit)
with open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a") as f:
    f.write("versie=%s\nbestand=%s\n" % (versie, uit))
