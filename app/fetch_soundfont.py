"""Download the Salamander Grand Piano SF2 once into the soundfonts volume.

Streams the .tar.xz and extracts only the .sf2 member, so nothing but the SoundFont lands on disk.
Exits 0 immediately when the SoundFont is already present.
"""

import sys
import tarfile
import urllib.request

from .config import SOUNDFONT, SOUNDFONT_URL


def main() -> int:
    if SOUNDFONT.is_file() and SOUNDFONT.stat().st_size > 1_000_000:
        print(f"SoundFont ready: {SOUNDFONT} ({SOUNDFONT.stat().st_size / 1e6:.0f} MB)")
        return 0
    if not SOUNDFONT_URL.startswith(("https://", "http://")):
        print(f"SOUNDFONT_URL must use http(s): {SOUNDFONT_URL}", file=sys.stderr)
        return 2
    SOUNDFONT.parent.mkdir(parents=True, exist_ok=True)
    part = SOUNDFONT.with_suffix(".sf2.part")
    print(f"Downloading {SOUNDFONT_URL}\n(about 310 MB, one time only)", flush=True)
    req = urllib.request.Request(SOUNDFONT_URL, headers={"User-Agent": "sheet-piano/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            if SOUNDFONT_URL.endswith(".sf2"):
                with open(part, "wb") as fh:
                    while chunk := resp.read(1 << 20):
                        fh.write(chunk)
            else:
                with tarfile.open(fileobj=resp, mode="r|*") as tar:
                    for member in tar:
                        if member.isfile() and member.name.lower().endswith(".sf2"):
                            src = tar.extractfile(member)
                            assert src is not None
                            done = 0
                            with open(part, "wb") as fh:
                                while chunk := src.read(1 << 20):
                                    fh.write(chunk)
                                    done += len(chunk)
                                    if done % (100 << 20) < (1 << 20):
                                        print(f"  {done / 1e6:.0f} / {member.size / 1e6:.0f} MB", flush=True)
                            break
                    else:
                        part.unlink(missing_ok=True)
                        print("No .sf2 file found in the archive.", file=sys.stderr)
                        return 1
        part.replace(SOUNDFONT)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    print(f"SoundFont ready: {SOUNDFONT} ({SOUNDFONT.stat().st_size / 1e6:.0f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
