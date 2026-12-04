"""
Monitor CAMEX - converte as buscas do gov.br (RSS 1.0 com datas fora do padrao)
em um unico feed RSS 2.0 valido, que o conector RSS do Power Automate consegue ler.

Saidas (pasta docs/):
  feed.xml    -> feed RSS 2.0 com os itens de Deliberacoes e Agenda
  status.txt  -> muda uma vez por semana, para o repositorio nao ficar "inativo"
"""

import datetime as dt
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import format_datetime
from pathlib import Path

FONTES = [
    {
        "pagina": "Deliberações",
        "url": "https://www.gov.br/mdic/pt-br/search_rss?Title=Delibera*"
               "&portal_type=Document&sort_on=effective&sort_order=reverse",
        "pasta": "/camex/outros-documentos/deliberacoes/",
        "link_pagina": "https://www.gov.br/mdic/pt-br/assuntos/camex/outros-documentos/deliberacoes",
    },
    {
        "pagina": "Agenda",
        "url": "https://www.gov.br/mdic/pt-br/search_rss?Title=Agenda%20Gecex"
               "&portal_type=Document&sort_on=modified&sort_order=reverse",
        "pasta": "/camex/outros-documentos/agenda/",
        "link_pagina": "https://www.gov.br/mdic/pt-br/assuntos/camex/outros-documentos/agenda",
    },
]

NS = {
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rss": "http://purl.org/rss/1.0/",
    "dc": "http://purl.org/dc/elements/1.1/",
}

SAIDA = Path(__file__).parent / "docs"
BRASILIA = dt.timezone(dt.timedelta(hours=-3))


def baixar(url: str, tentativas: int = 3) -> bytes:
    erro = None
    for i in range(tentativas):
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "Mozilla/5.0 (monitor-camex; +https://github.com)"},
            )
            with urllib.request.urlopen(req, timeout=40) as resp:
                return resp.read()
        except Exception as e:  # noqa: BLE001
            erro = e
            time.sleep(10 * (i + 1))
    raise RuntimeError(f"Falha ao baixar {url}: {erro}")


def ler_data(texto: str) -> dt.datetime | None:
    """Aceita '2026/11/26 19:34:00 GMT-3', '2026/11/26 19:34:00.123 GMT-3' e ISO 8601."""
    if not texto:
        return None
    texto = texto.strip()
    m = re.match(
        r"(\d{4})[/-](\d{2})[/-](\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?\s*"
        r"(?:GMT([+-]\d{1,2})(?::?(\d{2}))?|Z|([+-]\d{2}):?(\d{2}))?$",
        texto,
    )
    if not m:
        return None
    ano, mes, dia, h, mi, s = (int(x) if x else 0 for x in m.groups()[:6])
    if m.group(7):  # GMT-3
        horas = int(m.group(7))
        minutos = int(m.group(8) or 0) * (1 if horas >= 0 else -1)
        tz = dt.timezone(dt.timedelta(hours=horas, minutes=minutos))
    elif m.group(9):  # -03:00
        horas = int(m.group(9))
        minutos = int(m.group(10)) * (1 if horas >= 0 else -1)
        tz = dt.timezone(dt.timedelta(hours=horas, minutes=minutos))
    else:  # 'Z' ou sem fuso: trata como UTC
        tz = dt.timezone.utc
    return dt.datetime(ano, mes, dia, h, mi, s, tzinfo=tz)


def ler_fonte(fonte: dict) -> list[dict]:
    raiz = ET.fromstring(baixar(fonte["url"]))
    itens = []
    for item in raiz.findall("rss:item", NS):
        link = (item.findtext("rss:link", default="", namespaces=NS) or "").strip()
        if fonte["pasta"] not in link:
            continue
        titulo = (item.findtext("rss:title", default="", namespaces=NS) or "").strip()
        data = ler_data(item.findtext("dc:date", default="", namespaces=NS) or "")
        itens.append({
            "titulo": titulo,
            "link": link,
            "data": data,
            "pagina": fonte["pagina"],
            "link_pagina": fonte["link_pagina"],
        })
    if not itens:
        raise RuntimeError(f"Nenhum item encontrado em {fonte['pagina']} - verificar a URL da busca.")
    return itens


def montar_feed(itens: list[dict]) -> bytes:
    rss = ET.Element("rss", version="2.0")
    canal = ET.SubElement(rss, "channel")
    ET.SubElement(canal, "title").text = "Monitor CAMEX - Deliberações e Agenda do Gecex"
    ET.SubElement(canal, "link").text = "https://www.gov.br/mdic/pt-br/assuntos/camex/outros-documentos"
    ET.SubElement(canal, "description").text = (
        "Itens mais recentes das páginas Deliberações e Agenda da CAMEX (gov.br/mdic)."
    )
    ET.SubElement(canal, "language").text = "pt-br"
    for it in itens:
        el = ET.SubElement(canal, "item")
        ET.SubElement(el, "title").text = it["titulo"]
        ET.SubElement(el, "link").text = it["link"]
        ET.SubElement(el, "guid", isPermaLink="true").text = it["link"]
        ET.SubElement(el, "category").text = it["pagina"]
        ET.SubElement(el, "description").text = f"{it['pagina']} - {it['link_pagina']}"
        data = it["data"] or dt.datetime(2000, 1, 1, tzinfo=dt.timezone.utc)
        ET.SubElement(el, "pubDate").text = format_datetime(data.astimezone(dt.timezone.utc), usegmt=True)
    ET.indent(rss)
    return b'<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(rss, encoding="utf-8") + b"\n"


def main() -> int:
    itens = []
    for fonte in FONTES:
        itens.extend(ler_fonte(fonte))  # se uma pagina falhar, nada e sobrescrito
    itens.sort(key=lambda i: i["data"] or dt.datetime.min.replace(tzinfo=dt.timezone.utc), reverse=True)

    SAIDA.mkdir(exist_ok=True)
    (SAIDA / "feed.xml").write_bytes(montar_feed(itens))
    ano, semana, _ = dt.datetime.now(BRASILIA).isocalendar()
    (SAIDA / "status.txt").write_text(f"Monitor CAMEX ativo - semana {ano}-W{semana:02d}\n", encoding="utf-8")
    print(f"{len(itens)} itens gravados em docs/feed.xml")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001
        print(f"ERRO: {e}", file=sys.stderr)
        sys.exit(1)
