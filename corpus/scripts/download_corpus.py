"""Descarga las fuentes oficiales del corpus y registra su hash en corpus/manifest.json."""
import hashlib
import json
from datetime import date
from pathlib import Path

import httpx

FUENTES = {
    "nom-004-ssa3-2012": "https://dof.gob.mx/normasOficiales/4909/SALUD/SALUD.html",
    "nom-005-ssa3-2018": "https://dof.gob.mx/normasOficiales/8305/salud11_C/salud11_C.html",
    "nom-087-semarnat-ssa1-2002": "https://dof.gob.mx/nota_detalle.php?codigo=704675&fecha=17/02/2003",
    # Verifica esta URL en gob.mx antes de correr el script
    #"cofepris-05-036": "https://www.gob.mx/tramites/ficha/aviso-de-funcionamiento-y-de-responsable-sanitario-del-establecimiento-de-servicios-de-salud-a-la-cofepris/COFEPRIS787",
}

RAW = Path("corpus/raw")
MANIFEST = Path("corpus/manifest.json")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "es-MX,es;q=0.9",
}


def main() -> None:
    RAW.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for nombre, url in FUENTES.items():
        try:
            resp = httpx.get(url, headers=HEADERS, follow_redirects=True, timeout=60)
            resp.raise_for_status()
        except httpx.HTTPError as e:
            print(f"FALLÓ {nombre}: {type(e).__name__}: {e}")
            continue
        ext = "pdf" if url.lower().endswith(".pdf") else "html"
        (RAW / f"{nombre}.{ext}").write_bytes(resp.content)
        manifest[nombre] = {
            "url": url,
            "descargado": date.today().isoformat(),
            "sha256": hashlib.sha256(resp.content).hexdigest(),
        }
        print(f"OK {nombre}")
    MANIFEST.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

if __name__ == "__main__":
    main()