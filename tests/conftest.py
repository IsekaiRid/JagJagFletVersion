import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

# data uji di folder sementara supaya data asli tidak berubah
_tmp = tempfile.mkdtemp(prefix="jagjag_test_")
for f in (ROOT / "data").glob("*.json"):
    shutil.copy(f, _tmp)
os.environ["FLET_APP_STORAGE_DATA"] = _tmp
