import glob
import os
import runpy
import sys

# Marca el proceso como app espejo independiente
os.environ["MODO_ESPEJO_EVAP"] = "1"

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
FRONTEND_DIR = os.path.join(ROOT_DIR, "frontend")
PAGES_DIR = os.path.join(FRONTEND_DIR, "pages")

if FRONTEND_DIR not in sys.path:
    sys.path.insert(0, FRONTEND_DIR)

matches = glob.glob(os.path.join(PAGES_DIR, "07_*Evaporacion.py"))
if not matches:
    raise FileNotFoundError(f"No se encontró 07_*Evaporacion.py en {PAGES_DIR}")

runpy.run_path(matches[0], run_name="__main__")
