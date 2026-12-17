"""Coleta explícita de uma partição diária. Não presume a publicação histórica."""

import hashlib
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from .prices import parse_cotahist


def collect(day: date, local: Path) -> tuple[Path, str, int]:
    name = f"COTAHIST_D{day:%d%m%Y}.ZIP"
    url = "https://bvmf.bmfbovespa.com.br/InstDados/SerHist/" + name
    folder = local / "downloads"
    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder) as tmp:
        archive = Path(tmp) / name
        digest = hashlib.sha256()
        with urlopen(url, timeout=20) as response, archive.open("wb") as stream:
            while chunk := response.read(65536):
                if stream.tell() + len(chunk) > 64 * 1024 * 1024:
                    raise ValueError("ZIP diário excede 64 MiB")
                digest.update(chunk)
                stream.write(chunk)
        count = 0
        for quote in parse_cotahist(archive):
            if quote.trade_date != day:
                raise ValueError(f"Data inesperada no COTAHIST de {day}")
            count += 1
        if not count:
            raise ValueError("Nenhuma cotação à vista em lote-padrão")
        target = folder / digest.hexdigest() / name
        target.parent.mkdir(exist_ok=True)
        archive.replace(target)
        return target, digest.hexdigest(), count
