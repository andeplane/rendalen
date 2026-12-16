"""Stage a standalone CDF Toolkit module. Does not contact CDF or copy credentials."""
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "tmp" / "rendalen" / "functions"
FUNCTION = MODULE / "rendalen-publisher"

if __name__ == "__main__":
    FUNCTION.mkdir(parents=True, exist_ok=True)
    for name in ("rendalen.Function.yaml", "rendalen.Schedule.yaml"):
        shutil.copyfile(ROOT / "ops" / name, MODULE / name)
    shutil.copyfile(ROOT / "scripts/fetch_sensor_data.py", FUNCTION / "handler.py")
    shutil.copyfile(ROOT / "scripts/requirements.txt", FUNCTION / "requirements.txt")
    print(f"Staged {MODULE.parent}")
