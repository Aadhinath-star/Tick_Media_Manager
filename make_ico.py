from pathlib import Path
import sys

icon_path = Path(__file__).resolve().parent / "AppIcon.ico"
if not icon_path.is_file():
    print(f"[ERROR] AppIcon.ico not found: {icon_path}")
    sys.exit(1)

try:
    from PIL import Image
    with Image.open(icon_path) as icon:
        if icon.format != "ICO":
            raise ValueError(f"Expected ICO, got {icon.format!r}")
        print(f"[OK] Using supplied icon: {icon_path.name}")
except ImportError:
    print("[OK] AppIcon.ico exists; skipping optional Pillow validation.")
except Exception as exc:
    print(f"[ERROR] Invalid AppIcon.ico: {exc}")
    sys.exit(1)
